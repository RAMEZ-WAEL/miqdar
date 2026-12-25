"""Parser for the bill of quantities template. It reports errors, it never writes."""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from decimal import Decimal
import io
import re

from .valuation import ValuationError, to_decimal

COLUMNS = ("key", "description", "description_ar", "unit", "quantity", "unit_price", "task")
KEY = re.compile(r"[A-Z][A-Z0-9_-]{0,31}")
MAX_BYTES = 512 * 1024
MAX_ROWS = 2000


@dataclass
class Row:
    number: int
    key: str = ""
    description: str = ""
    description_ar: str = ""
    unit: str = ""
    task: str = ""
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    errors: list = field(default_factory=list)


class TemplateError(ValueError):
    """The file as a whole cannot be read. ``code`` is stable."""

    def __init__(self, code, detail=""):
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


def parse(content, *, units, tasks, places=2):
    """Return the rows of a template.

    ``units`` maps a unit code to a boolean, true when the unit is indivisible.
    ``tasks`` is the set of task names the project offers, a row may leave it empty. Error entries are
    ``(code, detail)`` pairs so that the interface can translate them.
    """
    if len(content) > MAX_BYTES:
        raise TemplateError("too_big")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise TemplateError("not_utf8") from None
    if "\x00" in text:
        raise TemplateError("not_utf8")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        table = [record for record in reader if any(cell.strip() for cell in record)]
    except csv.Error as error:
        raise TemplateError("bad_csv", str(error)) from None
    if not table or tuple(cell.strip() for cell in table[0]) != COLUMNS:
        raise TemplateError("columns", ",".join(COLUMNS))
    if len(table) == 1:
        raise TemplateError("no_rows")
    if len(table) - 1 > MAX_ROWS:
        raise TemplateError("too_many_rows", str(MAX_ROWS))

    rows, first_seen = [], {}
    for number, record in enumerate(table[1:], start=2):
        row = Row(number)
        rows.append(row)
        if len(record) != len(COLUMNS):
            row.errors.append(("cell_count", str(len(record))))
            continue
        data = dict(zip(COLUMNS, (cell.strip() for cell in record)))
        row.key, row.unit, row.task = data["key"], data["unit"], data["task"]
        row.description, row.description_ar = data["description"], data["description_ar"]
        if not KEY.fullmatch(row.key):
            row.errors.append(("bad_key", row.key))
        elif row.key in first_seen:
            row.errors.append(("duplicate_key", str(first_seen[row.key])))
        else:
            first_seen[row.key] = number
        if not row.description:
            row.errors.append(("no_description", ""))
        if row.unit not in units:
            row.errors.append(("unknown_unit", row.unit))
        if row.task and row.task not in tasks:
            row.errors.append(("unknown_task", row.task))
        for name, digits in (("quantity", 3), ("unit_price", places)):
            try:
                amount = to_decimal(data[name], digits, what=name)
            except ValuationError as error:
                row.errors.append((f"{name}:{error.code}", data[name]))
                continue
            if not amount:
                row.errors.append((f"{name}:zero", data[name]))
            setattr(row, name, amount)
        if row.quantity is not None and units.get(row.unit) and row.quantity % 1:
            row.errors.append(("fractional_item", data["quantity"]))
    return rows
