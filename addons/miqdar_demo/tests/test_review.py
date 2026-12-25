"""M04: client decisions, separation of duties and stale revisions."""
from datetime import date

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from odoo.addons.miqdar_core.models.tools import StaleRevisionError
from .common import SEPTEMBER, MiqdarCase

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
