from odoo import api, fields, models
from odoo.exceptions import UserError


class MiqdarEvent(models.Model):
    """Append-only trail of state changes.

    The application offers no way to edit it. A database administrator still can,
    so this is an audit aid and not a tamper-proof ledger.
    """

    _name = "miqdar.event"
    _description = "Contract event"
    _order = "id desc"
    _rec_name = "action"

    contract_id = fields.Many2one("miqdar.contract", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)
    res_model = fields.Char(required=True)
    res_id = fields.Many2oneReference(model_field="res_model", required=True)
    action = fields.Char(required=True)
    version = fields.Char()
    justification = fields.Text()
    actor_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    actor_company_id = fields.Many2one("res.company", ondelete="restrict")

    @api.model
    def _log(self, record, action, *, version="", justification=""):
        contract = record if record._name == "miqdar.contract" else record.contract_id
        return self.sudo().create({
            "contract_id": contract.id, "res_model": record._name, "res_id": record.id,
            "action": action, "version": str(version), "justification": justification or False,
            "actor_id": self.env.user.id, "actor_company_id": self.env.company.id,
        })

    def write(self, vals):
        raise UserError(self.env._("Contract events cannot be changed."))

    def unlink(self):
        raise UserError(self.env._("Contract events cannot be deleted."))
