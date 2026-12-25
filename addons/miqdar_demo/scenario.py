"""The fictional Creek House story, told through the same methods the interface uses.

Every step runs as the user who would do it, so a missing right breaks the seed.
Master data (company, chart of accounts, users) is created by the installer user.
No final amount appears here: figures come out of the workflow.
"""
from datetime import date
from pathlib import Path
import uuid

from odoo.fields import Command
from odoo.tools.binary import BinaryBytes

from .diagram import sketch

DATA = Path(__file__).parent / "data"
NAMESPACE = uuid.UUID("5a0d5c0e-7c1f-4d57-9d0b-2f6d1c3a9e10")
ROLES = {
    "engineer": ("Site Engineer (demo)", ["miqdar_core.group_engineer"]),
    "surveyor": ("Quantity Surveyor (demo)", ["miqdar_core.group_surveyor"]),
    "controller": ("Commercial Controller (demo)", ["miqdar_core.group_controller"]),
    "accountant": ("Accountant (demo)", ["miqdar_billing.group_accountant"]),
    "manager": ("Read-only Manager (demo)", ["miqdar_core.group_viewer"]),
    "cost": ("Cost Manager (demo)", ["miqdar_cost.group_cost", "purchase.group_purchase_user", "account.group_account_readonly"]),
    "employee": ("Ordinary Employee (demo)", ["base.group_user"]),
}


def stable_uuid(*parts):
    return str(uuid.uuid5(NAMESPACE, "/".join(map(str, parts))))


LABELS_AR = {
    "Creek House fit-out, completed example": "تجهيز مبنى كريك هاوس، مثال مكتمل",
    "Creek House fit-out, ready to review": "تجهيز مبنى كريك هاوس، جاهز للمراجعة",
    "Palm House fit-out": "تجهيز مبنى بالم هاوس",
    "Directional signs": "لوحات إرشادية",
    "Privacy screens": "حواجز خصوصية",
}


class Site:
    """One company with its people, units and customer."""

    def __init__(self, env, prefix, name, country, currency, customer, passwords=None):
        self.env, self.prefix = env, prefix
        self.passwords = passwords or {}
        money = env.ref(f"base.{currency}")
        money.active = True
        # The context stops Odoo from installing a country localization in the middle of the story.
        self.company = env["res.company"].with_context(chart_template_load=True).create({
            "name": name, "country_id": env.ref(f"base.{country}").id, "currency_id": money.id}).with_env(env)
        env.user.company_ids |= self.company
        self.env = env(context={**env.context, "allowed_company_ids": [self.company.id], "tracking_disable": True})
        self.env["account.chart.template"].try_loading("generic_coa", company=self.company, install_demo=False)
        self.company.currency_id = money
        self.company.logo = BinaryBytes((DATA / "logo.svg").read_bytes())
        # An advance is owed to the customer until certified work recovers it, so it is not revenue yet.
        self.company.downpayment_account_id = self.env["account.account"].create({
            "name": "Customer advances", "code": "211900", "account_type": "liability_current"})
        self.customer = self.env["res.partner"].create({
            "name": customer, "is_company": True, "company_id": self.company.id, "country_id": self.company.country_id.id})
        self.users = {role: self._user(role, label, groups) for role, (label, groups) in ROLES.items()}
        self.users["client"] = self._client("client", "Client Representative (demo)", self.customer)
        stranger = self.env["res.partner"].create({"name": f"Unrelated Customer {prefix}", "is_company": True})
        self.users["stranger"] = self._client("stranger", "Unrelated Client (demo)", stranger)
        self.units = {
            "m2": self._unit("m2", "uom.product_uom_square_meter", False),
            "each": self._unit("each", "uom.product_uom_unit", True)}

    def _login(self, role):
        return f"{self.prefix}.{role}"

    def _user(self, role, label, groups):
        return self.env["res.users"].with_context(no_reset_password=True).create({
            "name": label, "login": self._login(role), "password": self.passwords.get(self._login(role)) or uuid.uuid4().hex,
            "company_id": self.company.id, "company_ids": [Command.set(self.company.ids)],
            # The onboarding chat would cover the screens of the demonstration.
            **({"odoobot_state": "disabled"} if "odoobot_state" in self.env["res.users"]._fields else {}),
            "group_ids": [Command.set([self.env.ref(group).id for group in groups])]})

    def _client(self, role, label, parent):
        partner = self.env["res.partner"].create({"name": label, "parent_id": parent.id})
        return self.env["res.users"].with_context(no_reset_password=True).create({
            "name": label, "login": self._login(role), "password": self.passwords.get(self._login(role)) or uuid.uuid4().hex,
            "partner_id": partner.id, "company_id": self.company.id, "company_ids": [Command.set(self.company.ids)],
            "group_ids": [Command.set([self.env.ref("base.group_portal").id])]})

    def _unit(self, code, uom, indivisible):
        product = self.env["product.product"].create({
            "name": f"Measured work, {code}", "type": "service", "invoice_policy": "delivery",
            "service_type": "manual", "service_tracking": "no", "company_id": self.company.id,
            "uom_id": self.env.ref(uom).id, "list_price": 0.0, "taxes_id": [Command.clear()],
            "supplier_taxes_id": [Command.clear()]})
        return self.env["miqdar.unit"].create({
            "code": code, "company_id": self.company.id, "uom_id": self.env.ref(uom).id,
            "product_id": product.id, "indivisible": indivisible})

    def as_(self, role, record):
        return record.with_user(self.users[role]).with_context(allowed_company_ids=[self.company.id])


class Contract:
    """Drives one contract from quotation to settlement."""

    def __init__(self, site, label, name, *, boq="boq_creek_house.csv", terms=None, start=date(2026, 9, 1),
                 timezone="Asia/Dubai", content=None):
        self.site, self.label = site, label
        self.env = site.env
        self.project = self.env["project.project"].create({
            "name": name, "partner_id": site.customer.id, "company_id": site.company.id, "allow_billable": True})
        self.project._create_analytic_account()
        self.translate({self.project: LABELS_AR.get(name)})
        self.env["project.task"].create([
            {"name": task, "project_id": self.project.id} for task in ("Level 1", "Level 2")])
        order = self.as_("controller", self.env["sale.order"]).create({
            "partner_id": site.customer.id, "company_id": site.company.id, "project_id": self.project.id,
            "user_id": site.users["controller"].id})
        self.contract = self.as_("controller", self.env["miqdar.contract"]).create({
            "name": name, "sale_order_id": order.id, "project_id": self.project.id, "timezone": timezone,
            "recovery_bp": 2000, "advance_amount": 90000, "retention_bp": 1000, "retention_cap": 40000,
            "payment_days": 30, "retention_days": 365, "demo_date": start,
            "engineer_ids": [Command.set(site.users["engineer"].ids)], "surveyor_id": site.users["surveyor"].id,
            "controller_id": site.users["controller"].id, "accountant_id": site.users["accountant"].id,
            "assignment_ids": [Command.create({"user_id": site.users["client"].id})], **(terms or {})})
        self.import_boq(content or (DATA / boq).read_bytes(), boq)
        order.action_confirm()
        self.contract.action_activate()

    def as_(self, role, record):
        return self.site.as_(role, record)

    def on(self, day):
        self.as_("controller", self.contract).demo_date = day

    def import_boq(self, content, filename="boq.csv"):
        batch = self.as_("controller", self.env["miqdar.boq.import"])._from_bytes(self.contract, content, filename)
        batch.action_preview()
        batch.action_apply()
        return batch

    def scope(self, key):
        return self.contract.sudo().scope_line_ids.filtered(lambda line: line.key == key)

    def certificate(self, number):
        return self.contract.sudo().certificate_ids.filtered(lambda cert: cert.name == f"C-{number:03d}")

    # ---- advance ----

    def advance(self, day):
        contract = self.as_("accountant", self.contract)
        contract.action_create_advance_invoice()
        move = contract.advance_move_id
        move.invoice_date = day
        move.action_post()
        self.receive(move._miqdar_maturities(), self.contract.advance_amount, day)
        return move

    def receive(self, line, amount, day):
        """Register a receipt with Odoo's own wizard, on exactly one installment."""
        wizard = self.as_("accountant", self.env["account.payment.register"]).with_context(
            active_model="account.move.line", active_ids=line.ids).create({"payment_date": day, "amount": amount})
        wizard.action_create_payments()

    # ---- scope changes ----

    def variation(self, name, reason, effective, lines):
        record = self.as_("surveyor", self.env["miqdar.variation"]).create({
            "contract_id": self.contract.id, "name": name, "reason": reason, "effective_from": effective,
            "line_ids": [Command.create({
                "contract_id": self.contract.id, "key": key, "name": text, "unit_id": self.site.units[unit].id,
                "quantity": quantity, "price_unit": price}) for key, text, unit, quantity, price in lines]})
        self.as_("surveyor", self.env["miqdar.evidence"])._from_bytes(
            sketch(name, 0.5), name=f"{name} instruction sketch.png", variation_id=record.id, visibility="client")
        self.translate({line: LABELS_AR.get(line.name) for line in record.line_ids})
        record.action_submit()
        return record

    def translate(self, labels):
        if self.env["res.lang"]._get_code("ar_001"):
            for record, label in labels.items():
                if label:
                    record.with_context(lang="ar_001").name = label

    def approve(self, variation):
        self.as_("controller", variation).action_approve(variation.revision, "Priced and agreed")

    # ---- measurements and certificates ----

    def item(self, key, quantity, day, *, covered=None, origin=None, note="", revision=1, location="Level 1", tag=""):
        """A measurement in the format of the documented device intake."""
        import base64
        covered = quantity if covered is None else covered
        evidence = [] if not float(covered) else [{
            "name": f"{key} inspection {day}.png", "covered_qty": covered, "visibility": "client",
            "content": base64.b64encode(sketch(f"{self.label}{key}{day}", float(covered) / float(quantity))).decode()}]
        return {
            "source_uuid": stable_uuid(self.label, key, day, tag), "revision": revision, "contract_id": self.contract.id,
            "scope_key": key, "work_date": day.isoformat(), "quantity": quantity, "location": location, "note": note,
            "origin_line_id": origin.id if origin else False, "evidence": evidence}

    def measure(self, *items, validate=True):
        results = self.as_("engineer", self.env["miqdar.measurement"]).intake_batch(list(items))
        records = self.env["miqdar.measurement"].browse([row["id"] for row in results if "id" in row])
        if validate:
            self.as_("surveyor", records.evidence_ids.filtered(lambda file: file.state == "new")).action_validate()
        return results

    def submit(self, start, end):
        certificate = self.as_("surveyor", self.env["miqdar.certificate"])._prepare_next(
            self.as_("surveyor", self.contract), start, end)
        certificate.action_submit()
        return certificate

    def decide(self, certificate, decision="accepted", note="", accepted=None, reasons=None):
        """Act as the named client. The portal controller calls the same method."""
        accepted, reasons = accepted or {}, reasons or {}
        reviewed = self.as_("client", certificate).sudo()
        lines = {line.id: (accepted.get(line.key, f"{line._proposed():f}"), *reasons.get(line.key, ("", "")))
                 for line in reviewed.line_ids}
        return reviewed._record_decision(
            reviewed.revision, reviewed._current_revision().digest, decision, lines, note)

    def certify(self, certificate):
        self.as_("controller", certificate).action_certify(certificate.revision)

    def invoice(self, certificate, post=True):
        accounting = self.as_("accountant", certificate)
        accounting.action_create_invoice()
        move = accounting.invoice_id
        if post:
            move.action_post()
        return move

    # ---- the story ----

    def first(self):
        self.advance(date(2026, 9, 1))
        day = date(2026, 9, 28)
        self.on(date(2026, 9, 30))
        self.measure(self.item("F01", "400", day), self.item("C02", "700", day))
        certificate = self.submit(date(2026, 9, 1), date(2026, 9, 30))
        self.decide(certificate)
        self.certify(certificate)
        move = self.invoice(certificate)
        self.on(date(2026, 10, 1))
        self.receive(certificate.sudo()._current_maturity(), certificate.sudo().amount_current, date(2026, 10, 1))
        self.env["ir.model.data"].create({
            "module": "__import__", "name": f"miqdar_{self.label}_c001_invoice", "model": "account.move",
            "res_id": move.id, "noupdate": True})
        return certificate

    def second(self, finish=True):
        self.approve(self.variation("V01", "Client asked for directional signs", date(2026, 10, 1), [
            ("V01", "Directional signs", "each", 50, 1000)]))
        self.pending = self.variation("V02", "Privacy screens, price under discussion", date(2026, 11, 1), [
            ("V02", "Privacy screens", "each", 30, 1000)])
        day = date(2026, 10, 27)
        self.on(date(2026, 10, 31))
        self.measure(
            self.item("F01", "250", day, covered="200"), self.item("C02", "400", day),
            self.item("V01", "10", day, location="Lobby"), self.item("V02", "30", day, location="Level 2"))
        certificate = self.submit(date(2026, 10, 1), date(2026, 10, 31))
        if not finish:
            return certificate
        self.decide(certificate, reasons={"F01": ("evidence", "50 square metres await inspection")},
                    note="Accepted except the area without an inspection record.")
        self.certify(certificate)
        self.invoice(certificate)
        self.on(date(2026, 11, 5))
        self.receive(certificate.sudo()._current_maturity(), 80000, date(2026, 11, 5))
        return certificate

    def third(self):
        self.approve(self.pending)
        previous = {line.key: line for line in self.certificate(2).line_ids}
        day = date(2026, 11, 24)
        self.on(date(2026, 11, 30))
        self.measure(
            self.item("F01", "50", day, origin=previous["F01"], note="Reinspected area"),
            self.item("V02", "30", day, origin=previous["V02"], location="Level 2", note="Inspected after approval"))
        certificate = self.submit(date(2026, 11, 1), date(2026, 11, 30))
        self.decide(certificate)
        self.certify(certificate)
        self.invoice(certificate)
        return certificate

    def purchase(self, ordered=20, billed=8, price=1000, share=100):
        """A subcontract order on the project, partly billed."""
        supplier = self.env["res.partner"].create({"name": "Synthetic Supplier", "is_company": True})
        product = self.env["product.product"].create({
            "name": "Ceiling subcontract", "type": "service", "purchase_method": "purchase",
            "taxes_id": [Command.clear()], "supplier_taxes_id": [Command.clear()]})
        order = self.env["purchase.order"].create({
            "partner_id": supplier.id, "company_id": self.site.company.id, "order_line": [Command.create({
                "product_id": product.id, "product_qty": ordered, "price_unit": price, "tax_ids": [Command.clear()],
                "analytic_distribution": {str(self.project.account_id.id): share}})]})
        order.button_confirm()
        if billed:
            order.action_create_invoice()
            bill = order.invoice_ids
            bill.invoice_date = date(2026, 11, 10)
            bill.invoice_line_ids.filtered(lambda line: line.display_type == "product").quantity = billed
            bill.action_post()
        return order


def main_site(env, passwords=None):
    return Site(env, "dubai", "Miqdar Demo Contracting LLC", "ae", "AED", "Crescent Workspace", passwords)


def second_site(env, passwords=None):
    return Site(env, "riyadh", "Miqdar Demo Contracting KSA", "sa", "SAR", "Palm Workspace", passwords)


def install_arabic(env):
    if not env["res.lang"]._get_code("ar_001"):
        env["res.lang"]._activate_and_install_lang("ar_001")


def seed(env, passwords):
    """Build the demonstration once. A second call finds the marker and stops."""
    parameters = env["ir.config_parameter"].sudo()
    if env["miqdar.contract"].search_count([], limit=1):
        return False
    install_arabic(env)
    dubai = main_site(env, passwords)
    complete = Contract(dubai, "complete", "Creek House fit-out, completed example")
    complete.first()
    complete.second()
    complete.third()
    complete.purchase()
    review = Contract(dubai, "review", "Creek House fit-out, ready to review")
    review.first()
    review.second(finish=False)
    riyadh = second_site(env, passwords)
    Contract(riyadh, "riyadh", "Palm House fit-out", timezone="Asia/Riyadh",
             terms={"advance_amount": 0, "recovery_bp": 0})
    parameters.set_str("miqdar_demo.seeded", "1")
    return True
