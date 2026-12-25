"""M02: BOQ import and the opening balance check."""
from pathlib import Path

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools.binary import BinaryBytes

from odoo.addons.miqdar_core.models.tools import StaleRevisionError
from .common import MiqdarCase

DATA = Path(__file__).parent.parent / "data"


@tagged("post_install", "-at_install", "miqdar")
class Imports(MiqdarCase):
    def quotation(self):
        """A contract in preparation, before its order is confirmed."""
        story = self.contract("base")
        project = story.project.copy({"name": "Draft project"})
        project._create_analytic_account()
        self.env["project.task"].create([
            {"name": name, "project_id": project.id} for name in ("Level 1", "Level 2")
            if name not in project.task_ids.mapped("name")])
        order = story.as_("controller", self.env["sale.order"]).create({
            "partner_id": self.site.customer.id, "company_id": self.site.company.id, "project_id": project.id})
        contract = story.as_("controller", self.env["miqdar.contract"]).create({
            "name": "Draft", "sale_order_id": order.id, "project_id": project.id, "timezone": "Asia/Dubai"})
        return contract

    def load(self, contract, content):
        return contract.env["miqdar.boq.import"]._from_bytes(contract, content, "boq.csv")

    def test_preview_changes_nothing_and_errors_block(self):
        contract = self.quotation()
        batch = self.load(contract, (DATA / "boq_conflicts.csv").read_bytes())
        batch.action_preview()
        self.assertFalse(contract.scope_line_ids)
        self.assertEqual({row.number for row in batch.row_ids if row.action == "error"}, {3, 4, 5, 6, 7})
        with self.assertRaisesRegex(UserError, "Correct the rows"):
            batch.action_apply()
        self.assertFalse(contract.sale_order_id.order_line)

    def test_replay_keeps_the_same_lines(self):
        contract, content = self.quotation(), (DATA / "boq_creek_house.csv").read_bytes()
        first = self.load(contract, content)
        first.action_preview()
        first.action_apply()
        first.action_apply()
        lines = contract.scope_line_ids
        second = self.load(contract, content)
        second.action_preview()
        self.assertEqual(set(second.row_ids.mapped("action")), {"same"})
        second.action_apply()
        self.assertEqual((contract.scope_line_ids, len(contract.sale_order_id.order_line)), (lines, 3))
        self.assertMoney(contract.sale_order_id.amount_untaxed, 1000000)

    def test_a_row_without_a_task(self):
        contract = self.quotation()
        content = (DATA / "boq_creek_house.csv").read_bytes().replace(b",Level 1", b",", 1)
        for expected in ("create", "same"):
            batch = self.load(contract, content)
            batch.action_preview()
            self.assertEqual(set(batch.row_ids.mapped("action")), {expected})
            batch.action_apply()
        self.assertEqual(len(contract.scope_line_ids.filtered(lambda line: not line.task_id)), 1)

    def test_stale_preview(self):
        contract, content = self.quotation(), (DATA / "boq_creek_house.csv").read_bytes()
        batches = [self.load(contract, content), self.load(contract, content.replace(b",400.00,", b",410.00,"))]
        for batch in batches:
            batch.action_preview()
        batches[0].action_apply()
        with self.assertRaises(StaleRevisionError):
            batches[1].action_apply()

    def test_baseline_is_frozen(self):
        story = self.contract("frozen")
        with self.assertRaises(UserError):
            story.import_boq((DATA / "boq_creek_house.csv").read_bytes())
        with self.assertRaises(UserError):
            story.scope("F01").price_unit = 1

    def test_opening_balance(self):
        story = self.contract("review")
        story.first()
        checks = story.as_("accountant", self.env["miqdar.opening.check"])
        moves = self.env["account.move"].search_count([])

        def load(name):
            check = checks.create({
                "contract_id": story.contract.id, "content": BinaryBytes((DATA / name).read_bytes()), "name": name})
            check.action_preview()
            return check

        bad = load("opening_bad.csv")
        self.assertEqual({(row.field, row.legacy_value, row.native_value) for row in bad.row_ids}, {
            ("recovered", "50000.00", "60000.00"), ("invoice_total", "250000.00", "240000.00"),
            ("current", "220000.00", "210000.00")})
        with self.assertRaisesRegex(UserError, "3 differences"):
            bad.action_confirm()
        good = load("opening_good.csv")
        self.assertFalse(good.row_ids)
        good.action_confirm()
        with self.assertRaisesRegex(UserError, "already confirmed"):
            load("opening_good.csv").action_confirm()
        self.assertEqual(self.env["account.move"].search_count([]), moves)
