from odoo import fields, models
from odoo.exceptions import AccessError


class MiqdarScopeLine(models.Model):
    _inherit = "miqdar.scope.line"

    estimated_unit_cost = fields.Monetary(
        groups="miqdar_cost.group_cost", help="Internal estimate. It never reaches a client document.")
    estimated_margin = fields.Monetary(compute="_compute_margin", groups="miqdar_cost.group_cost")

    def _compute_margin(self):
        for line in self:
            line.estimated_margin = line.currency_id.round(
                line.amount - line.quantity * line.estimated_unit_cost) if line.estimated_unit_cost else 0.0

    def action_set_estimate(self, cost):
        """Estimates stay editable after the price is frozen, they are not contract terms."""
        self.ensure_one()
        if not self.env.user.has_group("miqdar_cost.group_cost"):
            raise AccessError(self.env._("Your role does not allow this step."))
        self.check_access("read")
        self.sudo().write({"estimated_unit_cost": cost})

    def write(self, vals):
        if set(vals) == {"estimated_unit_cost"} and self.env.su:
            return super(MiqdarScopeLine, self.with_context(miqdar_estimate=True)).write(vals)
        return super().write(vals)

    def _check_editable(self):
        if self.env.su and self.env.context.get("miqdar_estimate"):
            return None
        return super()._check_editable()
