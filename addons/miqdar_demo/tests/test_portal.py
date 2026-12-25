"""M04 and M08 over HTTP: the named client, a stranger and the device API."""
from datetime import date, datetime, timedelta
import re

from odoo.tests import HttpCase, tagged

from ..scenario import Contract, install_arabic, main_site
from .common import SEPTEMBER

PASSWORD = "synthetic-Test-pass-1"


@tagged("post_install", "-at_install", "miqdar")
class Portal(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        install_arabic(cls.env)
        logins = ("client", "stranger", "engineer", "manager")
        cls.site = main_site(cls.env, {f"dubai.{role}": PASSWORD for role in logins})
        cls.story = Contract(cls.site, "portal", "Portal")
        cls.story.on(SEPTEMBER[1])
        cls.story.measure(cls.story.item("F01", "100", date(2026, 9, 20), covered="80"))
        cls.certificate = cls.story.submit(*SEPTEMBER)
        cls.url = f"/my/certificates/{cls.certificate.id}"

    def login(self, role):
        self.authenticate(f"dubai.{role}", PASSWORD)

    def page(self):
        response = self.url_open(self.url)
        self.assertEqual(response.status_code, 200)
        return response.text

    def form(self, html, **values):
        fields = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', html))
        line = self.certificate.sudo().line_ids.filtered(lambda item: item.key == "F01")
        return {**fields, "decision": "accepted", f"qty_{line.id}": "80", f"code_{line.id}": "evidence",
                f"reason_{line.id}": "20 m² not inspected", "note": "Please inspect", **values}

    def decide(self, data):
        return self.url_open(f"{self.url}/decide", data=data, allow_redirects=False)

    def test_the_client_sees_what_is_dated_too_early(self):
        story = Contract(self.site, "early", "Early work", terms={"advance_amount": 0, "recovery_bp": 0})
        variation = story.variation("V01", "Signs", date(2026, 9, 10), [("V01", "Signs", "each", 50, 1000)])
        story.on(SEPTEMBER[1])
        story.measure(story.item("V01", "2", date(2026, 9, 5)))
        story.approve(variation)
        story.measure(story.item("V01", "10", date(2026, 9, 12)))
        certificate = story.submit(*SEPTEMBER)
        self.login("client")
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", self.url_open(f"/my/certificates/{certificate.id}").text))
        self.assertIn("This variation counts from 2026-09-10. Part of the request is dated earlier and cannot be "
                      "accepted: 2 each", text)

    def test_accept_and_repeat(self):
        self.login("client")
        data = self.form(self.page())
        self.assertEqual([self.decide(data).status_code for _ in range(2)], [303, 303])
        self.env.invalidate_all()
        self.assertEqual(self.certificate.sudo().state, "accepted")
        self.assertEqual(self.certificate.sudo().amount_certified, 32000)

    def test_error_keeps_what_was_typed(self):
        self.login("client")
        data = self.form(self.page())
        data = {name: "" if name.startswith("code_") else value for name, value in data.items()}
        response = self.decide(data)
        self.assertEqual(response.status_code, 422)
        self.assertIn("Please inspect", response.text)
        self.assertEqual(self.certificate.sudo().state, "submitted")

    def test_stale_page(self):
        self.login("client")
        data = self.form(self.page())
        surveyor = self.story.as_("surveyor", self.certificate)
        surveyor.action_revise()
        surveyor.action_submit()
        response = self.decide(data)
        self.assertEqual(response.status_code, 409)
        self.assertIn("Please inspect", response.text)

    def test_missing_token_is_refused(self):
        self.login("client")
        data = self.form(self.page())
        data.pop("csrf_token")
        self.assertEqual(self.decide(data).status_code, 400)

    def test_stranger_and_revoked_client_get_404(self):
        evidence = self.certificate.sudo().line_ids.evidence_ids
        paths = (self.url, f"{self.url}/files/{evidence.id}", f"{self.url}/document/en")
        self.login("stranger")
        self.assertEqual({self.url_open(path).status_code for path in paths}, {404})
        self.login("client")
        self.assertEqual(self.url_open(paths[1]).status_code, 200)
        self.story.as_("controller", self.story.contract).assignment_ids.active = False
        self.assertEqual({self.url_open(path).status_code for path in paths}, {404})

    def test_internal_evidence_stays_internal(self):
        evidence = self.certificate.sudo().line_ids.evidence_ids
        self.env.cr.execute("UPDATE miqdar_evidence SET visibility = 'internal' WHERE id = %s", [evidence.id])
        self.env.invalidate_all()
        self.login("client")
        self.assertEqual(self.url_open(f"{self.url}/files/{evidence.id}").status_code, 404)
        self.assertEqual(self.url_open(f"/web/content/miqdar.evidence/{evidence.id}/content").status_code, 404)

    def test_client_cannot_open_the_internal_export(self):
        self.login("client")
        self.assertEqual(self.url_open(f"/miqdar/reconciliation/{self.story.contract.id}.csv").status_code, 404)
        self.login("manager")
        self.assertEqual(self.url_open(f"/miqdar/reconciliation/{self.story.contract.id}.csv").status_code, 200)

    def test_device_api_with_a_personal_key(self):
        engineer = self.site.users["engineer"]
        key = self.env["res.users.apikeys"].with_user(engineer)._generate(
            "rpc", "Test device", datetime.now() + timedelta(days=1))
        item = self.story.item("C02", "5", date(2026, 9, 21))

        def send(token):
            return self.url_open("/json/2/miqdar.measurement/intake_batch", json={"items": [item]},
                                 headers={"Authorization": f"bearer {token}"})

        self.assertEqual([send(key).json()[0]["status"] for _ in range(2)], ["created", "existing"])
        self.assertEqual(send("wrong").status_code, 401)
