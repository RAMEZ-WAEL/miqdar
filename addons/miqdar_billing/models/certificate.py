from datetime import date
from decimal import Decimal

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Command

from odoo.addons.miqdar_core.engine.valuation import round_money
from odoo.addons.miqdar_core.models.tools import isolated, money, quantity


class MiqdarCertificate(models.Model):
    _inherit = "miqdar.certificate"

    billing_link_ids = fields.One2many("miqdar.billing.link", "certificate_id", readonly=True)
    invoice_id = fields.Many2one("account.move", compute="_compute_billing", compute_sudo=True)
    billing_state = fields.Selection([
        ("none", "Not invoiced"), ("nothing", "Nothing to invoice"), ("draft", "Draft invoice"),
        ("open", "Posted, open"), ("partial", "Partly paid"), ("paid", "Paid"),
        ("cancelled", "Invoice cancelled"), ("reversed", "Invoice reversed"), ("exception", "Needs review"),
    ], compute="_compute_billing", compute_sudo=True)
    billing_problem = fields.Text(compute="_compute_billing", compute_sudo=True)
    release_ids = fields.One2many("miqdar.retention.release", "certificate_id", readonly=True)

    @api.depends("state", "billing_link_ids.is_current", "billing_link_ids.move_id.state",
                 "billing_link_ids.move_id.payment_state", "billing_link_ids.move_id.amount_residual",
                 "billing_link_ids.move_id.amount_total", "billing_link_ids.move_id.invoice_date",
                 "billing_link_ids.move_id.invoice_line_ids.price_subtotal")
    def _compute_billing(self):
        """Always derived from the native invoice, so it can never go stale."""
        for certificate in self:
            move = certificate._current_link().move_id
            problems = certificate._move_problems(move) if move else []
            certificate.invoice_id = move
            certificate.billing_problem = "\n".join(problems)
            certificate.billing_state = certificate._derive_billing_state(move, problems)

    def _derive_billing_state(self, move, problems):
        if not move:
            if self.state == "certified" and self.currency_id.is_zero(self.amount_invoice):
                return "nothing"
            return "none"
        if move.state == "cancel":
            return "cancelled"
        if move.payment_state == "reversed":
            return "reversed"
        if problems or move._miqdar_credited():
            return "exception"
        if move.state == "draft":
            return "draft"
        if move.currency_id.is_zero(move.amount_residual):
            return "paid"
        return "partial" if move.currency_id.compare_amounts(move.amount_residual, move.amount_total) else "open"

    def _current_link(self):
        return self.billing_link_ids.filtered("is_current")

    # ---- certification ----

    def action_certify(self, expected_revision=None):
        self._require_role("miqdar_core.group_controller")
        self.sudo().contract_id._check_advance_settled()
        return super().action_certify(expected_revision)

    # ---- creation ----

    def action_create_invoice(self):
        """Create the draft invoice. Pressing it again opens the same invoice."""
        this = self._billing_authority()
        link = this._current_link()
        if link:
            if link.move_id.state == "cancel" or link.move_id.payment_state == "reversed":
                raise UserError(self.env._("The earlier invoice was cancelled or reversed. Reissue it with a reason."))
            return self.action_open_invoice()
        this._create_move(this.issue_date)
        return self.action_open_invoice()

    def action_reissue(self, reason=""):
        """Replace a cancelled or fully reversed invoice, and keep the original link."""
        this = self._billing_authority()
        reason = (reason or self.env.context.get("reissue_reason") or "").strip()
        link = this._current_link()
        if not link or not (link.move_id.state == "cancel" or link.move_id.payment_state == "reversed"):
            raise UserError(self.env._("Cancel the draft or reverse the posted invoice first."))
        if not reason:
            raise UserError(self.env._("Give a reason for the replacement."))
        link.write({"is_current": False})
        link.flush_recordset()
        this._create_move(max(this.contract_id._today(), this.issue_date), replaces=link, reason=reason)
        return self.action_open_invoice()

    def _billing_authority(self):
        self.ensure_one()
        self._require_role("miqdar_billing.group_accountant")
        this = self.sudo()
        this.contract_id._lock_aggregate()
        if this.state != "certified":
            raise UserError(self.env._("Only a certified certificate can be invoiced."))
        if self.env.user in this.certified_by_id | this.reviewed_by_id:
            raise AccessError(self.env._("You certified this work, so another person must invoice it."))
        return this

    def _create_move(self, invoice_date, replaces=None, reason=""):
        if self.currency_id.is_zero(self.amount_invoice):
            raise UserError(self.env._("Nothing is payable on this certificate, so no invoice is needed."))
        self.contract_id._check_order()
        order = self.contract_id.sale_order_id
        order = order.with_company(order.company_id).with_context(lang=order.partner_invoice_id.lang)
        values = {
            **order._prepare_invoice(),
            "invoice_date": invoice_date, "ref": f"{self.contract_id.name} {self.name}",
            "invoice_origin": f"{order.name}, {self.name}",
            "invoice_payment_term_id": self._payment_term(invoice_date).id,
            "invoice_line_ids": [Command.create(line) for line in self._invoice_line_values(order)],
        }
        move = order._create_account_invoices([values])
        self.env["miqdar.billing.link"].create({
            "certificate_id": self.id, "move_id": move.id, "invoice_date": invoice_date,
            "replaces_id": replaces.id if replaces else False, "reason": reason or False})
        self.invalidate_recordset(["billing_link_ids"])
        if problems := self._move_problems(move):
            # The exception rolls the whole transaction back, so no partial invoice survives.
            raise UserError(self.env._("Odoo built a different invoice, so nothing was saved:") + "\n" + "\n".join(problems))
        self.env["miqdar.event"]._log(
            self, "reissue" if replaces else "invoice", version=self.revision, justification=reason or move.ref)
        return move

    def _payment_term(self, invoice_date):
        """A native term with one fixed installment and the balance.

        Odoo gives the last term line the remaining balance, so the retained part
        is the exact invoice total minus the fixed current installment.
        """
        current_days = (self.current_due_date - invoice_date).days
        retained_days = (self.retention_due_date - invoice_date).days
        lines = []
        if self.amount_current and self.amount_retention:
            lines.append({"value": "fixed", "value_amount": self.amount_current,
                          "delay_type": "days_after", "nb_days": current_days})
        lines.append({"value": "percent", "value_amount": 100.0, "delay_type": "days_after",
                      "nb_days": retained_days if self.amount_retention else current_days})
        return self.env["account.payment.term"].create({
            "name": f"{self.contract_id.name} {self.name}", "company_id": self.company_id.id,
            "line_ids": [Command.create(line) for line in lines]})

    def _invoice_line_values(self, order):
        sequence, values = 10, []
        for line in self.line_ids.filtered("qty_accepted").sorted("key"):
            values.append({**line.scope_line_id.sale_line_id.with_env(order.env)._prepare_invoice_line(
                quantity=line.qty_accepted, sequence=sequence), "tax_ids": [Command.clear()]})
            sequence += 1
        rounding = self._rounding_difference()
        if rounding:
            product = self.line_ids.filtered("qty_accepted")[:1].scope_line_id.unit_id.product_id
            values.append({
                "product_id": product.id, "name": order.env._("Cumulative rounding of measured quantities"),
                "quantity": 1.0, "price_unit": float(rounding), "tax_ids": [Command.clear()], "sequence": sequence})
            sequence += 1
        if self.amount_recovery:
            advance = self._advance_order_line()
            values.append({**advance.with_env(order.env)._prepare_invoice_line(
                quantity=-1.0, price_unit=self.amount_recovery, sequence=sequence, extra_tax_data=False,
                name=order.env._("Advance recovered, from invoice %s", self.contract_id.advance_move_id.name)),
                "tax_ids": [Command.clear()]})
        return values

    def _advance_order_line(self):
        lines = self.contract_id.advance_move_id.invoice_line_ids.sale_line_ids.filtered(
            lambda line: line.is_downpayment and not line.display_type)
        if len(lines) != 1:
            raise UserError(self.env._("The advance must sit on exactly one down payment line of the order."))
        return lines

    def _rounding_difference(self):
        """Period value by cumulative rounding, minus what Odoo gets by rounding each line."""
        places, difference = self.currency_id.decimal_places, Decimal(0)
        for line in self.line_ids:
            native = round_money(quantity(self.env, line.qty_accepted)
                                 * money(self.env, line.price_unit, self.currency_id), places)
            difference += money(self.env, line.amount_certified, self.currency_id) - native
        return difference

    # ---- comparison with the native invoice ----

    def _move_problems(self, move):
        """Every difference between the certificate and its invoice, in plain words."""
        self.ensure_one()
        env, currency = self.env, self.currency_id
        link = self.billing_link_ids.filtered(lambda item: item.move_id == move)
        if move.state == "cancel":
            return []
        problems = []

        def differs(actual, expected):
            return currency.compare_amounts(actual, expected) != 0

        if move.move_type != "out_invoice" or move.company_id != self.company_id or move.currency_id != currency \
                or move.partner_id.commercial_partner_id != self.partner_id.commercial_partner_id:
            problems.append(env._("The document type, customer, company or currency changed."))
        if not currency.is_zero(move.amount_tax):
            problems.append(env._("The invoice carries a tax, which this product does not support."))
        if differs(move.amount_total, self.amount_invoice):
            problems.append(env._("The invoice total differs from the certificate."))
        products = move.invoice_line_ids.filtered(lambda line: line.display_type == "product")
        expected = {line.scope_line_id.sale_line_id: line for line in self.line_ids if line.qty_accepted}
        loose = 0.0
        for item in products:
            sale_line = item.sale_line_ids
            if len(sale_line) > 1:
                problems.append(env._("One invoice line points to several order lines."))
            elif not sale_line:
                loose += item.price_subtotal
            elif sale_line.is_downpayment:
                if differs(-item.price_subtotal, self.amount_recovery):
                    problems.append(env._("The recovered advance differs from the certificate."))
            else:
                line = expected.pop(sale_line, None)
                if not line or round(item.quantity, 3) != round(line.qty_accepted, 3) \
                        or differs(item.price_unit, line.price_unit) or item.discount:
                    problems.append(env._("%s differs from the certified quantity or rate.", sale_line.name))
        if expected:
            problems.append(env._("A certified line is missing from the invoice."))
        if differs(loose, float(self._rounding_difference())):
            problems.append(env._("The invoice has lines that are not part of the certificate."))
        if self.amount_recovery and not products.sale_line_ids.filtered("is_downpayment"):
            problems.append(env._("The advance recovery line is missing."))
        if link.invoice_date != move.invoice_date:
            problems.append(env._("The invoice date changed."))
        due = {}
        for line in move._miqdar_maturities():
            due[line.date_maturity] = due.get(line.date_maturity, 0.0) + line.amount_currency
        planned = {self.current_due_date: self.amount_current, self.retention_due_date: self.amount_retention}
        planned = {day: amount for day, amount in planned.items() if amount}
        if set(due) != set(planned) or any(differs(due[day], planned[day]) for day in planned):
            problems.append(env._("The due dates or installments differ from the certificate."))
        return problems

    # ---- settlement ----

    def _maturity(self, day):
        move = self.sudo()._current_link().move_id
        if move.state != "posted" or not day:
            return self.env["account.move.line"]
        return move._miqdar_maturities().filtered(lambda line: line.date_maturity == day)

    def _current_maturity(self):
        return self._maturity(self.amount_current and self.current_due_date)

    def _retained_maturity(self):
        return self._maturity(self.amount_retention and self.retention_due_date)

    def _payment_action(self, line, amount=None):
        """Open Odoo's payment window on one installment. ``amount`` proposes less than its open balance."""
        if not line or line.reconciled:
            raise UserError(self.env._("There is nothing open on this installment."))
        proposed = {} if amount is None else {
            "default_amount": amount, "default_custom_user_amount": amount,
            "default_custom_user_currency_id": self.currency_id.id}
        return {"type": "ir.actions.act_window", "res_model": "account.payment.register",
                "name": self.env._("Register a receipt"), "views": [(False, "form")], "target": "new",
                "context": {"active_model": "account.move.line", "active_ids": line.ids, **proposed}}

    def action_receive_current(self):
        """Open Odoo's payment window on the current installment only."""
        self.ensure_one()
        self._require_role("miqdar_billing.group_accountant")
        return self._payment_action(self._current_maturity())

    def action_receive_retention(self):
        self.ensure_one()
        self._require_role("miqdar_billing.group_accountant")
        line = self._retained_maturity()
        received = line.amount_currency - line.amount_residual_currency
        released = self.currency_id.round(sum(self.sudo().release_ids.mapped("amount")) - received)
        if released <= 0:
            raise UserError(self.env._("The controller has not released this retention yet."))
        partial = self.currency_id.compare_amounts(released, line.amount_residual_currency) < 0
        return self._payment_action(line, released if partial else None)

    def action_open_invoice(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "account.move",
                "res_id": self.sudo()._current_link().move_id.id, "views": [(False, "form")]}

    def action_release_retention(self, amount=None, note=""):
        """Authorize collection of a retained sum that is due. This is not a receipt."""
        self.ensure_one()
        self._require_role("miqdar_core.group_controller")
        this = self.sudo()
        this.contract_id._lock_aggregate()
        line = this._retained_maturity()
        if not line:
            raise UserError(self.env._("There is no posted invoice with a retained installment."))
        today = this.contract_id._today()
        if today < this.retention_due_date:
            raise UserError(self.env._("The retention falls due on %s.", this.retention_due_date))
        left = this.currency_id.round(this.amount_retention - sum(this.release_ids.mapped("amount")))
        amount = left if amount is None else float(money(self.env, amount, this.currency_id))
        if amount <= 0 or this.currency_id.compare_amounts(amount, left) > 0:
            raise UserError(self.env._("Only %s is left to release.", this._shown(money(self.env, max(left, 0.0), this.currency_id))["text"]))
        release = self.env["miqdar.retention.release"].sudo().create({
            "certificate_id": this.id, "amount": amount, "released_on": today,
            "released_by_id": self.env.uid, "note": note or False})
        self.env["miqdar.event"]._log(this, "retention_release", version=this.revision, justification=note or str(amount))
        return release.id

    @api.readonly
    def get_trace(self):
        data = super().get_trace()
        if self.env.user.has_group("miqdar_core.group_viewer"):
            data["settlement"] = self.sudo()._settlement(user_env=self.env)
        return data

    def _settlement(self, as_of=None, user_env=None):
        """Dated settlement next to the frozen certificate."""
        env, contract = self.env, self.contract_id
        as_of = as_of or contract._today()
        if isinstance(as_of, str):
            as_of = date.fromisoformat(as_of)
        link = self._current_link()
        if not link or link.move_id.state != "posted":
            return None
        move, rows = link.move_id, []

        def row(code, label, amount, detail=""):
            rows.append({"code": code, "label": label, "detail": detail,
                         "amount": self._shown(money(env, amount, self.currency_id))})

        states = {
            "settled": env._("settled"), "overdue": env._("overdue"),
            "due_today": env._("due today"), "unmatured": env._("not due yet")}
        for code, received, label, line in (
                ("current", env._("Received for the current installment"), env._("Current installment, open"),
                 self._current_maturity()),
                ("retained", env._("Received for the retained installment"), env._("Retained installment, open"),
                 self._retained_maturity())):
            if line:
                row(f"{code}_received", received, line.amount_currency - line.amount_residual_currency)
                row(code, label, line.amount_residual_currency, env._(
                    "due %(date)s, %(state)s", date=isolated(line.date_maturity), state=states[move._miqdar_due_state(line, as_of)]))
        row("invoice", env._("Open on this invoice"), move.amount_residual, move.name)
        for other in contract._billed_moves() - move:
            if not other.currency_id.is_zero(other.amount_residual):
                row(f"other_{other.id}", env._("Open on another invoice"), other.amount_residual,
                    f"{other.ref or ''} {other.name}".strip())
        row("contract", env._("Open on the whole contract"),
            sum(contract._billed_moves().mapped("amount_residual")))
        records = [self._record(move, move.name)] + [
            self._record(payment, payment.name) for payment in move._miqdar_receipts()]
        return {
            "as_of": as_of.isoformat(), "rows": rows, "problem": self.billing_problem or "",
            "records": self.with_env(user_env)._readable(records) if user_env else []}
