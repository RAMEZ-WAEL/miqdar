"""M09 and part of M12: frozen documents and bounded queries."""
from datetime import date
import json

from odoo.tests import tagged

from .common import SEPTEMBER, MiqdarCase


@tagged("post_install", "-at_install", "miqdar")
class Documents(MiqdarCase):
    def test_reprint_returns_the_issued_bytes(self):
        story = self.contract()
        certificate = story.first().sudo()
        before = (certificate.issued_pdf_en.content, certificate.issued_pdf_ar.content)
        self.assertNotEqual(*before)
        story.scope("F01").name = "Renamed later"
        self.site.users["client"].name = "Renamed representative"
        story.approve(story.variation("V05", "Later", date(2026, 10, 1), [("V05", "Later", "each", 1, 10)]))
        certificate._issue_documents()
        self.env.invalidate_all()
        self.assertEqual((certificate.issued_pdf_en.content, certificate.issued_pdf_ar.content), before)

    def test_document_prints_the_snapshot(self):
        certificate = self.contract().first().sudo()
        amounts = json.loads(certificate.snapshot)["amounts"]
        self.assertEqual(amounts["certified"], "300000.00")
        html = self.env["ir.actions.report"]._render_qweb_html(
            "miqdar_core.report_certificate", certificate.ids)[0].decode()
        for name in ("requested", "certified", "recovery", "invoice", "retention", "current"):
            self.assertIn(certificate._document_amount(amounts[name]), html)
        self.assertNotIn("estimated", html)

    def test_latin_text_keeps_its_direction_in_the_arabic_document(self):
        """Regression: "Quantity Surveyor (demo)" was printed with its brackets turned around."""
        certificate = self.contract("direction").first().sudo()
        self.assertEqual(
            [certificate._document_dir(text) for text in ("Quantity Surveyor (demo)", "50 square metres", "تشطيب 50", "", None)],
            ["ltr", "ltr", "rtl", "ltr", "ltr"])
        html = self.env["ir.actions.report"].with_context(lang="ar_001")._render_qweb_html(
            "miqdar_core.report_certificate", certificate.ids)[0].decode()
        self.assertIn('<span dir="ltr">Quantity Surveyor (demo)</span>', html)
        self.assertIn('<span dir="rtl">تشطيب الأرضيات</span>', html)

    def test_the_trace_reads_correctly_in_arabic(self):
        """Regression: dates and formulas were turned around, and an internal code was shown."""
        story = self.contract("arabic")
        manager = story.as_("manager", story.first()).with_context(lang="ar_001")
        trace = manager.get_trace()
        steps = {step["code"]: step["lines"] for step in trace["steps"]}
        self.assertEqual(steps["recovery"][0]["key"], "")
        self.assertIn("\u2066", steps["recovery"][0]["formula"])
        self.assertFalse(steps["recovery"][0]["plain"])
        self.assertTrue(steps["certified"][0]["formula"].startswith("700 m2 × 200.00"))
        details = {row["code"]: row["detail"] for row in trace["settlement"]["rows"]}
        self.assertIn("\u20662027-09-30\u2069", details["retained"])
        self.assertEqual(details["current_received"], "")

    def test_a_site_without_arabic_can_issue(self):
        """Found on the first real installation: the Arabic label stopped the certification."""
        self.env["res.partner"].with_context(active_test=False).search([("lang", "=", "ar_001")]).lang = "en_US"
        self.env["res.lang"]._lang_get("ar_001").active = False
        certificate = self.contract("english").first().sudo()
        self.assertTrue(certificate.issued_pdf_en)
        self.assertFalse(certificate.issued_pdf_ar)
        name = json.loads(certificate.snapshot)["project"]
        self.assertEqual(name["ar"], name["en"])
        self.assertIn("-en.pdf", certificate.with_context(document_lang="ar").action_download()["url"])

    def test_pending_scope_is_not_expected_on_the_order(self):
        """Found by the first real seeding: a pending variation blocked the invoice of approved work."""
        story = self.contract("pending")
        story.variation("V06", "Not approved", date(2026, 9, 2), [("V06", "Not approved", "each", 1, 10)])
        story.contract.sudo()._check_order()
        self.assertAmounts(story.first().sudo(), certified=300000)

    def test_snapshot_has_no_internal_file(self):
        story = self.contract()
        story.on(SEPTEMBER[1])
        item = story.item("F01", "10", date(2026, 9, 20))
        item["evidence"][0].update(visibility="internal", name="secret-cost.png")
        story.measure(item)
        certificate = story.submit(*SEPTEMBER)
        story.decide(certificate)
        story.certify(certificate)
        self.assertNotIn("secret-cost", certificate.sudo().snapshot)

    def test_trace_queries_do_not_grow_with_lines(self):
        """Twelve measured lines may not cost much more than three."""
        def queries(label, count):
            header = "key,description,description_ar,unit,quantity,unit_price,task\n"
            rows = "".join(f"L{number:02d},Line {number},,m2,100,10.00,Level 1\n" for number in range(count))
            story = self.contract(label, terms={"advance_amount": 0, "recovery_bp": 0}, content=(header + rows).encode())
            story.on(SEPTEMBER[1])
            story.measure(*(story.item(f"L{number:02d}", "5", SEPTEMBER[1]) for number in range(count)))
            certificate = story.submit(*SEPTEMBER)
            manager = story.as_("manager", certificate)
            self.env.flush_all()
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            manager.get_trace()
            return self.env.cr.sql_log_count - before

        small, large = queries("small", 3), queries("large", 12)
        self.assertLessEqual(large - small, 15, f"{small} queries for 3 lines, {large} for 12")
