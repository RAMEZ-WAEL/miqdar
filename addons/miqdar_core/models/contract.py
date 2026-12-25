from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import SQL

from ..engine import canonical, valuation
from ..engine.valuation import QTY_PLACES
from .tools import checked, money, quantity, text

TERMS = frozenset({
    "sale_order_id", "project_id", "recovery_bp", "retention_bp", "retention_cap", "advance_amount",
    "payment_days", "retention_days", "require_evidence", "timezone",
})


class MiqdarContract(models.Model):
    _name = "miqdar.contract"
    _description = "Measured contract"
    _inherit = ["mail.thread", "mail.activity.mixin", "miqdar.guarded.mixin"]
    _order = "id desc"
    _check_company_auto = True
    _guarded_fields = frozenset({"state", "lock_version", "boq_version", "baseline_sha256"})

    name = fields.Char(required=True)
    sale_order_id = fields.Many2one("sale.order", required=True, ondelete="restrict", check_company=True)
    project_id = fields.Many2one("project.project", required=True, ondelete="restrict", check_company=True)
    company_id = fields.Many2one(related="sale_order_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    partner_id = fields.Many2one(string="Customer", related="sale_order_id.partner_id", store=True)
    state = fields.Selection(
        [("draft", "Preparing"), ("active", "Active"), ("closed", "Closed")],
        default="draft", required=True, readonly=True, copy=False, tracking=True)

    recovery_bp = fields.Integer(
        "Advance recovery (basis points)", help="2000 means 20 percent of the cumulative certified value.")
    advance_amount = fields.Monetary("Advance agreed")
    retention_bp = fields.Integer(
        "Retention (basis points)", help="1000 means 10 percent of the cumulative certified value.")
    retention_cap = fields.Monetary()
    payment_days = fields.Integer("Current installment due after (days)", default=30)
    retention_days = fields.Integer("Retained installment due after (days)", default=365)
    require_evidence = fields.Boolean(
        default=True, help="Accepted quantity cannot exceed the quantity covered by validated evidence.")
    timezone = fields.Char(default="Asia/Dubai", required=True, help="Calendar that decides cut-off and due dates.")
    demo_date = fields.Date(help="Fixed business date for a reproducible demonstration. Leave empty in normal use.")

    engineer_ids = fields.Many2many("res.users", string="Site engineers", domain=[("share", "=", False)])
    surveyor_id = fields.Many2one("res.users", string="Quantity surveyor", domain=[("share", "=", False)])
    controller_id = fields.Many2one("res.users", string="Commercial controller", domain=[("share", "=", False)])
    assignment_ids = fields.One2many("miqdar.assignment", "contract_id", string="Client representatives")

    boq_version = fields.Integer("BOQ version", readonly=True, copy=False)
    baseline_sha256 = fields.Char("Baseline digest", readonly=True, copy=False)
    lock_version = fields.Integer(readonly=True, copy=False)

    scope_line_ids = fields.One2many("miqdar.scope.line", "contract_id")
    variation_ids = fields.One2many("miqdar.variation", "contract_id")
    certificate_ids = fields.One2many("miqdar.certificate", "contract_id")
    measurement_ids = fields.One2many("miqdar.measurement", "contract_id")
    event_ids = fields.One2many("miqdar.event", "contract_id")

    approved_scope = fields.Monetary(compute="_compute_totals")
    certified_amount = fields.Monetary(compute="_compute_totals")
    remaining_scope = fields.Monetary(compute="_compute_totals")

    _order_unique = models.Constraint("UNIQUE (sale_order_id)", "This order already has a measured contract.")
    _terms_check = models.Constraint(
        "CHECK (recovery_bp >= 0 AND retention_bp >= 0 AND recovery_bp + retention_bp <= 10000 "
        "AND retention_cap >= 0 AND advance_amount >= 0 AND payment_days >= 0 AND retention_days > payment_days)",
        "Check the rates, the cap and the due days. Retention must fall due after the current installment.")

    @api.depends("scope_line_ids.status", "scope_line_ids.quantity", "certificate_ids.state")
    def _compute_totals(self):
        for contract in self:
            approved = contract.scope_line_ids.filtered(lambda line: line.status == "approved")
            contract.approved_scope = sum(approved.mapped("amount"))
            contract.certified_amount = sum(contract.certificate_ids.filtered(
                lambda cert: cert.state == "certified").mapped("amount_certified"))
            contract.remaining_scope = contract.approved_scope - contract.certified_amount

    @api.constrains("timezone")
    def _check_timezone(self):
        for contract in self:
            try:
                ZoneInfo(contract.timezone)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValidationError(self.env._("Unknown time zone: %s", contract.timezone)) from None

    def write(self, vals):
        if TERMS & set(vals) and any(contract.state != "draft" for contract in self):
            raise UserError(self.env._(
                "The terms are frozen. Issued certificates are never revalued, "
                "agree a separate contract for new terms."))
        return super().write(vals)

    def unlink(self):
        if any(contract.state != "draft" for contract in self):
            raise UserError(self.env._("Only a contract in preparation can be deleted."))
        return super().unlink()

    # ---- consistency ----

    def _lock_aggregate(self):
        """Serialise every decision on a contract.

        Odoo runs at REPEATABLE READ. A plain ``SELECT FOR UPDATE`` would wait and
        then continue on a stale snapshot when the other transaction changed only
        child rows. Updating the counter makes the waiter fail with a serialisation
        error instead, and Odoo retries the request from a fresh transaction.
        """
        self.env.flush_all()
        for contract_id in sorted(self.ids):
            self.env.cr.execute(SQL(
                "UPDATE miqdar_contract SET lock_version = lock_version + 1 WHERE id = %s", contract_id))
        self.invalidate_recordset(["lock_version"])

    def _today(self):
        self.ensure_one()
        return self.demo_date or datetime.now(ZoneInfo(self.timezone)).date()

    # ---- policy and history ----

    def _funded_advance(self):
        """Advance that native documents prove as received. Billing extends this."""
        self.ensure_one()
        return 0.0

    def _policy(self):
        self.ensure_one()
        currency = self.currency_id
        return checked(
            self.env, valuation.Policy,
            recovery_bp=self.recovery_bp, funded_advance=money(self.env, self._funded_advance(), currency),
            retention_bp=self.retention_bp, retention_cap=money(self.env, self.retention_cap, currency))

    def _issued(self):
        return self.certificate_ids.filtered(lambda cert: cert.state == "certified").sorted("sequence")

    def _recorded_totals(self):
        """Totals of issued certificates, read from their records."""
        self.ensure_one()
        issued = self._issued()

        def total(name):
            return money(self.env, self.currency_id.round(sum(issued.mapped(name))), self.currency_id)

        return {"certified": total("amount_certified"), "recovery": total("amount_recovery"),
                "retention": total("amount_retention")}

    # ---- activation ----

    def action_activate(self):
        self.ensure_one()
        self._require_role("miqdar_core.group_controller")
        self._lock_aggregate()
        if self.state != "draft":
            raise UserError(self.env._("This contract is already active."))
        self._check_order()
        self._policy()
        payload = self._baseline_payload()
        self.sudo().write({
            "state": "active", "boq_version": 1, "baseline_sha256": canonical.digest(payload)})
        self.scope_line_ids.sudo().write({"version_from": 1})
        self.env["miqdar.event"]._log(self, "activate", version=1, justification=self.baseline_sha256)

    def _baseline_payload(self):
        return {
            "order": self.sale_order_id.name, "project": self.project_id.id, "currency": self.currency_id.name,
            "lines": [{"key": line.key, "quantity": text(quantity(self.env, line.quantity)),
                       "price": text(money(self.env, line.price_unit, self.currency_id))}
                      for line in self.scope_line_ids.sorted("key")],
        }

    def _check_order(self):
        """Refuse what this product does not support, before any document exists."""
        order = self.sale_order_id
        problems = []
        if self.env["decimal.precision"].precision_get("Product Unit") < QTY_PLACES:
            problems.append(self.env._(
                "Set the decimal accuracy of Product Unit to %s, or Odoo rounds the measured quantities.", QTY_PLACES))
        if order.state != "sale":
            problems.append(self.env._("Confirm the sales order first."))
        if order.currency_id != self.currency_id:
            problems.append(self.env._("Foreign currency contracts are not supported."))
        if order.project_id != self.project_id:
            problems.append(self.env._("Link the sales order to the contract project."))
        if not self.scope_line_ids:
            problems.append(self.env._("Import the bill of quantities first."))
        lines = order.order_line.filtered(lambda line: not line.display_type and not line.is_downpayment)
        if lines - self.scope_line_ids.sale_line_id:
            problems.append(self.env._("Some order lines are not part of the measured scope."))
        # A variation reaches the order only when it is approved.
        for line in self.scope_line_ids.filtered(lambda line: line.status == "approved"):
            problems += line._order_problems()
        if problems:
            raise UserError("\n".join(dict.fromkeys(problems)))

    def action_open_trace(self):
        self.ensure_one()
        certificate = self.certificate_ids.filtered(
            lambda cert: cert.state != "withdrawn").sorted("sequence")[-1:]
        if not certificate:
            raise UserError(self.env._("Prepare the first certificate, then trace it here."))
        return certificate.action_open_trace()

    def action_open_order(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "sale.order",
                "res_id": self.sale_order_id.id, "views": [(False, "form")]}


class MiqdarAssignment(models.Model):
    """A named client representative. Revoking it closes the portal at once."""

    _name = "miqdar.assignment"
    _description = "Client representative"
    _rec_name = "user_id"

    contract_id = fields.Many2one("miqdar.contract", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)
    user_id = fields.Many2one("res.users", required=True, ondelete="restrict", domain=[("share", "=", True)])
    active = fields.Boolean(default=True)

    _user_unique = models.Constraint("UNIQUE (contract_id, user_id)", "This representative is already assigned.")

    @api.constrains("user_id", "contract_id")
    def _check_client(self):
        for assignment in self:
            customer = assignment.contract_id.partner_id.commercial_partner_id
            user = assignment.user_id.sudo()
            if not user._is_portal() or user.partner_id.commercial_partner_id != customer:
                raise ValidationError(self.env._(
                    "%s must be a portal user of the customer.", assignment.user_id.name))

    @api.model_create_multi
    def create(self, vals_list):
        assignments = super().create(vals_list)
        for assignment in assignments:
            self.env["miqdar.event"]._log(assignment, "assign", justification=assignment.user_id.name)
        return assignments

    def write(self, vals):
        if set(vals) - {"active"}:
            raise UserError(self.env._("Revoke this representative and assign another one."))
        result = super().write(vals)
        for assignment in self:
            self.env["miqdar.event"]._log(
                assignment, "assign" if assignment.active else "revoke", justification=assignment.user_id.name)
        return result
