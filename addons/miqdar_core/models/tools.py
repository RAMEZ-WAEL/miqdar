"""Bridge between Odoo values and the exact engine."""
from decimal import Decimal

from odoo.exceptions import UserError

from ..engine.valuation import QTY_PLACES, ValuationError, to_decimal


class StaleRevisionError(UserError):
    """The caller decided on something other than the current revision."""


def quantity(env, value):
    return checked(env, to_decimal, value, QTY_PLACES, what="quantity")


def money(env, value, currency):
    return checked(env, to_decimal, value, currency.decimal_places, what="amount")


def checked(env, function, *args, **kwargs):
    """Run an engine call and translate its rejection for the user."""
    try:
        return function(*args, **kwargs)
    except ValuationError as error:
        raise UserError(explain(env, error)) from error


def explain(env, error):
    key, what = error.params.get("key", ""), error.params.get("what", "")
    messages = {
        "not_a_number": env._("Enter a plain positive number for %s.", what),
        "negative": env._("A negative value is not allowed (%s).", what),
        "too_large": env._("The value is too large (%s).", what),
        "precision": env._("Too many decimal places (%s).", what),
        "bad_rate": env._("A deduction rate must be between 0 and 100 percent."),
        "rates_exceed_total": env._("Advance recovery and retention together exceed 100 percent."),
        "no_lines": env._("There is no scope line to value."),
        "duplicate_key": env._("The same scope key appears twice."),
        "empty_scope": env._("%s has no quantity or no price.", key),
        "fractional_item": env._("%s is counted in whole items.", key),
        "accepted_over_requested": env._("%s: the accepted quantity exceeds the request.", key),
        "over_scope": env._("%s: the request exceeds the approved scope.", key),
        "pending_valued": env._("%s is a pending variation and cannot be valued.", key),
        "history_mismatch": env._(
            "The issued certificates no longer agree with the contract terms (%(what)s: recorded "
            "%(recorded)s, expected %(expected)s). Review the terms, nothing was revalued.",
            what=what, recorded=error.params.get("recorded", ""), expected=error.params.get("expected", "")),
        "negative_installment": env._("The deductions exceed the certified value of this period. Review the terms."),
    }
    return messages.get(error.code) or env._("The valuation is inconsistent and was stopped (%s).", error.code)


def isolated(value):
    """Keep a date or an amount in one piece inside a right to left sentence."""
    return f"\u2066{value}\u2069"


def compact(value):
    """Quantity for people and inputs. "50.000 m2" would read as fifty thousand in many countries."""
    return format(Decimal(value).normalize(), "f")


def text(value):
    """Shortest exact text of a quantity or amount, for payloads."""
    value = value if isinstance(value, Decimal) else Decimal(str(value))
    return format(value, "f")
