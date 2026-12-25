from odoo import fields, models


class MiqdarReissue(models.TransientModel):
    _name = "miqdar.reissue"
    _description = "Replace an invoice"

    certificate_id = fields.Many2one("miqdar.certificate", required=True, readonly=True)
    reason = fields.Text(required=True)

    def action_reissue(self):
        return self.certificate_id.action_reissue(self.reason)
