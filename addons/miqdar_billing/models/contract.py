from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command
from odoo.tools import formatLang


class MiqdarContract(models.Model):
    _inherit = "miqdar.contract"

    accountant_id = fields.Many2one("res.users", domain=[("share", "=", False)])
    advance_move_id = fields.Many2one("account.move", "Advance invoice", readonly=True, copy=False, ondelete="restrict")
    advance_received = fields.Monetary(compute="_compute_position")
    open_balance = fields.Monetary(compute="_compute_position")

    def _guarded_names(self):
        return super()._guarded_names() | {"advance_move_id"}

    @api.depends("advance_move_id.amount_residual", "advance_move_id.state",
                 "certificate_ids.billing_link_ids.move_id.amount_residual")
    def _compute_position(self):
        for contract in self:
            contract.advance_received = contract._funded_advance()
            contract.open_balance = sum(contract.sudo()._billed_moves().mapped("amount_residual"))

    def _funded_advance(self):
        """Cash matched to the advance invoice. A credit note is not cash."""
        self.ensure_one()
        move = self.sudo().advance_move_id
        if move.state != "posted":
            return 0.0
        return self.currency_id.round(sum(move._miqdar_receipts().values()))

    def _check_advance_settled(self):
        """Stop a certificate while the advance is still open.

        Recovery is a cumulative target of the advance received. A receipt after a certificate would change what
        that certificate should have recovered, and every later valuation would refuse the history.
        """
        self.ensure_one()
        move, currency = self.advance_move_id, self.currency_id
        if not self.recovery_bp or move.state not in ("draft", "posted") or move.payment_state == "reversed" \
                or currency.is_zero(move.amount_residual):
            return
        raise UserError(self.env._(
            "The advance invoice still has %s open. Register its receipt, or reverse what will not be paid. "
            "Recovery starts with the first certificate and cannot change later.",
            formatLang(self.env, move.amount_residual, currency_obj=currency)))

    def _billed_moves(self):
        """Posted invoices of the contract: the advance and the current certificate invoices."""
        links = self.env["miqdar.billing.link"].search([("contract_id", "in", self.ids), ("is_current", "=", True)])
        return (self.advance_move_id | links.move_id).filtered(lambda move: move.state == "posted")

    def _check_advance_request(self, method, amount):
        """Authority for the one native down payment of a measured contract."""
        self.ensure_one()
        self._require_role("miqdar_billing.group_accountant")
        this = self.sudo()
        this._lock_aggregate()
        if this.state != "active":
            raise UserError(self.env._("Activate the measured contract first."))
        live = this.advance_move_id
        if live and live.state != "cancel" and live.payment_state != "reversed":
            raise UserError(self.env._("The advance invoice already exists: %s", live.display_name))
        if live and this._issued():
            raise UserError(self.env._("Certificates already recovered part of the advance. Review them first."))
        if this.recovery_bp and this._issued():
            raise UserError(self.env._(
                "Recovery starts with the first certificate, and it was issued without an advance. "
                "Agree a separate contract for an advance now."))
        if method != "fixed" or not this.advance_amount \
                or this.currency_id.compare_amounts(amount, this.advance_amount):
            raise UserError(self.env._("The advance must be one fixed amount, equal to the agreed advance."))

    def action_create_advance_invoice(self):
        """Use Odoo's own down payment wizard. The guard and the link sit in its extension."""
        self.ensure_one()
        self._require_role("miqdar_billing.group_accountant")
        order = self.sale_order_id
        wizard = self.env["sale.advance.payment.inv"].sudo().create({
            "sale_order_ids": [Command.set(order.ids)], "advance_payment_method": "fixed",
            "fixed_amount": self.advance_amount})
        wizard._create_invoices(order.sudo())
        return self.action_open_advance()

    def action_open_advance(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "account.move",
                "res_id": self.advance_move_id.id, "views": [(False, "form")]}

    def action_export(self):
        self.ensure_one()
        return {"type": "ir.actions.act_url", "target": "self", "url": f"/miqdar/reconciliation/{self.id}.csv"}

    def _position(self, as_of=None):
        """Contract settlement split by due state, read from native maturities."""
        self.ensure_one()
        as_of = as_of or self._today()
        totals = dict.fromkeys(("collected", "overdue", "due_today", "unmatured"), 0.0)
        for move in self._billed_moves():
            totals["collected"] += sum(move._miqdar_receipts().values())
            for line in move._miqdar_maturities():
                state = move._miqdar_due_state(line, as_of)
                if state != "settled":
                    totals[state] += line.amount_residual_currency
        return {name: self.currency_id.round(value) for name, value in totals.items()}

    def _cron_retention_reminders(self):
        """Remind the controller two weeks before a retained sum falls due."""
        for contract in self.search([("state", "=", "active"), ("controller_id", "!=", False)]):
            limit = fields.Date.add(contract._today(), days=14)
            for certificate in contract._issued():
                line = certificate._retained_maturity()
                if not line or line.reconciled or certificate.retention_due_date > limit:
                    continue
                summary = self.env._("Retention of %s falls due", certificate.name)
                if summary not in certificate.activity_ids.mapped("summary"):
                    certificate.with_context(mail_activity_quick_update=True).activity_schedule(
                        "mail.mail_activity_data_todo", date_deadline=certificate.retention_due_date,
                        user_id=contract.controller_id.id, summary=summary)
