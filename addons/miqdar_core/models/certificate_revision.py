from odoo import fields, models
from odoo.exceptions import UserError


class MiqdarCertificateRevision(models.Model):
    """Exactly what was submitted, and what one reviewer decided about it."""

    _name = "miqdar.certificate.revision"
    _description = "Submitted certificate revision"
    _order = "certificate_id, number desc"
    _rec_name = "number"

    certificate_id = fields.Many2one("miqdar.certificate", required=True, index=True, ondelete="restrict")
    contract_id = fields.Many2one(related="certificate_id.contract_id", store=True, index=True)
    company_id = fields.Many2one(related="certificate_id.company_id", store=True, index=True)
    number = fields.Integer(required=True)
    payload = fields.Text(required=True)
    digest = fields.Char(required=True)
    submitted_by_id = fields.Many2one("res.users", required=True, ondelete="restrict")
    submitted_at = fields.Datetime(required=True)
    decision = fields.Selection(
        [("accepted", "Accepted"), ("referred", "Changes requested"), ("declined", "Declined")])
    decision_by_id = fields.Many2one("res.users", ondelete="restrict")
    decision_at = fields.Datetime()
    decision_note = fields.Text()
    decision_payload = fields.Text()
    decision_digest = fields.Char()

    _number_unique = models.Constraint("UNIQUE (certificate_id, number)", "This revision already exists.")

    def write(self, vals):
        decision = {name for name in self._fields if name.startswith("decision")}
        if set(vals) - decision or any(revision.decision for revision in self):
            raise UserError(self.env._("A submitted revision and its decision never change."))
        return super().write(vals)

    def unlink(self):
        raise UserError(self.env._("A submitted revision stays on record."))
