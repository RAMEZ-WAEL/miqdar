"""M08: what each role can read and change, across companies and projects."""
from odoo.exceptions import AccessError
from odoo.tests import tagged

from ..scenario import Contract, second_site
from .common import MiqdarCase

MODELS = (
    "miqdar.contract", "miqdar.assignment", "miqdar.scope.line", "miqdar.variation", "miqdar.measurement",
    "miqdar.evidence", "miqdar.certificate", "miqdar.certificate.line", "miqdar.certificate.revision",
    "miqdar.event", "miqdar.boq.import", "miqdar.boq.import.row", "miqdar.billing.link",
    "miqdar.retention.release", "miqdar.opening.check", "miqdar.opening.check.row")


@tagged("post_install", "-at_install", "miqdar")
class Access(MiqdarCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.story = Contract(cls.site, "access", "Access")
        cls.story.first()
        cls.story.second()
        cls.other_site = second_site(cls.env)
        cls.other = Contract(cls.other_site, "riyadh", "Riyadh", timezone="Asia/Riyadh",
                             terms={"advance_amount": 0, "recovery_bp": 0})

    def test_every_model_has_a_company_restriction(self):
        for name in self.env.registry:
            if name.startswith("miqdar.") and "company_id" in self.env[name]._fields:
                rules = self.env["ir.access"].search([("model_id.model", "=", name), ("group_id", "=", False)])
                self.assertTrue(any("company_ids" in (rule.domain or "") for rule in rules), name)

    def test_portal_and_ordinary_users_have_no_direct_access(self):
        for role in ("client", "stranger", "employee"):
            for name in MODELS:
                self.assertFalse(self.story.as_(role, self.env[name]).has_access("read"), (role, name))

    def test_manager_reads_and_cannot_change(self):
        for name in MODELS:
            model = self.story.as_("manager", self.env[name])
            self.assertTrue(model.has_access("read"), name)
            for operation in ("write", "create", "unlink"):
                self.assertFalse(model.has_access(operation), (name, operation))

    def test_companies_are_separate(self):
        self.assertEqual(self.other.contract.currency_id.name, "SAR")
        for name in MODELS:
            records = self.env[name].sudo().search([("company_id", "=", self.site.company.id)], limit=1)
            for role in ("manager", "controller", "accountant", "cost", "surveyor"):
                foreign = records.with_user(self.other_site.users[role]).with_context({})
                self.assertFalse(foreign.search([("id", "in", records.ids)]), (role, name))
                forged = foreign.with_context(allowed_company_ids=self.site.company.ids)
                with self.assertRaises(AccessError, msg=f"{role} chose a foreign company for {name}"):
                    forged.search([("id", "in", records.ids)])
                if records and role == "manager":
                    with self.assertRaises(AccessError):
                        foreign.read(["display_name"])

    def test_engineer_sees_assigned_contracts_only(self):
        hidden = Contract(self.site, "hidden", "Hidden")
        self.story.as_("controller", hidden.contract).engineer_ids = [(5,)]
        contracts = self.story.as_("engineer", self.env["miqdar.contract"]).search([])
        self.assertIn(self.story.contract.id, contracts.ids)
        self.assertNotIn(hidden.contract.id, contracts.ids)

    def test_private_methods_and_sudo_paths_check_the_real_user(self):
        certificate = self.story.certificate(2)
        for role in ("manager", "engineer", "accountant", "surveyor"):
            with self.assertRaises(AccessError):
                self.story.as_(role, certificate).action_certify(1)
        with self.assertRaises(AccessError):
            self.story.as_("employee", certificate).get_trace()

    def test_trace_links_only_what_the_user_may_open(self):
        trace = self.story.as_("engineer", self.story.certificate(2)).get_trace()
        self.assertNotIn("settlement", trace)
        opened = {
            role: [item["model"] for item in self.story.as_(role, self.story.certificate(2)).get_trace()["settlement"]["records"]]
            for role in ("manager", "accountant")}
        # The manager reads the open amounts, opening the invoice itself needs a right in accounting.
        self.assertEqual(opened["manager"], [])
        self.assertIn("account.move", opened["accountant"])

    def test_events_are_append_only(self):
        event = self.env["miqdar.event"].search([], limit=1)
        with self.assertRaises(Exception):
            event.sudo().justification = "changed"
        with self.assertRaises(Exception):
            event.sudo().unlink()
