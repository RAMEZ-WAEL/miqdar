from odoo import models
from odoo.exceptions import UserError


class SaleOrder(models.Model):
    _inherit = "sale.order"

    def _create_invoices(self, final=False, grouped=False):
        """Ordinary invoicing never touches a measured contract, alone or in a batch."""
        managed = self.env["miqdar.contract"].sudo().search([("sale_order_id", "in", self.ids)])
        if managed:
            raise UserError(self.env._(
                "These orders are billed from certificates: %s. Remove them from the selection.",
                ", ".join(managed.sale_order_id.mapped("name"))))
        return super()._create_invoices(final=final, grouped=grouped)


class SaleAdvancePaymentInv(models.TransientModel):
    _inherit = "sale.advance.payment.inv"

    def _create_invoices(self, sale_orders):
        contract = self.env["miqdar.contract"].sudo().search([("sale_order_id", "in", sale_orders.ids)])
        if not contract or self.advance_payment_method == "delivered":
            return super()._create_invoices(sale_orders)
        if len(sale_orders) != 1:
            raise UserError(self.env._("Invoice the advance of one measured contract at a time."))
        contract.sudo(False)._check_advance_request(self.advance_payment_method, self.fixed_amount)
        move = super()._create_invoices(sale_orders)
        if contract.currency_id.compare_amounts(move.sudo().amount_total, contract.advance_amount) \
                or not contract.currency_id.is_zero(move.sudo().amount_tax):
            raise UserError(self.env._("The advance invoice differs from the agreed amount, so nothing was saved."))
        contract.write({"advance_move_id": move.id})
        self.env["miqdar.event"]._log(contract, "advance_invoice", justification=str(contract.advance_amount))
        return move
