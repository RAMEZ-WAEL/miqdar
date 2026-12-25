from .engine.valuation import QTY_PLACES


def keep_measured_quantities(env):
    """Odoo keeps two decimal places in quantities by default, which would round 100.125 to 100.13.

    The accuracy is only ever raised, so no stored value of another application changes.
    """
    accuracy = env["decimal.precision"].search([("name", "=", "Product Unit")])
    if accuracy.digits < QTY_PLACES:
        accuracy.digits = QTY_PLACES
