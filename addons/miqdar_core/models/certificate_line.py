from odoo import api, fields, models
from odoo.exceptions import UserError

from ..engine import valuation
from .tools import money, quantity

REASONS = [
    ("evidence", "Inspection evidence missing"), ("quality", "Work needs correction"),
    ("measure", "Quantity measured differently"), ("scope", "Outside the approved scope"), ("other", "Other"),
]


class MiqdarCertificateLine(models.Model):
    _name = "miqdar.certificate.line"
    _description = "Certificate line"
    _order = "certificate_id, scope_line_id"
    _rec_name = "key"

    certificate_id = fields.Many2one("miqdar.certificate", required=True, index=True, ondelete="cascade")
    contract_id = fields.Many2one(related="certificate_id.contract_id", store=True, index=True)
    company_id = fields.Many2one(related="certificate_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="certificate_id.currency_id")
    scope_line_id = fields.Many2one("miqdar.scope.line", required=True, index=True, ondelete="restrict")
    key = fields.Char(related="scope_line_id.key", store=True)
    name = fields.Char(related="scope_line_id.name")
    unit_code = fields.Char(related="scope_line_id.unit_id.code", string="Unit")
    status = fields.Selection(
        [("approved", "Approved scope"), ("pending", "Pending variation")], required=True, readonly=True)
    price_unit = fields.Monetary("Rate", readonly=True)
    scope_qty = fields.Float(digits=(16, 3), readonly=True)
    qty_prior = fields.Float("Certified before", digits=(16, 3), readonly=True)
    qty_requested = fields.Float("Requested", digits=(16, 3), readonly=True)
    qty_evidenced = fields.Float("Covered by evidence", digits=(16, 3), readonly=True)
    qty_accepted = fields.Float("Accepted", digits=(16, 3), readonly=True)
    reason_code = fields.Selection(REASONS, readonly=True)
    reason = fields.Text(readonly=True)
    amount_requested = fields.Monetary(readonly=True)
    amount_pending = fields.Monetary(readonly=True)
    amount_deferred = fields.Monetary(readonly=True)
    amount_certified = fields.Monetary(readonly=True)
    measurement_ids = fields.Many2many("miqdar.measurement", readonly=True)
    evidence_ids = fields.Many2many("miqdar.evidence", compute="_compute_evidence")
    resubmission_ids = fields.One2many("miqdar.measurement", "origin_line_id")

    _scope_unique = models.Constraint("UNIQUE (certificate_id, scope_line_id)", "One line per scope item.")
    _quantities = models.Constraint(
        "CHECK (qty_prior >= 0 AND qty_accepted >= 0 AND qty_accepted <= qty_requested "
        "AND qty_prior + qty_requested <= scope_qty AND (status = 'approved' OR qty_accepted = 0))",
        "The accepted quantity must stay within the request and the approved scope.")

    @api.depends("measurement_ids.evidence_ids")
    def _compute_evidence(self):
        for line in self:
            line.evidence_ids = line.measurement_ids.evidence_ids

    def write(self, vals):
        if any(line.certificate_id.state == "certified" for line in self):
            raise UserError(self.env._("An issued certificate never changes."))
        return super().write(vals)

    def unlink(self):
        if any(line.certificate_id.state == "certified" for line in self):
            raise UserError(self.env._("An issued certificate never changes."))
        return super().unlink()

    def _engine_line(self, accepted=None, approved=None):
        self.ensure_one()
        return valuation.Line(
            key=self.key, rate=money(self.env, self.price_unit, self.currency_id),
            scope=quantity(self.env, self.scope_qty), prior=quantity(self.env, self.qty_prior),
            requested=quantity(self.env, self.qty_requested),
            accepted=quantity(self.env, self.qty_accepted) if accepted is None else accepted,
            approved=self.status == "approved" if approved is None else approved,
            indivisible=self.scope_line_id.unit_id.indivisible)

    def _too_early(self):
        """Requested work dated before the scope took effect. It stays on record and is never payable."""
        self.ensure_one()
        scope = self.scope_line_id
        early = self.measurement_ids.filtered(lambda item: not scope._is_effective(item.work_date))
        return quantity(self.env, round(sum(early.mapped("quantity")), 3))

    def _acceptable(self):
        """The most a reviewer can accept: effective work, and inspected if the contract asks for it."""
        self.ensure_one()
        if self.status != "approved":
            return quantity(self.env, 0.0)
        payable = quantity(self.env, self.qty_requested) - self._too_early()
        if not self.contract_id.require_evidence:
            return payable
        return min(payable, quantity(self.env, self.qty_evidenced))

    def _proposed(self):
        """What the evidence supports today. A suggestion, never a decision."""
        return self._acceptable()

    def _open_deferral(self):
        """Requested here, not accepted, and not resubmitted yet."""
        self.ensure_one()
        claimed = sum(self.resubmission_ids.filtered(
            lambda item: item.state in ("submitted", "reviewed")).mapped("quantity"))
        return quantity(self.env, max(0.0, round(self.qty_requested - self.qty_accepted - claimed, 3)))
