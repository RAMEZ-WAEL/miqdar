from odoo import api, fields, models
from odoo.exceptions import ValidationError


class MiqdarUnit(models.Model):
    """Maps a BOQ unit code to a native unit and to the service sold with it."""

    _name = "miqdar.unit"
    _description = "Measured unit"
    _order = "code"
    _rec_name = "code"
    _check_company_auto = True

    code = fields.Char(required=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    uom_id = fields.Many2one("uom.uom", required=True, ondelete="restrict")
    product_id = fields.Many2one("product.product", required=True, ondelete="restrict", check_company=True)
    indivisible = fields.Boolean(help="Counted in whole items, such as doors.")

    _code_unique = models.Constraint("UNIQUE (company_id, code)", "This unit code already exists.")

    @api.constrains("product_id")
    def _check_product(self):
        for unit in self:
            product = unit.product_id
            if product.type != "service" or product.invoice_policy != "delivery" \
                    or product.service_type != "manual" or product.service_tracking != "no":
                raise ValidationError(self.env._(
                    "%s must be a service invoiced on manually delivered quantities, without automatic tasks.",
                    product.display_name))
