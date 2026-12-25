"""The production engine against the independent oracle and hand-written cases."""
from dataclasses import replace
from decimal import Decimal as D
import json
import random
import unittest

from tests.oracle import valuation as oracle
from tests.support import load_engine

engine = load_engine().valuation
GOLDEN = engine.Policy(2000, D("90000.00"), 1000, D("40000.00"))


def to_line(row):
    return engine.Line(
        key=row["key"], rate=engine.to_decimal(row["unit_price"], 2),
        scope=engine.to_decimal(row["scope_qty"], 3), prior=engine.to_decimal(row["prior_qty"], 3),
        requested=engine.to_decimal(row["request_qty"], 3),
        accepted=engine.to_decimal(row["cert_qty"], 3),
        approved=row["status"] == "approved", indivisible=row["unit"] == "each")


def as_oracle(result):
    names = {"scope": "scope", "prior": "prior", "request": "requested", "pending": "pending",
             "deferred": "deferred", "gross": "certified", "cumulative": "cumulative",
             "advance": "recovery", "retention": "retention", "invoice": "invoice",
             "current": "current"}
    return {theirs: int(getattr(result, ours) * 100) for theirs, ours in names.items()}


def line(key="A1", rate="1.00", scope="1000", prior="0", asked="0", accepted=None, **extra):
    return engine.Line(key, D(rate), D(scope), D(prior), D(asked),
                       D(asked if accepted is None else accepted), **extra)


class GoldenCase(unittest.TestCase):
    def test_published_certificates(self):
        expected = json.loads((oracle.FIXTURES / "expected.json").read_text())
        for number in (2, 3):
            with self.subTest(number=number):
                result = engine.evaluate(map(to_line, oracle.fixture(number)), GOLDEN)
                self.assertEqual(as_oracle(result), expected[f"C-{number:03}"])

    def test_first_certificate(self):
        result = engine.evaluate([
            line("F01", "400.00", "1000", asked="400"),
            line("C02", "200.00", "2000", asked="700"),
            line("D03", "2000.00", "100"), line("V01", "1000.00", "50")], GOLDEN)
        self.assertEqual(
            (result.certified, result.recovery, result.invoice, result.current, result.retention),
            (D(300000), D(60000), D(240000), D(210000), D(30000)))

    def test_ninety_thousand_is_fully_explained(self):
        result = engine.evaluate(map(to_line, oracle.fixture(2)), GOLDEN)
        self.assertEqual([amount for _, amount in engine.gap_steps(result)],
                         [D(30000), D(20000), D(30000), D(10000)])
        self.assertEqual(sum(a for _, a in engine.gap_steps(result)), result.requested - result.current)

    def test_random_contracts_match_oracle(self):
        rng = random.Random(20261225)
        for _ in range(400):
            rows = []
            for index in range(rng.randint(1, 6)):
                each = rng.random() < 0.3
                unit = 1000 if each else 1
                scope = rng.randrange(1, 5000) * (1000 if each else 7)
                prior = rng.randrange(0, scope + 1) // unit * unit
                asked = rng.randrange(0, scope - prior + 1) // unit * unit
                taken = rng.randrange(0, asked + 1) // unit * unit
                pending = rng.random() < 0.2
                if pending:
                    prior = taken = 0
                rows.append({
                    "key": f"K{index}", "source": "variation" if pending else "base",
                    "status": "pending" if pending else "approved", "description": "x",
                    "unit": "each" if each else "m2", "reason": "why",
                    "unit_price": f"{rng.randrange(1, 999999) / 100:.2f}",
                    **{name: f"{value // 1000}.{value % 1000:03d}" for name, value in (
                        ("scope_qty", scope), ("prior_qty", prior),
                        ("request_qty", asked), ("cert_qty", taken))}})
            retention, recovery = rng.randrange(0, 5001), rng.randrange(0, 5001)
            cap, paid = rng.randrange(0, 10**8), rng.randrange(0, 10**8)
            terms = oracle.Terms(retention, cap, recovery, paid)
            policy = engine.Policy(recovery, D(paid) / 100, retention, D(cap) / 100)
            try:
                expected = oracle.evaluate(rows, terms)
            except ValueError:
                # One minor unit of rounding may exceed a tiny period value.
                with self.assertRaises(engine.ValuationError):
                    engine.evaluate(map(to_line, rows), policy)
                continue
            self.assertEqual(as_oracle(engine.evaluate(map(to_line, rows), policy)), expected)

    def test_labels_do_not_change_arithmetic(self):
        rows = oracle.fixture(2)
        random.Random(3).shuffle(rows)
        for index, row in enumerate(rows):
            row["key"], row["description"] = f"ZZ{index}", "renamed"
        result = engine.evaluate(map(to_line, rows), GOLDEN)
        self.assertEqual(result.current, D(130000))


class Boundaries(unittest.TestCase):
    def test_periods_never_lose_a_minor_unit(self):
        whole = engine.evaluate([line(rate="0.35", asked="1.000")], engine.Policy())
        total, prior = D(0), D(0)
        for step in ("0.333", "0.333", "0.334"):
            part = engine.evaluate([line(rate="0.35", prior=str(prior), asked=step)], engine.Policy())
            total, prior = total + part.certified, prior + D(step)
        self.assertEqual(total, whole.certified)

    def test_half_up(self):
        self.assertEqual(engine.evaluate([line(rate="0.01", asked="0.500")], engine.Policy()).certified,
                         D("0.01"))
        self.assertEqual(engine.evaluate([line(rate="0.01", asked="0.499")], engine.Policy()).certified, 0)

    def test_nothing_accepted_means_nothing_due(self):
        rows = [replace(to_line(row), accepted=D(0)) for row in oracle.fixture(2)]
        result = engine.evaluate(rows, GOLDEN)
        self.assertEqual((result.certified, result.invoice, result.current), (0, 0, 0))

    def test_caps(self):
        result = engine.evaluate([line(rate="1000.00", asked="1000")], GOLDEN)
        self.assertEqual((result.recovery, result.retention), (D(90000), D(40000)))
        later = engine.evaluate([line(rate="1000.00", prior="900", asked="100")], GOLDEN)
        self.assertEqual((later.recovery, later.retention), (0, 0))

    def test_history_that_the_policy_cannot_reproduce(self):
        rows = [to_line(row) for row in oracle.fixture(2)]
        good = {"certified": D(300000), "recovery": D(60000), "retention": D(30000)}
        self.assertEqual(engine.evaluate(rows, GOLDEN, recorded=good).current, D(130000))
        for name in good:
            with self.assertRaises(engine.ValuationError) as caught:
                engine.evaluate(rows, GOLDEN, recorded={**good, name: good[name] + 1})
            self.assertEqual(caught.exception.code, "history_mismatch")

    def test_rejections(self):
        cases = {
            "no_lines": [], "duplicate_key": [line(), line()],
            "over_scope": [line(prior="900", asked="101")],
            "accepted_over_requested": [line(asked="1", accepted="2")],
            "fractional_item": [line(asked="0.5", indivisible=True)],
            "pending_valued": [line(asked="1", accepted="1", approved=False)],
            "empty_scope": [line(scope="0")],
        }
        for code, rows in cases.items():
            with self.subTest(code=code), self.assertRaises(engine.ValuationError) as caught:
                engine.evaluate(rows, GOLDEN)
            self.assertEqual(caught.exception.code, code)

    def test_strict_numbers(self):
        for bad in ("-1", "+1", "1e3", " 1", "1 ", "", ".", "1.", ".5", "NaN", "Infinity", "1,000",
                    "1.0001", "٣", None, True, float("nan"), float("inf"), -0.5, 0.0001, 10.0**12, b"1"):
            with self.subTest(bad=bad), self.assertRaises(engine.ValuationError):
                engine.to_decimal(bad, 3)
        self.assertEqual(engine.to_decimal(0.1, 3), D("0.100"))
        self.assertEqual(engine.to_decimal("250", 3), D(250))

    def test_policy_limits(self):
        for args in ((-1,), (10001,), (6000, D(1), 4001), (True,), (0, D(-1)), (0, D("NaN"))):
            with self.subTest(args=args), self.assertRaises(engine.ValuationError):
                engine.Policy(*args)


if __name__ == "__main__":
    unittest.main()
