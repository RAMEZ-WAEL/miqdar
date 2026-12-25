"""BOQ template parsing and canonical digests."""
from decimal import Decimal as D
import unittest

from tests.support import load_engine

package = load_engine()
HEAD = "key,description,description_ar,unit,quantity,unit_price,task\n"
UNITS = {"m2": False, "each": True}


def parse(body, head=HEAD):
    return package.boq_csv.parse((head + body).encode(), units=UNITS, tasks={"Level 1"})


class BoqTemplate(unittest.TestCase):
    def codes(self, body):
        return [code for row in parse(body) for code, _ in row.errors]

    def test_valid(self):
        row, = parse("F01,Floor,أرضيات,m2,1000.5,400.00,Level 1\n")
        self.assertEqual((row.key, row.quantity, row.unit_price, row.errors),
                         ("F01", D("1000.5"), D(400), []))

    def test_errors_are_per_row(self):
        rows = parse("F01,Floor,,m2,10,4,Level 1\nF01,Floor,,m2,10,4,Level 1\nX1,Y,,box,1,1,Attic\n")
        self.assertEqual(rows[0].errors, [])
        self.assertEqual(rows[1].errors, [("duplicate_key", "2")])
        self.assertEqual([code for code, _ in rows[2].errors], ["unknown_unit", "unknown_task"])

    def test_task_and_arabic_text_are_optional(self):
        row, = parse("F01,Floor,,m2,10,4,\n")
        self.assertEqual((row.task, row.errors), ("", []))

    def test_numbers(self):
        self.assertEqual(self.codes("A1,x,,m2,1.0001,4,Level 1\n"), ["quantity:precision"])
        self.assertEqual(self.codes("A1,x,,m2,-1,4,Level 1\n"), ["quantity:not_a_number"])
        self.assertEqual(self.codes("A1,x,,m2,1,0,Level 1\n"), ["unit_price:zero"])
        self.assertEqual(self.codes("A1,x,,each,1.5,4,Level 1\n"), ["fractional_item"])

    def test_formula_like_key_is_refused(self):
        self.assertEqual(self.codes("=1+1,x,,m2,1,4,Level 1\n"), ["bad_key"])

    def test_whole_file(self):
        for head, body, code in ((HEAD, "", "no_rows"), ("a,b\n", "1,2\n", "columns")):
            with self.assertRaises(package.boq_csv.TemplateError) as caught:
                parse(body, head)
            self.assertEqual(caught.exception.code, code)
        with self.assertRaises(package.boq_csv.TemplateError):
            package.boq_csv.parse(b"\xff\xfe", units=UNITS, tasks=set())


class Canonical(unittest.TestCase):
    def test_key_order_is_irrelevant(self):
        digest = package.canonical.digest
        self.assertEqual(digest({"a": "1", "b": [D("1.50")]}), digest({"b": [D("1.50")], "a": "1"}))
        self.assertNotEqual(digest({"a": "1"}), digest({"a": "1.0"}))

    def test_floats_are_refused(self):
        with self.assertRaises(TypeError):
            package.canonical.digest({"qty": [0.1]})
