from decimal import ROUND_HALF_UP, Decimal

from odoo import api, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import formatLang


class MiqdarContract(models.Model):
    _inherit = "miqdar.contract"

    @api.readonly
    def get_purchase_exposure(self):
        """Ordered, billed and still committed purchase cost of the contract project.

        Billed cost comes from posted vendor bills and credit notes. The commitment
        is what a confirmed order still expects. This is not a profit and loss.
        """
        self.ensure_one()
        if not self.env.user.has_group("miqdar_cost.group_cost"):
            raise AccessError(self.env._("Your role does not allow this step."))
        self.check_access("read")
        this = self.sudo()
        account = this.project_id.account_id
        currency = this.currency_id
        orders = self._exposure_lines(this, account) if account else []
        totals = {name: sum((row[name] for row in orders), Decimal(0)) for name in ("ordered", "billed", "committed")}

        def shown(amount):
            return {"value": format(amount, "f"), "text": formatLang(self.env, float(amount), currency_obj=currency)}

        return {
            "contract": this.name, "project": this.project_id.name, "currency": currency.name,
            "as_of": this._today().isoformat(), "account": account.name or "",
            "totals": {name: shown(amount) for name, amount in totals.items()},
            "exposure": shown(totals["billed"] + totals["committed"]),
            "rows": [{**row, **{name: shown(row[name]) for name in totals}} for row in orders]}

    def _exposure_lines(self, this, account):
        lines = self.env["purchase.order.line"].sudo().search([
            ("company_id", "=", this.company_id.id), ("display_type", "=", False),
            ("analytic_distribution", "in", account.ids)], order="order_id, id")
        rows = []
        for line in lines:
            if line.currency_id != this.currency_id:
                raise UserError(self.env._(
                    "%s is in another currency. This view covers the contract currency only.", line.order_id.name))
            confirmed = line.order_id.state in ("purchase", "done")
            ordered = self._share(line.price_subtotal, line, account) if confirmed else Decimal(0)
            bills = line.invoice_lines.filtered(lambda item: item.parent_state == "posted")
            # ``balance`` is signed, so a posted credit note reduces the billed cost by itself.
            billed = sum((self._share(item.balance, item, account) for item in bills), Decimal(0))
            whole = Decimal(str(this.currency_id.round(sum(bills.mapped("balance")))))
            open_part = max(Decimal(str(line.price_subtotal)) - whole, Decimal(0)) if confirmed else Decimal(0)
            committed = self._share(float(open_part), line, account)
            if not (ordered or billed):
                continue
            rows.append({
                "id": line.id, "order": line.order_id.name, "order_id": line.order_id.id,
                "supplier": line.partner_id.name, "name": line.name or line.product_id.display_name, "state": line.order_id.state,
                "ordered": ordered, "billed": billed, "committed": committed,
                "bills": [{"id": move.id, "name": move.name, "date": str(move.date)} for move in bills.move_id]})
        return rows

    def _share(self, amount, record, account):
        """Part of an amount that the analytic distribution gives to the project."""
        percent = sum((Decimal(str(value)) for key, value in (record.analytic_distribution or {}).items()
                       if str(account.id) in key.split(",")), Decimal(0))
        places = Decimal(1).scaleb(-self.currency_id.decimal_places)
        return (Decimal(str(amount)) * percent / 100).quantize(places, rounding=ROUND_HALF_UP)

    def action_open_exposure(self):
        self.ensure_one()
        return {"type": "ir.actions.client", "tag": "miqdar_cost.exposure",
                "name": self.env._("Purchase exposure"), "params": {"contract_id": self.id},
                "context": {"active_id": self.id}}
