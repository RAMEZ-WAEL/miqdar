from odoo import models
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = "account.move"

    def _miqdar_maturities(self):
        """Receivable installments of an invoice."""
        return self.line_ids.filtered(lambda line: line.display_type == "payment_term").sorted("date_maturity")

    def _miqdar_matches(self):
        """Yield ``(counterpart move, amount)`` for every native partial reconciliation."""
        for line in self._miqdar_maturities():
            for partial in line.matched_credit_ids:
                yield partial.credit_move_id.move_id, partial.debit_amount_currency

    def _miqdar_receipts(self):
        """Matched amount per counterpart, credit notes excluded."""
        amounts = {}
        for move, amount in self._miqdar_matches():
            if move.move_type != "out_refund":
                amounts[move] = amounts.get(move, 0.0) + amount
        return amounts

    def _miqdar_credited(self):
        return any(move.move_type == "out_refund" for move, _amount in self._miqdar_matches())

    def _miqdar_due_state(self, line, as_of):
        if line.reconciled or line.currency_id.is_zero(line.amount_residual_currency):
            return "settled"
        if line.date_maturity < as_of:
            return "overdue"
        return "due_today" if line.date_maturity == as_of else "unmatured"

    def _post(self, soft=True):
        """Stop a managed invoice that no longer equals its certificate.

        Ordinary invoices leave this method untouched after one indexed lookup.
        """
        invoices = self.filtered(lambda move: move.move_type == "out_invoice")
        orders = invoices.sudo().line_ids.sale_line_ids.order_id
        links = self.env["miqdar.billing.link"].sudo().search([("move_id", "in", invoices.ids)]) if invoices else ()
        contracts = self.env["miqdar.contract"].sudo().search([("sale_order_id", "in", orders.ids)]) if orders else ()
        if links or contracts:
            by_move = {link.move_id: link for link in links}
            for move in invoices.sudo():
                link = by_move.get(move)
                if link:
                    if not link.is_current:
                        raise UserError(self.env._("%s was replaced and cannot be posted.", move.display_name))
                    if problems := link.certificate_id._move_problems(move):
                        raise UserError("\n".join(problems))
                    continue
                managed = [item for item in contracts if item.sale_order_id in move.line_ids.sale_line_ids.order_id]
                if any(item.advance_move_id != move for item in managed):
                    raise UserError(self.env._(
                        "%s bills measured work without a certificate. Invoice it from the certificate instead.",
                        move.display_name))
        return super()._post(soft)
