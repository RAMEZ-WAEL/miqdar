from odoo import api, fields, models


class MiqdarPrepare(models.TransientModel):
    _name = "miqdar.prepare"
    _description = "Prepare a certificate"

    contract_id = fields.Many2one("miqdar.contract", required=True, domain=[("state", "=", "active")])
    period_start = fields.Date(required=True)
    period_end = fields.Date(required=True)

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        contract = self.env["miqdar.contract"].browse(values.get("contract_id"))
        if contract:
            last = contract._issued()[-1:]
            if last:
                values["period_start"] = fields.Date.add(last.period_end, days=1)
            values["period_end"] = contract._today()
        return values

    def action_prepare(self):
        self.ensure_one()
        certificate = self.env["miqdar.certificate"]._prepare_next(
            self.contract_id, self.period_start, self.period_end)
        return {"type": "ir.actions.act_window", "res_model": "miqdar.certificate",
                "res_id": certificate.id, "views": [(False, "form")]}
