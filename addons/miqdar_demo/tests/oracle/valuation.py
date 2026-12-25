"""Independent arithmetic oracle for one invented, untaxed, two-decimal contract.

Amounts are integer fils and quantities are thousandths. No Odoo or third-party
dependencies. The production implementation must be independent of this module.
Run python3 -B -m reference.valuation from the project root.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
import re


FIXTURES = Path(__file__).parent / "fixtures"
FIELDS = ("key", "source", "status", "description", "unit", "scope_qty",
          "unit_price", "prior_qty", "request_qty", "cert_qty", "reason")


def decode(raw: str, digits: int) -> int:
    """Strict dot decimal with bounded precision, no floats."""
    if not isinstance(raw, str) or not re.fullmatch(
            rf"[0-9]{{1,12}}(?:\.[0-9]{{1,{digits}}})?", raw):
        raise ValueError(f"bad unsigned decimal: {raw!r}")
    whole, _, fraction = raw.partition(".")
    return int(whole) * 10**digits + int(fraction.ljust(digits, "0"))


def rounded(num: int, den: int) -> int:
    if num < 0 or den <= 0:
        raise ValueError("invalid unsigned ratio")
    return (2 * num + den) // (2 * den)


@dataclass(frozen=True)
class Terms:
    retention_bp: int = 1000
    retention_cap: int = 4_000_000
    recovery_bp: int = 2000
    paid_advance: int = 9_000_000

    def __post_init__(self):
        fields = (self.retention_bp, self.retention_cap, self.recovery_bp, self.paid_advance)
        if any(type(x) is not int or x < 0 for x in fields):
            raise ValueError("nonnegative integer terms required")
        if self.retention_bp + self.recovery_bp > 10000:
            raise ValueError("rates exceed 100 percent")


def delta(total: int, before: int, rate: int, cap: int) -> int:
    """Deduct only the change in the cumulative rounded target."""
    def target(amount):
        return min(cap, rounded(amount * rate, 10000))
    return target(total) - target(before)


def fixture(n=2):
    with (FIXTURES / f"certificate_{n:02}.csv").open(encoding="utf-8", newline="") as f:
        rows = csv.DictReader(f)
        if tuple(rows.fieldnames or ()) != FIELDS:
            raise ValueError("wrong CSV columns")
        return list(rows)


def evaluate(rows, terms=Terms()):
    """One row per scope item. Certified and requested quantities are period deltas."""
    seen = set()
    scope = prior = request = pending = deferred = gross = 0
    for row in rows:
        if set(row) != set(FIELDS) or not all(isinstance(v, str) for v in row.values()):
            raise ValueError("missing or extra field")
        key = row["key"]
        if key in seen or not re.fullmatch("[A-Z][A-Z0-9_-]{0,31}", key):
            raise ValueError("duplicate or invalid scope key")
        seen.add(key)
        if row["source"] not in ("base", "variation") or row["status"] not in ("approved", "pending"):
            raise ValueError("unknown scope classification")
        if row["unit"] not in ("m2", "each"):
            raise ValueError("unsupported fixture unit")
        qmax, prev, ask, accept = (decode(row[k], 3) for k in
                                  ("scope_qty", "prior_qty", "request_qty", "cert_qty"))
        rate = decode(row["unit_price"], 2)
        if row["unit"] == "each" and any(x % 1000 for x in (qmax, prev, ask, accept)):
            raise ValueError("fractional item")
        if qmax == 0 or rate == 0 or prev + ask > qmax or accept > ask:
            raise ValueError("quantity or price outside contract")
        if accept < ask and not row["reason"].strip():
            raise ValueError("missing explanation")
        def val(q):
            return rounded(q * rate, 1000)
        period_requested = val(prev + ask) - val(prev)
        request += period_requested
        if row["status"] == "pending":
            if row["source"] != "variation" or prev or accept:
                raise ValueError("pending scope cannot be valued")
            pending += period_requested
            continue
        scope += val(qmax)
        prior += val(prev)
        value = val(prev + accept) - val(prev)
        gross += value
        deferred += period_requested - value
    if not seen:
        raise ValueError("empty claim")
    cumulative = prior + gross
    retention = delta(cumulative, prior, terms.retention_bp, terms.retention_cap)
    advance = delta(cumulative, prior, terms.recovery_bp, terms.paid_advance)
    invoice = gross - advance
    current = invoice - retention
    if current < 0:
        raise ValueError("review rounding or terms, no negative installment")
    return dict(scope=scope, prior=prior, request=request, pending=pending,
                deferred=deferred, gross=gross, cumulative=cumulative, advance=advance,
                retention=retention, invoice=invoice, current=current)


def outstanding(result, current_matched=0, retention_matched=0):
    """Compare amounts already matched to each maturity. Never moves money."""
    def left(value, matched):
        if type(matched) is not int or matched < 0 or matched > value:
            raise ValueError("invalid allocation")
        return value - matched
    now = left(result["current"], current_matched)
    held = left(result["retention"], retention_matched)
    return now, held, now + held


if __name__ == "__main__":
    for number in (2, 3):
        print(f"C-{number:03} • synthetic AED, no tax")
        for name, cents in evaluate(fixture(number)).items():
            print(f"{name:14} {cents // 100:>10,}.{cents % 100:02d}")
