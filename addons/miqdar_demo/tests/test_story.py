"""M05 and the vertical path of M06: published amounts, read back from native records."""
from datetime import date

from odoo.tests import tagged

from .common import OCTOBER, SEPTEMBER, MiqdarCase
from .oracle import valuation as oracle


@tagged("post_install", "-at_install", "miqdar")
class Story(MiqdarCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from ..scenario import Contract
        cls.story = Contract(cls.site, "story", "Story")
        cls.first = cls.story.first().sudo()
        cls.second = cls.story.second().sudo()

    def assertOracle(self, certificate, expected):
        self.env.invalidate_all()
        native = {
            "request": "amount_requested", "pending": "amount_pending", "deferred": "amount_deferred",
            "gross": "amount_certified", "prior": "amount_prior", "cumulative": "amount_cumulative",
            "scope": "amount_scope", "advance": "amount_recovery", "retention": "amount_retention",
            "invoice": "amount_invoice", "current": "amount_current"}
        self.assertEqual({name: round(certificate[field] * 100) for name, field in native.items()}, expected)

    def test_first_certificate(self):
        self.assertAmounts(self.first, certified=300000, recovery=60000, invoice=240000, current=210000, retention=30000)
        self.assertMoney(self.first._current_maturity().amount_residual, 0)
        self.assertMoney(self.first._retained_maturity().amount_residual, 30000)

    def test_second_matches_the_oracle(self):
        self.assertOracle(self.second, oracle.evaluate(oracle.fixture(2)))
        contract = self.story.contract.sudo()
        self.assertMoney(contract.remaining_scope, 580000)

    def test_second_invoice_is_native(self):
        move = self.second.invoice_id
        self.assertEqual((move.move_type, move.state, move.amount_tax), ("out_invoice", "posted", 0))
        self.assertMoney(move.amount_total, 140000)
        due = {line.date_maturity: line.balance for line in move._miqdar_maturities()}
        self.assertEqual(due, {self.second.current_due_date: 130000, self.second.retention_due_date: 10000})
        self.assertMoney(sum(move.line_ids.mapped("balance")), 0)
        recovery = move.invoice_line_ids.filtered("is_downpayment")
        self.assertMoney(sum(recovery.mapped("price_subtotal")), -30000)
        advance = self.story.contract.sudo().advance_move_id
        self.assertEqual(recovery.sale_line_ids, advance.invoice_line_ids.sale_line_ids.filtered("is_downpayment"))
        self.assertEqual(recovery.account_id, advance.invoice_line_ids.filtered("is_downpayment").account_id)

    def test_advance_is_a_liability_until_recovered(self):
        contract = self.story.contract.sudo()
        moves = contract.advance_move_id | self.first.invoice_id | self.second.invoice_id
        lines = moves.invoice_line_ids
        advance = lines.filtered("is_downpayment")
        self.assertEqual(set(advance.account_id.mapped("account_type")), {"liability_current"})
        self.assertMoney(sum(advance.mapped("balance")), 0)
        self.assertMoney(-sum((lines - advance).mapped("balance")), 470000)

    def test_partial_receipt_sits_on_the_current_installment(self):
        self.assertMoney(self.second._current_maturity().amount_residual, 50000)
        self.assertMoney(self.second._retained_maturity().amount_residual, 10000)
        self.assertMoney(self.second.invoice_id.amount_residual, 60000)
        self.assertMoney(self.story.contract.sudo().open_balance, 90000)
        self.assertEqual(self.second.billing_state, "partial")

    def test_third_adds_only_the_new_work(self):
        frozen = (self.second.snapshot, self.second.issued_pdf_en_sha256, self.second.issued_pdf_ar_sha256)
        third = self.story.third().sudo()
        self.assertOracle(third, oracle.evaluate(oracle.fixture(3)))
        self.assertMoney(third.invoice_id.amount_total, 50000)
        self.assertEqual(len(third.invoice_id._miqdar_maturities()), 1)
        self.assertOracle(self.second, oracle.evaluate(oracle.fixture(2)))
        self.assertEqual(
            (self.second.snapshot, self.second.issued_pdf_en_sha256, self.second.issued_pdf_ar_sha256), frozen)
        issued = self.story.contract.sudo()._issued()
        advance = self.story.contract.sudo().advance_move_id
        self.assertMoney(sum(issued.mapped("amount_certified")),
                         advance.amount_total + sum(issued.invoice_id.mapped("amount_total")))
        self.assertEqual({line._open_deferral() for line in self.second.line_ids}, {0})
        later = {row["key"]: row["certificate"] for row in self.story.as_("manager", self.second).get_trace()["later"]}
        self.assertEqual(later, {"F01": "C-003", "V02": "C-003"})

    def test_trace_explains_the_gap(self):
        trace = self.story.as_("manager", self.second).get_trace()
        self.assertEqual(trace["headline"]["gap"]["value"], "90000.00")
        less = {step["code"]: step["amount"]["value"] for step in trace["steps"] if step["kind"] == "less"}
        self.assertEqual(less, {
            "pending": "30000.00", "deferred": "20000.00", "recovery": "30000.00", "retention": "10000.00"})
        self.assertEqual(trace["steps"][-1]["running"]["value"], "130000.00")
        decided = {step["code"]: {bool(line["decision"]) for line in step["lines"]} for step in trace["steps"]}
        self.assertEqual((decided["pending"], decided["deferred"], decided["certified"]), ({False}, {True}, {True}))
        self.assertTrue(trace["comparison"]["intact"])
        rows = {row["code"]: row["amount"]["value"] for row in trace["settlement"]["rows"]}
        self.assertEqual((rows["current"], rows["retained"], rows["invoice"], rows["contract"]),
                         ("50000.00", "10000.00", "60000.00", "90000.00"))

    def test_what_if_writes_nothing(self):
        line = self.second.line_ids.filtered(lambda item: item.key == "V02")
        before = self.second.read()[0]
        rows = self.story.as_("manager", self.second).what_if({str(line.id): "30"}, [line.id])
        after = {row["code"]: row["after"]["value"] for row in rows}
        self.assertEqual(after["certified"], "200000.00")
        self.env.invalidate_all()
        self.assertEqual(self.second.read()[0], before)

    def test_cut_off_states(self):
        contract, due = self.story.contract.sudo(), self.second.current_due_date
        self.assertEqual(contract._position(date(2026, 11, 5))["unmatured"], 90000)
        self.assertEqual(contract._position(due)["due_today"], 50000)
        after = contract._position(date.fromordinal(due.toordinal() + 1))
        self.assertEqual((after["overdue"], after["unmatured"], after["due_today"]), (50000, 40000, 0))
        self.assertEqual(after["collected"], 90000 + 210000 + 80000)


@tagged("post_install", "-at_install", "miqdar")
class OtherNumbers(MiqdarCase):
    """The totals follow their inputs, so nothing is wired to the published story."""

    def run_first(self, label, *, terms=None, accepted=None, reasons=None, boq=None):
        story = self.contract(label, terms=terms)
        story.advance(SEPTEMBER[0])
        story.on(SEPTEMBER[1])
        day = date(2026, 9, 20)
        story.measure(story.item("F01", "400", day), story.item("C02", "700", day))
        certificate = story.submit(*SEPTEMBER)
        story.decide(certificate, accepted=accepted, reasons=reasons)
        story.certify(certificate)
        story.invoice(certificate)
        return story, certificate.sudo()

    def test_partial_acceptance(self):
        _story, certificate = self.run_first(
            "partial", accepted={"F01": "100.125"}, reasons={"F01": ("quality", "Uneven joints")})
        # 100.125 x 400 + 700 x 200 = 180,050
        self.assertAmounts(certificate, certified=180050, recovery=36010, retention=18005, invoice=144040, current=126035)
        self.assertMoney(certificate.invoice_id.amount_total, 144040)

    def test_lowered_accuracy_is_named(self):
        """Regression: with two places Odoo turned 100.125 into 100.13 on the invoice line."""
        accuracy = self.env["decimal.precision"].search([("name", "=", "Product Unit")])
        self.assertGreaterEqual(accuracy.digits, 3)
        story = self.contract("accuracy")
        accuracy.digits = 2
        with self.assertRaisesRegex(Exception, "decimal accuracy of Product Unit to 3"):
            story.contract.sudo()._check_order()

    def test_other_cap(self):
        _story, certificate = self.run_first("cap", terms={"retention_cap": 12500})
        self.assertAmounts(certificate, retention=12500, invoice=240000, current=227500)

    def test_no_retention_gives_one_maturity(self):
        _story, certificate = self.run_first("noretention", terms={"retention_bp": 0})
        self.assertEqual(len(certificate.invoice_id._miqdar_maturities()), 1)
        self.assertMoney(certificate._current_maturity().amount_currency, 240000)

    def test_nothing_accepted_makes_no_invoice(self):
        nothing = ("evidence", "No inspection yet")
        story = self.contract("zero")
        story.advance(SEPTEMBER[0])
        story.on(SEPTEMBER[1])
        story.measure(story.item("F01", "10", date(2026, 9, 20)))
        certificate = story.submit(*SEPTEMBER)
        story.decide(certificate, accepted={"F01": "0"}, reasons={"F01": nothing})
        story.certify(certificate)
        self.assertEqual(certificate.sudo().billing_state, "nothing")
        with self.assertRaisesRegex(Exception, "Nothing is payable"):
            story.as_("accountant", certificate).action_create_invoice()

    def test_labels_do_not_matter(self):
        story, plain = self.run_first("labels")
        for number, line in enumerate(story.contract.sudo().scope_line_ids):
            line.name = f"Random label {number * 7919}"
        self.assertMoney(plain._evaluate().certified, 300000)

    def test_small_quantities_round_cumulatively(self):
        """0.005 at 1.00 each month: 0.01, then 0.00, never 0.01 twice."""
        story = self.contract("rounding", boq="boq_rounding.csv", terms={
            "advance_amount": 0, "recovery_bp": 0, "retention_bp": 0})
        amounts = []
        for start, end in (SEPTEMBER, OCTOBER):
            story.on(end)
            story.measure(story.item("R01", "0.005", end), story.item("R02", "1", end))
            certificate = story.submit(start, end)
            story.decide(certificate)
            story.certify(certificate)
            amounts.append(story.invoice(certificate).amount_total)
        self.assertEqual([round(amount, 2) for amount in amounts], [10.01, 10.0])

    def test_next_period_starts_after_the_last(self):
        story, _certificate = self.run_first("period")
        with self.assertRaisesRegex(Exception, "period must start after"):
            story.submit(SEPTEMBER[1], OCTOBER[1])
