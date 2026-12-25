"""M06: advance, native invoice, receipts, reversal, reissue and retention release."""
from datetime import date

from odoo.exceptions import AccessError, UserError
from odoo.fields import Command
from odoo.tests import tagged

from .common import SEPTEMBER, MiqdarCase


@tagged("post_install", "-at_install", "miqdar")
class Billing(MiqdarCase):
    def setUp(self):
        super().setUp()
        self.story = self.contract()
        self.first = self.story.first().sudo()
        self.move = self.first.invoice_id

    def reverse(self, move):
        wizard = self.story.as_("accountant", self.env["account.move.reversal"]).with_context(
            active_model="account.move", active_ids=move.ids).create({
                "journal_id": move.journal_id.id, "reason": "Test reversal", "date": date(2026, 10, 2)})
        wizard.refund_moves()

    def new_certificate(self):
        """C-002 with 10 square metres, certified and not invoiced."""
        day = date(2026, 10, 31)
        self.story.on(day)
        self.story.measure(self.story.item("F01", "10", day))
        certificate = self.story.submit(date(2026, 10, 1), day)
        self.story.decide(certificate)
        self.story.certify(certificate)
        return certificate

    def test_second_click_opens_the_same_invoice(self):
        accounting = self.story.as_("accountant", self.first)
        self.assertEqual(accounting.action_create_invoice()["res_id"], self.move.id)
        self.assertEqual(len(self.first.billing_link_ids), 1)

    def test_role_is_required(self):
        certificate = self.new_certificate()
        for role in ("manager", "surveyor", "engineer", "employee", "client"):
            with self.assertRaises(AccessError):
                self.story.as_(role, certificate).action_create_invoice()

    def test_ordinary_invoicing_skips_the_managed_order(self):
        order = self.story.contract.sudo().sale_order_id
        product = self.env["product.product"].create({
            "name": "Ordinary", "type": "service", "invoice_policy": "order", "taxes_id": [Command.clear()]})
        ordinary = self.env["sale.order"].create({
            "partner_id": self.site.customer.id, "company_id": self.site.company.id,
            "order_line": [Command.create({"product_id": product.id, "price_unit": 75, "tax_ids": [Command.clear()]})]})
        ordinary.action_confirm()
        with self.assertRaisesRegex(UserError, "billed from certificates"):
            (order | ordinary)._create_invoices()
        self.assertFalse(ordinary.invoice_ids)
        invoice = ordinary._create_invoices()
        invoice.action_post()
        self.assertEqual((invoice.state, invoice.amount_total), ("posted", 75))

    def test_second_advance_is_refused(self):
        with self.assertRaisesRegex(UserError, "already exists"):
            self.story.as_("accountant", self.story.contract).action_create_advance_invoice()

    def test_altered_draft_becomes_an_exception_and_cannot_post(self):
        certificate = self.new_certificate()
        move = self.story.invoice(certificate, post=False)
        move.invoice_line_ids.filtered(lambda line: not line.is_downpayment)[:1].price_unit = 999
        self.assertEqual(certificate.sudo().billing_state, "exception")
        with self.assertRaises(UserError):
            move.action_post()

    def test_added_tax_is_refused(self):
        certificate = self.new_certificate()
        move = self.story.invoice(certificate, post=False)
        tax = self.env["account.tax"].create({
            "name": "Test tax", "amount": 5, "type_tax_use": "sale", "company_id": self.site.company.id})
        move.invoice_line_ids[:1].tax_ids = tax
        with self.assertRaisesRegex(UserError, "tax"):
            move.action_post()

    def test_cancelled_draft_can_be_reissued_once(self):
        certificate = self.new_certificate()
        accounting = self.story.as_("accountant", certificate)
        old = self.story.invoice(certificate, post=False)
        old.button_cancel()
        self.assertEqual(certificate.sudo().billing_state, "cancelled")
        with self.assertRaisesRegex(UserError, "Reissue"):
            accounting.action_create_invoice()
        with self.assertRaisesRegex(UserError, "reason"):
            accounting.action_reissue("")
        accounting.action_reissue("Wrong journal")
        link = certificate.sudo()._current_link()
        self.assertEqual(link.replaces_id.move_id, old)
        self.assertMoney(link.move_id.amount_total, certificate.sudo().amount_invoice)
        with self.assertRaises(UserError):
            accounting.action_reissue("Again")

    def test_reversal_keeps_the_certificate_and_allows_a_replacement(self):
        certificate = self.new_certificate()
        move = self.story.invoice(certificate)
        document = certificate.sudo().issued_pdf_en_sha256
        self.reverse(move)
        refund = move.reversal_move_ids
        if refund.state == "draft":
            refund.action_post()
        if move.payment_state != "reversed":
            receivable = (move | refund).line_ids.filtered(
                lambda line: line.account_id.account_type == "asset_receivable" and not line.reconciled)
            receivable.reconcile()
        self.assertEqual(certificate.sudo().billing_state, "reversed")
        self.assertEqual(certificate.sudo().issued_pdf_en_sha256, document)
        self.assertMoney(certificate.sudo().amount_certified, 4000)
        self.story.as_("accountant", certificate).action_reissue("Customer reference was wrong")
        replacement = certificate.sudo()._current_link()
        self.assertEqual(replacement.replaces_id.move_id, move)
        replacement.move_id.action_post()
        self.assertEqual(certificate.sudo().billing_state, "open")

    def test_unmatching_a_receipt_reopens_the_installment(self):
        line = self.first._current_maturity()
        line.remove_move_reconcile()
        self.assertMoney(line.amount_residual, 210000)
        self.assertEqual(self.first.billing_state, "open")

    def test_release_waits_for_its_date_and_is_not_a_receipt(self):
        controller = self.story.as_("controller", self.first)
        accountant = self.story.as_("accountant", self.first)
        with self.assertRaisesRegex(UserError, "falls due on"):
            controller.action_release_retention()
        with self.assertRaisesRegex(UserError, "not released"):
            accountant.action_receive_retention()
        due = self.first.retention_due_date
        self.story.on(due)
        with self.assertRaises(AccessError):
            accountant.action_release_retention()
        invoices = self.env["account.move"].search_count([("move_type", "=", "out_invoice")])
        controller.action_release_retention("10000")
        self.assertMoney(self.first._retained_maturity().amount_residual, 30000)
        action = accountant.action_receive_retention()
        self.assertEqual(action["context"]["active_ids"], self.first._retained_maturity().ids)
        self.story.receive(self.first._retained_maturity(), 10000, due)
        self.assertMoney(self.first._retained_maturity().amount_residual, 20000)
        with self.assertRaisesRegex(UserError, "not released"):
            accountant.action_receive_retention()
        with self.assertRaisesRegex(UserError, "left to release"):
            controller.action_release_retention("20000.01")
        controller.action_release_retention()
        self.story.receive(self.first._retained_maturity(), 20000, due)
        self.assertEqual(self.first.billing_state, "paid")
        self.assertEqual(self.env["account.move"].search_count([("move_type", "=", "out_invoice")]), invoices)
        # Released money does not make room for new retention.
        self.assertEqual(self.story.contract.sudo()._recorded_totals()["retention"], 30000)

    def test_tax_on_the_order_blocks_billing(self):
        certificate = self.new_certificate()
        tax = self.env["account.tax"].create({
            "name": "Order tax", "amount": 5, "type_tax_use": "sale", "company_id": self.site.company.id})
        self.story.scope("F01").sale_line_id.tax_ids = tax
        with self.assertRaisesRegex(UserError, "carries a tax"):
            self.story.as_("accountant", certificate).action_create_invoice()
        self.assertFalse(certificate.sudo().billing_link_ids)

    def test_retention_reminder_is_created_once(self):
        contracts = self.env["miqdar.contract"]
        self.story.on(date(2027, 9, 20))
        contracts._cron_retention_reminders()
        contracts._cron_retention_reminders()
        self.assertEqual(len(self.first.activity_ids.filtered(lambda item: "Retention" in item.summary)), 1)

    def test_first_period_is_untouched_by_a_failed_invoice(self):
        certificate = self.new_certificate()
        term_count = self.env["account.payment.term"].search_count([])
        self.patch(type(certificate), "_move_problems", lambda _self, _move: ["Injected failure"])
        with self.assertRaisesRegex(UserError, "Injected failure"), self.env.cr.savepoint():
            self.story.as_("accountant", certificate).action_create_invoice()
        self.env.invalidate_all()
        self.assertFalse(certificate.sudo().billing_link_ids)
        self.assertEqual(self.env["account.payment.term"].search_count([]), term_count)
        self.assertEqual(self.first.period_end, SEPTEMBER[1])

    def test_partial_release_proposes_the_released_amount(self):
        self.story.on(self.first.retention_due_date)
        self.story.as_("controller", self.first).action_release_retention("10000")
        action = self.story.as_("accountant", self.first).action_receive_retention()
        window = self.story.as_("accountant", self.env["account.payment.register"]).with_context(
            **action["context"]).create({})
        self.assertMoney(window.amount, 10000)
        window.action_create_payments()
        self.assertMoney(self.first._retained_maturity().amount_residual, 20000)


@tagged("post_install", "-at_install", "miqdar")
class Advance(MiqdarCase):
    """Recovery is a cumulative target, so the advance has to be settled before the first certificate."""

    def setUp(self):
        super().setUp()
        self.story = self.contract("late")
        self.accounting = self.story.as_("accountant", self.story.contract)

    def reviewed(self):
        self.story.on(SEPTEMBER[1])
        self.story.measure(self.story.item("F01", "400", date(2026, 9, 28)))
        certificate = self.story.submit(*SEPTEMBER)
        self.story.decide(certificate)
        return certificate

    def invoice_advance(self):
        self.accounting.action_create_advance_invoice()
        move = self.accounting.advance_move_id
        move.invoice_date = SEPTEMBER[0]
        move.action_post()
        return move

    def test_an_open_advance_stops_the_first_certificate(self):
        move, certificate = self.invoice_advance(), self.reviewed()
        self.story.receive(move._miqdar_maturities(), 50000, SEPTEMBER[0])
        with self.assertRaisesRegex(UserError, "still has .*40,000"):
            self.story.certify(certificate)
        self.assertEqual(certificate.sudo().state, "accepted")
        self.story.receive(move._miqdar_maturities(), 40000, SEPTEMBER[1])
        self.story.certify(certificate)
        self.assertAmounts(certificate, certified=160000, recovery=32000)

    def test_a_reversed_advance_lets_the_work_continue(self):
        move, certificate = self.invoice_advance(), self.reviewed()
        wizard = self.accounting.env["account.move.reversal"].with_context(
            active_model="account.move", active_ids=move.ids).create({
                "journal_id": move.journal_id.id, "reason": "Never paid", "date": SEPTEMBER[1]})
        wizard.refund_moves()
        refund = move.reversal_move_ids
        if refund.state == "draft":
            refund.action_post()
        if move.payment_state != "reversed":
            (move | refund).line_ids.filtered(
                lambda line: line.account_id.account_type == "asset_receivable" and not line.reconciled).reconcile()
        self.story.certify(certificate)
        self.assertAmounts(certificate, certified=160000, recovery=0, invoice=160000)

    def test_no_advance_after_the_first_certificate(self):
        certificate = self.reviewed()
        self.story.certify(certificate)
        with self.assertRaisesRegex(UserError, "first certificate"):
            self.accounting.action_create_advance_invoice()
        self.story.on(date(2026, 10, 31))
        self.story.measure(self.story.item("F01", "10", date(2026, 10, 20)))
        self.assertTrue(self.story.submit(date(2026, 10, 1), date(2026, 10, 31)))
