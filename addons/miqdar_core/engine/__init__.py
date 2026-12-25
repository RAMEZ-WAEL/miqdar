"""Pure calculation layer. No Odoo import is allowed in this package.

It is shared by previews, server validation, billing and reports, and can be
loaded by plain Python for the standard-library tests in ``tests/``.
"""
from . import boq_csv, canonical, valuation
