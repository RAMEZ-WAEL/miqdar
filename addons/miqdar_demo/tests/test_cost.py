"""M10: purchase exposure from native purchase and vendor documents."""
from datetime import date

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import MiqdarCase


@tagged("post_install", "-at_install", "miqdar")
class Cost(MiqdarCase):
    def setUp(self):
        super().setUp()
        self.story = self.contract()

    def figures(self):
        self.env.invalidate_all()
        data = self.story.as_("cost", self.story.contract).get_purchase_exposure()
        return tuple(float(data["totals"][name]["value"]) for name in ("ordered", "billed", "committed"))

    def test_order_partly_billed(self):
        self.story.purchase()
        self.assertEqual(self.figures(), (20000, 8000, 12000))

    def test_vendor_credit_note_restores_the_commitment(self):
        bill = self.story.purchase().invoice_ids
        refund = bill._reverse_moves([{"invoice_date": date(2026, 11, 12), "date": date(2026, 11, 12)}])
        refund.action_post()
        self.assertEqual(self.figures(), (20000, 0, 20000))

    def test_draft_bill_is_not_actual(self):
        order = self.story.purchase(billed=0)
        order.action_create_invoice()
        self.assertEqual(self.figures(), (20000, 0, 20000))

    def test_cancelled_order(self):
        self.story.purchase(billed=0).button_cancel()
        self.assertEqual(self.figures(), (0, 0, 0))

    def test_shared_and_foreign_projects(self):
        self.story.purchase(share=25)
        self.contract("other").purchase()
        self.assertEqual(self.figures(), (5000, 2000, 3000))

    def test_private_to_the_cost_role(self):
        self.story.purchase()
        for role in ("manager", "surveyor", "controller", "accountant", "engineer", "employee", "client"):
            with self.assertRaises(AccessError):
                self.story.as_(role, self.story.contract).get_purchase_exposure()
        line = self.story.scope("F01")
        self.story.as_("cost", line).action_set_estimate(310)
        self.assertEqual(self.story.as_("cost", line).estimated_margin, 90000)
        self.assertNotIn("estimated_unit_cost", self.story.as_("controller", line).fields_get())
        with self.assertRaises(AccessError):
            self.story.as_("controller", line).read(["estimated_unit_cost"])
