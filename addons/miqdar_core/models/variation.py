from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from ..engine import canonical
from .tools import StaleRevisionError, money, quantity, text


class MiqdarVariation(models.Model):
    _name = "miqdar.variation"
    _description = "Variation"
    _inherit = ["mail.thread", "mail.activity.mixin", "miqdar.guarded.mixin"]
    _order = "contract_id, name"
    _guarded_fields = frozenset({
        "state", "revision", "digest", "submitted_by_id", "decided_by_id", "decided_at", "decision_note"})

    contract_id = fields.Many2one("miqdar.contract", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="contract_id.currency_id")
    name = fields.Char("Number", required=True)
    reason = fields.Text(required=True)
    effective_from = fields.Date(required=True)
    line_ids = fields.One2many("miqdar.scope.line", "variation_id")
    evidence_ids = fields.One2many("miqdar.evidence", "variation_id")
    amount = fields.Monetary(compute="_compute_amount")
    state = fields.Selection(
        [("draft", "Pricing"), ("submitted", "Waiting for approval"),
         ("approved", "Approved"), ("rejected", "Rejected")],
        default="draft", required=True, readonly=True, tracking=True, copy=False)
    revision = fields.Integer(default=0, readonly=True, copy=False)
    digest = fields.Char(readonly=True, copy=False)
    submitted_by_id = fields.Many2one("res.users", readonly=True, copy=False)
    decided_by_id = fields.Many2one("res.users", readonly=True, copy=False)
    decided_at = fields.Datetime(readonly=True, copy=False)
    decision_note = fields.Text(readonly=True, copy=False)

    _name_unique = models.Constraint("UNIQUE (contract_id, name)", "This variation number already exists.")

    @api.depends("line_ids.quantity", "line_ids.price_unit")
    def _compute_amount(self):
        for variation in self:
            variation.amount = sum(variation.line_ids.mapped("amount"))

    def write(self, vals):
        if {"contract_id", "name", "reason", "effective_from", "line_ids", "evidence_ids"} & set(vals) \
                and any(variation.state != "draft" for variation in self):
            raise UserError(self.env._("Start a new revision before you change a submitted variation."))
        return super().write(vals)

    def unlink(self):
        if any(variation.revision for variation in self):
            raise UserError(self.env._("A variation that was submitted stays on record."))
        return super().unlink()

    def _payload(self):
        currency = self.currency_id
        return {
            "number": self.name, "reason": self.reason, "effective_from": self.effective_from,
            "lines": [{"key": line.key, "quantity": text(quantity(self.env, line.quantity)),
                       "price": text(money(self.env, line.price_unit, currency)), "unit": line.unit_id.code}
                      for line in self.line_ids.sorted("key")],
            "evidence": sorted(self.evidence_ids.mapped("sha256")),
        }

    def action_submit(self):
        self.ensure_one()
        self._require_role("miqdar_core.group_surveyor")
        self.contract_id._lock_aggregate()
        if self.state != "draft" or self.contract_id.state != "active":
            raise UserError(self.env._("Only a variation being priced on an active contract can be submitted."))
        if not self.line_ids or not self.evidence_ids:
            raise UserError(self.env._("Add at least one priced line and one supporting document."))
        self.sudo().write({
            "state": "submitted", "revision": self.revision + 1, "digest": canonical.digest(self._payload()),
            "submitted_by_id": self.env.uid})
        self.env["miqdar.event"]._log(self, "variation_submit", version=self.revision, justification=self.reason)
        if self.contract_id.controller_id:
            self.sudo().with_context(mail_activity_quick_update=True).activity_schedule(
                "mail.mail_activity_data_todo", user_id=self.contract_id.controller_id.id,
                summary=self.env._("Decide on variation %s", self.name))

    def action_revise(self):
        self.ensure_one()
        self._require_role("miqdar_core.group_surveyor")
        self.contract_id._lock_aggregate()
        if self.state not in ("submitted", "rejected"):
            raise UserError(self.env._("An approved variation is final. Raise another one."))
        self.sudo().write({"state": "draft", "digest": False})
        self.line_ids.sudo().write({"status": "pending"})
        self.env["miqdar.event"]._log(self, "variation_revise", version=self.revision)

    def _decide(self, expected_revision, state, note):
        self.ensure_one()
        self._require_role("miqdar_core.group_controller")
        self.contract_id._lock_aggregate()
        if self.state != "submitted" or self.revision != expected_revision \
                or self.digest != canonical.digest(self._payload()):
            raise StaleRevisionError(self.env._("This variation changed since you opened it. Reload and review it again."))
        if self.env.user in self.submitted_by_id | self.create_uid | self.line_ids.create_uid:
            raise AccessError(self.env._("You priced this variation, so another person must decide."))
        self.sudo().write({
            "state": state, "decided_by_id": self.env.uid, "decided_at": fields.Datetime.now(), "decision_note": note})
        self.sudo().activity_unlink(["mail.mail_activity_data_todo"])
        self.env["miqdar.event"]._log(
            self, f"variation_{state}", version=self.revision, justification=note or self.reason)

    def action_approve(self, expected_revision=None, note=""):
        """Add the priced lines to the approved scope, prospectively only."""
        self.ensure_one()
        contract = self.contract_id
        self._decide(self.revision if expected_revision is None else expected_revision, "approved", note)
        closed = contract.certificate_ids.filtered(
            lambda cert: cert.state != "withdrawn").mapped("period_end")
        if closed and self.effective_from <= max(closed):
            raise UserError(self.env._(
                "The effective date must fall after %s, the end of the last certificate period.", max(closed)))
        version = contract.boq_version + 1
        contract.sudo().write({"boq_version": version})
        for line in self.line_ids.sorted("key"):
            native = self.env["sale.order.line"].create(line._sale_line_values())
            line.sudo().write({
                "status": "approved", "version_from": version, "effective_from": self.effective_from,
                "sale_line_id": native.id})

    def action_reject(self, expected_revision=None, note=""):
        self.ensure_one()
        if not (note or "").strip():
            raise UserError(self.env._("Give a reason for the rejection."))
        self._decide(self.revision if expected_revision is None else expected_revision, "rejected", note)
        self.line_ids.sudo().write({"status": "rejected"})
