"""Exact progress valuation for one untaxed, single-currency measured contract.

Money is ``Decimal`` at the currency's precision and quantity is ``Decimal`` at
three places. Rounding is half up and happens at two stated boundaries only:
the cumulative value of a line, and the cumulative target of each deduction.
Period figures are always differences between two rounded cumulative figures, so
splitting work over several certificates can never create or lose a minor unit.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

ENGINE_VERSION = "1"
QTY_PLACES = 3
MAX_ABS = Decimal(10) ** 12
BP = Decimal(10000)
ZERO = Decimal(0)


class ValuationError(ValueError):
    """A business rejection. ``code`` is stable, the ORM layer translates it."""

    def __init__(self, code, **params):
        self.code = code
        self.params = params
        super().__init__(f"{code} {params}" if params else code)


def quantum(places):
    return Decimal(1).scaleb(-places)


def to_decimal(value, places, *, what="value"):
    """Convert input to an exact, finite, unsigned Decimal or reject it.

    Strings are parsed strictly. Floats are accepted only because Odoo returns
    ``numeric`` columns as floats: the shortest repr must already fit the
    declared precision, so an imprecise value is refused rather than rounded.
    """
    if isinstance(value, bool) or value is None:
        raise ValuationError("not_a_number", what=what)
    if isinstance(value, str):
        text = value
        if not text.isascii() or text != text.strip() or not text.replace(".", "", 1).isdigit():
            raise ValuationError("not_a_number", what=what)
        if text.startswith(".") or text.endswith("."):
            raise ValuationError("not_a_number", what=what)
    elif isinstance(value, (int, float, Decimal)):
        text = repr(value) if isinstance(value, float) else str(value)
    else:
        raise ValuationError("not_a_number", what=what)
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise ValuationError("not_a_number", what=what) from None
    if not number.is_finite():
        raise ValuationError("not_a_number", what=what)
    if number < 0:
        raise ValuationError("negative", what=what)
    if number >= MAX_ABS:
        raise ValuationError("too_large", what=what)
    fixed = number.quantize(quantum(places))
    if fixed != number:
        raise ValuationError("precision", what=what, places=places)
    return fixed


def round_money(amount, places=2):
    return amount.quantize(quantum(places), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Policy:
    """Terms frozen on the contract. Rates are integer basis points."""

    recovery_bp: int = 0
    funded_advance: Decimal = ZERO
    retention_bp: int = 0
    retention_cap: Decimal = ZERO

    def __post_init__(self):
        for name in ("recovery_bp", "retention_bp"):
            rate = getattr(self, name)
            if type(rate) is not int or not 0 <= rate <= 10000:
                raise ValuationError("bad_rate", what=name)
        if self.recovery_bp + self.retention_bp > 10000:
            raise ValuationError("rates_exceed_total")
        for name in ("funded_advance", "retention_cap"):
            amount = getattr(self, name)
            if not isinstance(amount, Decimal) or not amount.is_finite() or amount < 0:
                raise ValuationError("negative", what=name)

    def advance_target(self, cumulative, places=2):
        return min(self.funded_advance, round_money(cumulative * self.recovery_bp / BP, places))

    def retention_target(self, cumulative, places=2):
        return min(self.retention_cap, round_money(cumulative * self.retention_bp / BP, places))


@dataclass(frozen=True)
class Line:
    """One scope item. ``requested`` and ``accepted`` are increments of the period."""

    key: str
    rate: Decimal
    scope: Decimal
    prior: Decimal = ZERO
    requested: Decimal = ZERO
    accepted: Decimal = ZERO
    approved: bool = True
    indivisible: bool = False


@dataclass(frozen=True)
class LineResult:
    key: str
    prior: Decimal
    requested: Decimal
    pending: Decimal
    deferred: Decimal
    certified: Decimal
    scope: Decimal


@dataclass(frozen=True)
class Result:
    scope: Decimal
    prior: Decimal
    requested: Decimal
    pending: Decimal
    eligible: Decimal
    deferred: Decimal
    certified: Decimal
    cumulative: Decimal
    recovery: Decimal
    retention: Decimal
    invoice: Decimal
    current: Decimal
    recovery_to_date: Decimal
    retention_to_date: Decimal
    lines: tuple = field(default_factory=tuple)

    TOTALS = ("scope", "prior", "requested", "pending", "eligible", "deferred", "certified",
              "cumulative", "recovery", "retention", "invoice", "current",
              "recovery_to_date", "retention_to_date")

    def totals(self):
        return {name: getattr(self, name) for name in self.TOTALS}


def _line(line, places):
    if line.scope <= 0 or line.rate <= 0:
        raise ValuationError("empty_scope", key=line.key)
    if line.indivisible and any(
            q != q.to_integral_value() for q in (line.scope, line.prior, line.requested, line.accepted)):
        raise ValuationError("fractional_item", key=line.key)
    if min(line.prior, line.requested, line.accepted) < 0:
        raise ValuationError("negative", what=line.key)
    if line.accepted > line.requested:
        raise ValuationError("accepted_over_requested", key=line.key)
    if line.prior + line.requested > line.scope:
        raise ValuationError("over_scope", key=line.key)

    def value(quantity):
        return round_money(quantity * line.rate, places)

    before = value(line.prior)
    asked = value(line.prior + line.requested) - before
    if not line.approved:
        if line.prior or line.accepted:
            raise ValuationError("pending_valued", key=line.key)
        return LineResult(line.key, ZERO, asked, asked, ZERO, ZERO, ZERO)
    certified = value(line.prior + line.accepted) - before
    return LineResult(line.key, before, asked, ZERO, asked - certified, certified, value(line.scope))


def evaluate(lines, policy, *, recorded=None, places=2):
    """Value a period.

    ``recorded`` optionally carries the ``certified``, ``recovery`` and
    ``retention`` totals already issued. When the frozen policy no longer
    reproduces them, the case goes to review instead of being revalued.
    """
    lines = tuple(lines)
    if not lines:
        raise ValuationError("no_lines")
    if len({line.key for line in lines}) != len(lines):
        raise ValuationError("duplicate_key")
    rows = tuple(_line(line, places) for line in lines)

    def total(name):
        return sum((getattr(row, name) for row in rows), ZERO)

    prior, certified = total("prior"), total("certified")
    cumulative = prior + certified
    recovered_before = policy.advance_target(prior, places)
    retained_before = policy.retention_target(prior, places)
    if recorded is not None:
        expected = {"certified": prior, "recovery": recovered_before, "retention": retained_before}
        for name, amount in expected.items():
            if recorded[name] != amount:
                raise ValuationError("history_mismatch", what=name,
                                     recorded=str(recorded[name]), expected=str(amount))
    recovery = policy.advance_target(cumulative, places) - recovered_before
    retention = policy.retention_target(cumulative, places) - retained_before
    invoice = certified - recovery
    current = invoice - retention
    if min(recovery, retention, invoice, current) < 0:
        raise ValuationError("negative_installment")
    result = Result(
        scope=total("scope"), prior=prior, requested=total("requested"), pending=total("pending"),
        eligible=total("requested") - total("pending"), deferred=total("deferred"),
        certified=certified, cumulative=cumulative, recovery=recovery, retention=retention,
        invoice=invoice, current=current,
        recovery_to_date=recovered_before + recovery, retention_to_date=retained_before + retention,
        lines=rows)
    check_identities(result)
    return result


def check_identities(result):
    """Conservation rules. A failure is a defect, never a user error."""
    rules = {
        "requested": result.requested == result.pending + result.deferred + result.certified,
        "certified": result.certified == result.recovery + result.invoice,
        "invoice": result.invoice == result.current + result.retention,
        "scope": result.cumulative <= result.scope,
    }
    broken = [name for name, holds in rules.items() if not holds]
    if broken:
        raise ValuationError("identity", what=",".join(broken))


def gap_steps(result):
    """Ordered explanation of the distance from the request to the installment."""
    return (
        ("pending", result.pending),
        ("deferred", result.deferred),
        ("recovery", result.recovery),
        ("retention", result.retention),
    )
