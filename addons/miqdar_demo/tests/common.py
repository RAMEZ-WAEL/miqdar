from datetime import date

from odoo.tests.common import TransactionCase

from ..scenario import Contract, Site, install_arabic, main_site

SEPTEMBER = (date(2026, 9, 1), date(2026, 9, 30))
OCTOBER = (date(2026, 10, 1), date(2026, 10, 31))


class MiqdarCase(TransactionCase):
    """One synthetic company for each test class. Every contract is new."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        install_arabic(cls.env)
        cls.site = cls.make_site()

    @classmethod
    def make_site(cls) -> Site:
        return main_site(cls.env)

    def contract(self, label="case", **options):
        return Contract(self.site, label, f"Test contract {label}", **options)

    def assertMoney(self, actual, expected, message=None):
        self.assertAlmostEqual(actual, expected, 2, message)

    def assertAmounts(self, certificate, **expected):
        found = {name: round(certificate.sudo()[f"amount_{name}"], 2) for name in expected}
        self.assertEqual(found, {name: float(value) for name, value in expected.items()})
