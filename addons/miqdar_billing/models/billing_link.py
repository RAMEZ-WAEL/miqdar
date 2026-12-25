from odoo import fields, models
from odoo.exceptions import UserError


class MiqdarBillingLink(models.Model):
    """Ties a certificate to the native invoice that bills it, once at a time."""

    _name = "miqdar.billing.link"
    _description = "Certificate invoice"
    _order = "id desc"

    certificate_id = fields.Many2one("miqdar.certificate", required=True, index=True, ondelete="restrict")
    contract_id = fields.Many2one(related="certificate_id.contract_id", store=True, index=True)
    company_id = fields.Many2one(related="certificate_id.company_id", store=True, index=True)
    move_id = fields.Many2one("account.move", required=True, index=True, ondelete="restrict")
    is_current = fields.Boolean(default=True, help="Only one invoice bills a certificate at any time.")
    replaces_id = fields.Many2one("miqdar.billing.link", ondelete="restrict")
    reason = fields.Text()
    invoice_date = fields.Date(required=True)

    _one_current = models.UniqueIndex(
        "(certificate_id) WHERE is_current", "This certificate already has an invoice.")
    _move_unique = models.Constraint("UNIQUE (move_id)", "This invoice already bills another certificate.")

    def unlink(self):
        raise UserError(self.env._("The link between a certificate and its invoice stays on record."))
