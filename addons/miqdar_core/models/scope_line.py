from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command

from ..engine.valuation import round_money
from .tools import money, quantity


class MiqdarScopeLine(models.Model):
    """One priced item. Price and quantity never change once it is approved."""

    _name = "miqdar.scope.line"
    _description = "Scope line"
    _inherit = ["miqdar.guarded.mixin"]
    _order = "contract_id, key"
    _rec_name = "key"
    _rec_names_search = ["key", "name"]
    _check_company_auto = True
    _guarded_fields = frozenset({"status", "version_from", "sale_line_id", "effective_from"})

    contract_id = fields.Many2one("miqdar.contract", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="contract_id.currency_id")
    variation_id = fields.Many2one("miqdar.variation", index=True, ondelete="cascade")
    key = fields.Char("Code", required=True)
    name = fields.Char("Description", required=True, translate=True)
    unit_id = fields.Many2one("miqdar.unit", required=True, ondelete="restrict", check_company=True)
    quantity = fields.Float(digits=(16, 3), required=True)
    price_unit = fields.Monetary("Rate", required=True)
    amount = fields.Monetary(compute="_compute_amount")
    task_id = fields.Many2one("project.task", ondelete="restrict")
    status = fields.Selection(
        [("pending", "Pending approval"), ("approved", "Approved"), ("rejected", "Rejected")],
        default="pending", required=True, readonly=True)
    effective_from = fields.Date(readonly=True, help="Work dated earlier than this is not eligible.")
    version_from = fields.Integer("Effective since BOQ version", readonly=True)
    sale_line_id = fields.Many2one("sale.order.line", readonly=True, ondelete="restrict")
    certified_qty = fields.Float(compute="_compute_certified", digits=(16, 3))
    remaining_qty = fields.Float(compute="_compute_certified", digits=(16, 3))

    _key_unique = models.Constraint("UNIQUE (contract_id, key)", "This scope key already exists in the contract.")
    _positive = models.Constraint("CHECK (quantity > 0 AND price_unit > 0)", "Quantity and rate must be positive.")
    _sale_line_unique = models.UniqueIndex("(sale_line_id) WHERE sale_line_id IS NOT NULL")

    @api.depends("key", "name")
    @api.depends_context("lang")
    def _compute_display_name(self):
        for line in self:
            line.display_name = f"{line.key or ''} {line.name or ''}".strip()

    @api.depends("quantity", "price_unit", "currency_id")
    def _compute_amount(self):
        for line in self:
            if not line.currency_id:
                line.amount = 0.0
                continue
            line.amount = float(round_money(
                quantity(self.env, line.quantity) * money(self.env, line.price_unit, line.currency_id),
                line.currency_id.decimal_places))

    @api.depends("quantity", "contract_id.certificate_ids.state", "contract_id.certificate_ids.line_ids.qty_accepted")
    def _compute_certified(self):
        totals = dict(self.env["miqdar.certificate.line"].sudo()._read_group(
            [("scope_line_id", "in", self.ids), ("certificate_id.state", "=", "certified")],
            ["scope_line_id"], ["qty_accepted:sum"]))
        for line in self:
            line.certified_qty = round(totals.get(line._origin, 0.0), 3)
            line.remaining_qty = round(line.quantity - line.certified_qty, 3)

    @api.constrains("quantity", "unit_id", "price_unit")
    def _check_values(self):
        for line in self:
            amount = quantity(self.env, line.quantity)
            money(self.env, line.price_unit, line.currency_id)
            if line.unit_id.indivisible and amount % 1:
                raise UserError(self.env._("%s is counted in whole items.", line.key))

    @api.constrains("task_id", "contract_id")
    def _check_task(self):
        for line in self:
            if line.task_id and line.task_id.project_id != line.contract_id.project_id:
                raise UserError(self.env._("%s must point to a task of the contract project.", line.key))

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._check_editable()
        return lines

    def write(self, vals):
        if set(vals) - {"name", "status", "version_from", "sale_line_id", "effective_from"}:
            self._check_editable()
        return super().write(vals)

    def unlink(self):
        self._check_editable()
        return super().unlink()

    def _check_editable(self):
        for line in self:
            variation = line.variation_id
            if variation and (variation.state != "draft" or variation.contract_id != line.contract_id):
                raise UserError(self.env._(
                    "%s belongs to a submitted decision. Start a new revision to change it.", line.key))
            if not variation and line.contract_id.state != "draft":
                raise UserError(self.env._("The baseline is frozen. Use a variation to change the scope."))
            if not variation and not self.env.su:
                raise UserError(self.env._("Use the BOQ import to change the baseline."))

    def _is_effective(self, on_date):
        self.ensure_one()
        return self.status == "approved" and (not self.effective_from or self.effective_from <= on_date)

    def _sale_line_values(self):
        self.ensure_one()
        return {
            "order_id": self.contract_id.sale_order_id.id, "product_id": self.unit_id.product_id.id,
            "name": f"[{self.key}] {self.name}", "product_uom_id": self.unit_id.uom_id.id,
            "product_uom_qty": self.quantity, "price_unit": self.price_unit,
            # Differs from price_unit, so Odoo treats the price as entered by hand and keeps it.
            "technical_price_unit": 0.0,
            "discount": 0.0, "tax_ids": [Command.clear()],
        }

    def _order_problems(self):
        """Differences between the frozen scope and its native order line."""
        self.ensure_one()
        native, env = self.sale_line_id, self.env
        if not native or native.order_id != self.contract_id.sale_order_id:
            return [env._("%s has no line on the sales order.", self.key)]
        problems = []
        if native.tax_ids:
            problems.append(env._(
                "%s carries a tax. This product bills untaxed contracts only, so billing is blocked.", self.key))
        if native.discount:
            problems.append(env._("%s carries a discount, which is not supported.", self.key))
        if native.currency_id.compare_amounts(native.price_unit, self.price_unit) \
                or round(native.product_uom_qty, 3) != round(self.quantity, 3) \
                or native.product_uom_id != self.unit_id.uom_id:
            problems.append(env._("%s differs from its sales order line.", self.key))
        return problems
