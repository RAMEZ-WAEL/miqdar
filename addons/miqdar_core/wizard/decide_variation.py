from odoo import fields, models


class MiqdarVariationDecision(models.TransientModel):
    """Keeps the revision the controller opened, so a later change is noticed."""

    _name = "miqdar.variation.decision"
    _description = "Decide on a variation"

    variation_id = fields.Many2one("miqdar.variation", required=True, readonly=True)
    currency_id = fields.Many2one(related="variation_id.currency_id")
    amount = fields.Monetary(related="variation_id.amount")
    reason = fields.Text(related="variation_id.reason")
    expected_revision = fields.Integer(required=True, readonly=True)
    note = fields.Text("Justification")

    def action_approve(self):
        self.variation_id.action_approve(self.expected_revision, self.note or "")

    def action_reject(self):
        self.variation_id.action_reject(self.expected_revision, self.note or "")
