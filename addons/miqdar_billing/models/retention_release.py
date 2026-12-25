from odoo import fields, models
from odoo.exceptions import UserError


class MiqdarRetentionRelease(models.Model):
    """The decision that retained money may be collected. Cash stays in Odoo payments.

    A release posts nothing and never frees capacity: the retention target uses
    what was assessed on certified work, not what is still outstanding.
    """

    _name = "miqdar.retention.release"
    _description = "Retention release"
    _order = "id"

    certificate_id = fields.Many2one("miqdar.certificate", required=True, index=True, ondelete="restrict")
    contract_id = fields.Many2one(related="certificate_id.contract_id", store=True, index=True)
    company_id = fields.Many2one(related="certificate_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="certificate_id.currency_id")
    amount = fields.Monetary(required=True)
    released_on = fields.Date(required=True)
    released_by_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    note = fields.Text()

    _positive = models.Constraint("CHECK (amount > 0)", "Release an amount above zero.")

    def write(self, vals):
        raise UserError(self.env._("A release is final."))

    def unlink(self):
        raise UserError(self.env._("A release stays on record."))
