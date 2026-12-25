from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.binary import BinaryBytes

from ..engine import canonical
from .tools import quantity

MAX_BYTES = 2 * 1024 * 1024
SIGNATURES = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff", "application/pdf": b"%PDF-"}


def sniff(content):
    return next((kind for kind, magic in SIGNATURES.items() if content.startswith(magic)), None)


class MiqdarEvidence(models.Model):
    """An inspection record or a variation document with an explicit audience."""

    _name = "miqdar.evidence"
    _description = "Evidence"
    _inherit = ["miqdar.guarded.mixin"]
    _order = "id"
    _guarded_fields = frozenset({"state", "sha256", "size", "mimetype", "validated_by_id", "validated_at"})

    name = fields.Char(required=True)
    contract_id = fields.Many2one("miqdar.contract", compute="_compute_contract", store=True, index=True)
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)
    measurement_id = fields.Many2one("miqdar.measurement", index=True, ondelete="cascade")
    variation_id = fields.Many2one("miqdar.variation", index=True, ondelete="cascade")
    covered_qty = fields.Float(digits=(16, 3), help="Quantity that this inspection confirms.")
    visibility = fields.Selection(
        [("internal", "Internal only"), ("client", "Visible to the client")], default="internal", required=True)
    content = fields.Binary("File", attachment=True, required=True)
    mimetype = fields.Char(readonly=True)
    size = fields.Integer(readonly=True)
    sha256 = fields.Char(readonly=True, index=True)
    state = fields.Selection(
        [("new", "To validate"), ("valid", "Validated"), ("rejected", "Rejected")],
        default="new", required=True, readonly=True)
    validated_by_id = fields.Many2one("res.users", readonly=True)
    validated_at = fields.Datetime(readonly=True)

    _one_parent = models.Constraint(
        "CHECK ((measurement_id IS NULL) <> (variation_id IS NULL))",
        "Attach evidence to one measurement or to one variation.")

    @api.depends("measurement_id.contract_id", "variation_id.contract_id")
    def _compute_contract(self):
        for evidence in self:
            evidence.contract_id = evidence.measurement_id.contract_id or evidence.variation_id.contract_id

    @api.model_create_multi
    def create(self, vals_list):
        evidence = super().create(vals_list)
        for item in evidence:
            item._check_parent_open()
            content = item.content.content if item.content else b""
            kind = sniff(content)
            if not kind or len(content) > MAX_BYTES:
                raise UserError(self.env._("Use a PNG, JPEG or PDF file of at most 2 MB."))
            quantity(self.env, item.covered_qty)
            item.sudo().write({
                "sha256": canonical.digest_bytes(content), "size": len(content), "mimetype": kind})
        return evidence

    def write(self, vals):
        if {"content", "measurement_id", "variation_id"} & set(vals):
            raise UserError(self.env._("Add a new file instead of replacing recorded evidence."))
        if {"covered_qty", "visibility", "name"} & set(vals):
            self._check_parent_open()
            if any(item.state != "new" for item in self):
                raise UserError(self.env._("This evidence was already validated."))
        return super().write(vals)

    def unlink(self):
        self._check_parent_open()
        return super().unlink()

    def _check_parent_open(self):
        for item in self:
            parent = item.measurement_id or item.variation_id
            if parent.state != "draft" and not self.env.su:
                raise UserError(self.env._("The record was submitted. Start a new revision to change its evidence."))

    def _set_validation(self, state):
        self._require_role("miqdar_core.group_surveyor")
        for item in self:
            item.contract_id._lock_aggregate()
            measurement = item.measurement_id
            if not measurement or measurement.state != "submitted":
                raise UserError(self.env._("Only evidence of a submitted measurement can be validated."))
            if self.env.user in measurement.engineer_id | item.create_uid:
                raise UserError(self.env._("You supplied this evidence, so another person must validate it."))
            if measurement._in_open_review():
                raise UserError(self.env._("The certificate is under review. Revise it before you change evidence."))
            item.sudo().write({
                "state": state, "validated_by_id": self.env.uid, "validated_at": fields.Datetime.now()})
            self.env["miqdar.event"]._log(item, f"evidence_{state}", version=item.sha256[:12])

    def action_validate(self):
        self._set_validation("valid")

    def action_reject(self):
        self._set_validation("rejected")

    @api.model
    def _from_bytes(self, content, **values):
        return self.create({"content": BinaryBytes(content), **values})
