"""M04: client decisions, separation of duties and stale revisions."""
from datetime import date

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from odoo.addons.miqdar_core.models.tools import StaleRevisionError
from .common import OCTOBER, SEPTEMBER, MiqdarCase

DAY = date(2026, 9, 20)


@tagged("post_install", "-at_install", "miqdar")
class Review(MiqdarCase):
    def setUp(self):
        super().setUp()
        self.story = self.contract()
        self.story.on(SEPTEMBER[1])
        self.story.measure(self.story.item("F01", "100", DAY, covered="80"))
        self.certificate = self.story.submit(*SEPTEMBER)

    def test_lower_quantity_needs_a_reason(self):
        with self.assertRaisesRegex(UserError, "choose a reason"):
            self.story.decide(self.certificate)
        self.story.decide(self.certificate, reasons={"F01": ("evidence", "20 square metres not inspected")})
        self.assertAmounts(self.certificate, certified=32000, deferred=8000)

    def test_cannot_accept_beyond_evidence_or_request(self):
        for amount in ("80.001", "100.001"):
            with self.assertRaises(UserError):
                self.story.decide(self.certificate, accepted={"F01": amount}, reasons={"F01": ("other", "x")})

    def test_repeated_click_is_one_decision(self):
        reasons = {"F01": ("evidence", "Not inspected")}
        self.assertTrue(self.story.decide(self.certificate, reasons=reasons))
        self.assertFalse(self.story.decide(self.certificate, reasons=reasons))
        with self.assertRaises(StaleRevisionError):
            self.story.decide(self.certificate, accepted={"F01": "10"}, reasons=reasons)

    def test_referral_needs_a_note_and_a_new_revision(self):
        with self.assertRaisesRegex(UserError, "Explain what must change"):
            self.story.decide(self.certificate, "referred")
        self.story.decide(self.certificate, "referred", note="Wrong level")
        old = self.certificate.sudo()._current_revision()
        with self.assertRaises(StaleRevisionError):
            self.story.certify(self.certificate)
        self.story.as_("surveyor", self.certificate).action_revise()
        self.story.as_("surveyor", self.certificate).action_submit()
        client = self.story.as_("client", self.certificate).sudo()
        lines = {line.id: ("80", "evidence", "Not inspected") if line.key == "F01" else ("0", "", "")
                 for line in client.line_ids}
        with self.assertRaises(StaleRevisionError):
            client._record_decision(old.number, old.digest, "accepted", lines, "")
        self.assertEqual((old.decision, old.decision_note), ("referred", "Wrong level"))
        self.assertTrue(client._record_decision(2, client._current_revision().digest, "accepted", lines, ""))

    def test_declined_cannot_be_certified(self):
        self.story.decide(self.certificate, "declined", note="Not our project")
        with self.assertRaises(StaleRevisionError):
            self.story.certify(self.certificate)

    def test_only_the_assigned_client_decides(self):
        lines = {line.id: ("0", "", "") for line in self.certificate.sudo().line_ids}
        for role in ("stranger", "controller", "manager"):
            reviewed = self.story.as_(role, self.certificate).sudo()
            with self.assertRaises(AccessError):
                reviewed._record_decision(1, reviewed._current_revision().digest, "accepted", lines, "")

    def test_no_self_approval_with_overlapping_roles(self):
        users = self.site.users
        users["surveyor"].group_ids += self.env.ref("miqdar_core.group_controller")
        self.story.decide(self.certificate, reasons={"F01": ("evidence", "Not inspected")})
        with self.assertRaisesRegex(AccessError, "already took part"):
            self.story.as_("surveyor", self.certificate).action_certify(1)
        users["controller"].group_ids += self.env.ref("miqdar_billing.group_accountant")
        self.story.certify(self.certificate)
        with self.assertRaisesRegex(AccessError, "another person must invoice"):
            self.story.as_("controller", self.certificate).action_create_invoice()

    def test_variation_needs_another_person(self):
        variation = self.story.variation("V09", "Extra", date(2026, 10, 1), [("V09", "Extra", "each", 1, 10)])
        self.site.users["surveyor"].group_ids += self.env.ref("miqdar_core.group_controller")
        with self.assertRaisesRegex(AccessError, "You priced this variation"):
            self.story.as_("surveyor", variation).action_approve(1)
        with self.assertRaises(StaleRevisionError):
            self.story.as_("controller", variation).action_approve(2)

    def test_no_backdated_variation(self):
        variation = self.story.variation("V09", "Extra", SEPTEMBER[0], [("V09", "Extra", "each", 1, 10)])
        with self.assertRaisesRegex(UserError, "effective date must fall after"):
            self.story.as_("controller", variation).action_approve(1)

    def test_issued_certificate_is_final_even_for_privileged_code(self):
        self.story.decide(self.certificate, reasons={"F01": ("evidence", "Not inspected")})
        self.story.certify(self.certificate)
        for values in ({"amount_certified": 1}, {"snapshot": "{}"}, {"state": "draft"}):
            with self.assertRaises(UserError):
                self.certificate.sudo().write(values)
        with self.assertRaises(UserError):
            self.certificate.sudo().line_ids[:1].qty_accepted = 1
        with self.assertRaises(UserError):
            self.story.contract.sudo().recovery_bp = 1


@tagged("post_install", "-at_install", "miqdar")
class EffectiveDate(MiqdarCase):
    """Work dated before a variation takes effect is never payable, and never in the way."""

    def setUp(self):
        super().setUp()
        self.story = self.contract("early")

    def signs(self, effective, approve=True):
        variation = self.story.variation("V01", "Client asked for signs", effective, [
            ("V01", "Directional signs", "each", 50, 1000)])
        if approve:
            self.story.approve(variation)
        return variation

    def line(self, certificate, key="V01"):
        return certificate.sudo().line_ids.filtered(lambda line: line.key == key)

    def test_early_work_does_not_hold_back_valid_work(self):
        """Two signs measured while the price was open, ten after it took effect."""
        self.story.first()
        variation = self.signs(date(2026, 10, 10), approve=False)
        self.story.on(OCTOBER[1])
        self.story.measure(self.story.item("V01", "2", date(2026, 10, 5)))
        self.story.approve(variation)
        self.story.measure(self.story.item("V01", "10", date(2026, 10, 12)))
        certificate = self.story.submit(*OCTOBER)
        line = self.line(certificate)
        self.assertEqual((line.status, line.qty_requested, line._proposed()), ("approved", 12, 10))
        self.assertAmounts(certificate, requested=12000, pending=0, eligible=12000)
        with self.assertRaisesRegex(UserError, "10 Oct|2026-10-10"):
            self.story.decide(certificate, accepted={"V01": "11"}, reasons={"V01": ("scope", "One is fine")})
        self.story.decide(certificate, reasons={"V01": ("scope", "Two were made before the instruction")})
        self.story.certify(certificate)
        self.assertAmounts(certificate, certified=10000, deferred=2000)
        self.assertEqual(line._open_deferral(), 2)

    def test_early_work_does_not_block_the_next_certificate(self):
        """It arrives while the first certificate with this variation is with the client."""
        self.story.first()
        variation = self.signs(date(2026, 10, 10), approve=False)
        self.story.on(OCTOBER[1])
        early = self.env["miqdar.measurement"].browse(
            self.story.measure(self.story.item("V01", "2", date(2026, 10, 5)))[0]["id"])
        self.story.approve(variation)
        self.story.measure(self.story.item("V01", "10", date(2026, 10, 12)))
        early.sudo().state = "draft"  # still on the engineer's desk
        certificate = self.story.submit(*OCTOBER)
        early.sudo().state = "submitted"
        self.story.decide(certificate)
        self.story.certify(certificate)
        self.story.on(date(2026, 11, 30))
        self.story.measure(self.story.item("F01", "10", date(2026, 11, 12)))
        following = self.story.submit(date(2026, 11, 1), date(2026, 11, 30))
        line = self.line(following)
        self.assertEqual((line.status, line.qty_prior, line.qty_requested, line._proposed()), ("approved", 10, 2, 0))
        self.story.decide(following, reasons={"V01": ("scope", "Made before the instruction")})
        self.story.certify(following)
        self.assertAmounts(following, certified=4000, deferred=2000)

    def test_early_work_is_never_accepted_without_evidence_rules_either(self):
        self.story = self.contract("trust", terms={"require_evidence": False})
        self.test_early_work_does_not_hold_back_valid_work()

    def test_engineer_hears_at_once_that_work_is_too_early(self):
        self.story.first()
        self.signs(date(2026, 10, 10))
        self.story.on(OCTOBER[1])
        result, = self.story.measure(self.story.item("V01", "2", date(2026, 10, 5)))
        self.assertEqual(result["status"], "rejected")
        self.assertIn("2026-10-10", result["message"])
