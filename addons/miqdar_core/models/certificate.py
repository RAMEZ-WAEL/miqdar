from datetime import timedelta
from decimal import Decimal
import json

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools.binary import BinaryBytes

from ..engine import canonical, valuation
from .certificate_line import REASONS
from .tools import StaleRevisionError, checked, compact, money, quantity, text

AMOUNTS = {
    "amount_requested": "requested", "amount_pending": "pending", "amount_eligible": "eligible",
    "amount_deferred": "deferred", "amount_certified": "certified", "amount_prior": "prior",
    "amount_cumulative": "cumulative", "amount_scope": "scope", "amount_recovery": "recovery",
    "amount_retention": "retention", "amount_invoice": "invoice", "amount_current": "current",
}
DOCUMENTS = {"en": ("issued_pdf_en", "en_US"), "ar": ("issued_pdf_ar", "ar_001")}


class MiqdarCertificate(models.Model):
    _name = "miqdar.certificate"
    _description = "Progress certificate"
    _inherit = ["mail.thread", "mail.activity.mixin", "miqdar.guarded.mixin"]
    _order = "contract_id, sequence desc"
    _mail_post_access = "read"

    contract_id = fields.Many2one("miqdar.contract", required=True, index=True, readonly=True, ondelete="restrict")
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="contract_id.currency_id")
    partner_id = fields.Many2one(string="Customer", related="contract_id.partner_id")
    sequence = fields.Integer(required=True, readonly=True)
    name = fields.Char(required=True, readonly=True)
    period_start = fields.Date(required=True, readonly=True)
    period_end = fields.Date(required=True, readonly=True)
    revision = fields.Integer(default=0, readonly=True)
    state = fields.Selection([
        ("draft", "Being prepared"), ("submitted", "With the client"), ("accepted", "Reviewed, to certify"),
        ("referred", "Changes requested"), ("declined", "Declined"), ("certified", "Certified"),
        ("withdrawn", "Withdrawn"),
    ], default="draft", required=True, readonly=True, tracking=True, index=True)
    line_ids = fields.One2many("miqdar.certificate.line", "certificate_id", readonly=True)
    revision_ids = fields.One2many(
        "miqdar.certificate.revision", "certificate_id", "Submitted revisions", readonly=True)

    amount_scope = fields.Monetary("Approved scope", readonly=True)
    amount_prior = fields.Monetary("Certified before", readonly=True)
    amount_requested = fields.Monetary("Site request", readonly=True)
    amount_pending = fields.Monetary("Pending variation", readonly=True)
    amount_eligible = fields.Monetary("Eligible for review", readonly=True)
    amount_deferred = fields.Monetary("Deferred", readonly=True)
    amount_certified = fields.Monetary("Certified this period", readonly=True)
    amount_cumulative = fields.Monetary("Certified to date", readonly=True)
    amount_recovery = fields.Monetary("Advance recovered", readonly=True)
    amount_retention = fields.Monetary("Retained, due later", readonly=True)
    amount_invoice = fields.Monetary("Invoice total", readonly=True)
    amount_current = fields.Monetary("Current installment", readonly=True)

    submitted_by_id = fields.Many2one("res.users", "Submitted by", readonly=True, ondelete="restrict")
    submitted_at = fields.Datetime(readonly=True)
    reviewed_by_id = fields.Many2one("res.users", "Reviewed by", readonly=True, ondelete="restrict")
    reviewed_at = fields.Datetime(readonly=True)
    review_note = fields.Text(readonly=True)
    certified_by_id = fields.Many2one("res.users", "Certified by", readonly=True, ondelete="restrict")
    certified_at = fields.Datetime(readonly=True)
    issue_date = fields.Date(readonly=True)
    current_due_date = fields.Date(readonly=True)
    retention_due_date = fields.Date(readonly=True)
    snapshot = fields.Text(readonly=True)
    snapshot_sha256 = fields.Char("Snapshot digest", readonly=True)
    issued_pdf_en = fields.Binary("Issued document, English", attachment=True, readonly=True)
    issued_pdf_ar = fields.Binary("Issued document, Arabic", attachment=True, readonly=True)
    issued_pdf_en_sha256 = fields.Char(readonly=True)
    issued_pdf_ar_sha256 = fields.Char(readonly=True)

    _guarded_fields = frozenset({
        "contract_id", "sequence", "name", "period_start", "period_end", "revision", "state", "line_ids",
        "revision_ids", "submitted_by_id", "submitted_at", "reviewed_by_id", "reviewed_at", "review_note",
        "certified_by_id", "certified_at", "issue_date", "current_due_date", "retention_due_date",
        "snapshot", "snapshot_sha256", "issued_pdf_en", "issued_pdf_ar", "issued_pdf_en_sha256",
        "issued_pdf_ar_sha256", *AMOUNTS})
    _written_once = frozenset({"issued_pdf_en", "issued_pdf_ar", "issued_pdf_en_sha256", "issued_pdf_ar_sha256"})

    _sequence_unique = models.UniqueIndex(
        "(contract_id, sequence) WHERE state <> 'withdrawn'", "This certificate number already exists.")
    _one_open = models.UniqueIndex(
        "(contract_id) WHERE state NOT IN ('certified', 'withdrawn')",
        "Finish the open certificate of this contract first.")
    _period = models.Constraint("CHECK (period_end >= period_start)", "The period ends before it starts.")

    def copy(self, default=None):
        raise UserError(self.env._("A certificate cannot be duplicated."))

    def write(self, vals):
        """An issued certificate is final for everyone, including privileged code."""
        frozen = self._guarded_fields & set(vals)
        for certificate in self.filtered(lambda cert: cert.state == "certified"):
            if frozen - self._written_once or any(certificate[name] for name in frozen):
                raise UserError(self.env._("An issued certificate never changes."))
        return super().write(vals)

    def unlink(self):
        if any(cert.revision for cert in self):
            raise UserError(self.env._("A certificate that was submitted stays on record."))
        return super().unlink()

    # ---- preparation ----

    @api.model
    def _prepare_next(self, contract, period_start, period_end):
        """Open the next certificate of a contract for the quantity surveyor."""
        contract._require_role("miqdar_core.group_surveyor")
        contract.sudo()._lock_aggregate()
        if contract.state != "active":
            raise UserError(self.env._("The contract is not active."))
        previous = contract.sudo().certificate_ids.filtered(lambda cert: cert.state != "withdrawn")
        if any(cert.state != "certified" for cert in previous):
            raise UserError(self.env._("Finish the open certificate of this contract first."))
        last = previous.sorted("sequence")[-1:]
        if last and period_start <= last.period_end:
            raise UserError(self.env._("The period must start after %s.", last.period_end))
        sequence = last.sequence + 1
        certificate = self.sudo().create({
            "contract_id": contract.id, "sequence": sequence, "name": f"C-{sequence:03d}",
            "period_start": period_start, "period_end": period_end})
        certificate._rebuild_lines()
        self.env["miqdar.event"]._log(certificate, "prepare")
        return certificate.sudo(False)

    def _rebuild_lines(self):
        """Read the locked history again and collect the submitted measurements."""
        self.ensure_one()
        contract = self.contract_id
        measurements = self.env["miqdar.measurement"].search([
            ("contract_id", "=", contract.id), ("state", "=", "submitted"), ("work_date", "<=", self.period_end)])
        by_scope = measurements.grouped("scope_line_id")
        self.line_ids.unlink()
        values = []
        for scope in contract.scope_line_ids.sorted("key"):
            found = by_scope.get(scope, self.env["miqdar.measurement"])
            if scope.status == "rejected" or (scope.status == "pending" and not found):
                continue
            # Work dated before the effective date is never payable. Alone it leaves the scope excluded. Next to
            # payable work, or after an earlier certificate, only that part stays open.
            payable = found.filtered(lambda item: scope._is_effective(item.work_date))
            effective = scope.status == "approved" and bool(payable or not found or scope.certified_qty)
            requested = round(sum(found.mapped("quantity")), 3)
            covered = round(sum(
                min(item.quantity, sum(item.evidence_ids.filtered(
                    lambda file: file.state == "valid").mapped("covered_qty")))
                for item in (payable if effective else found)), 3)
            values.append({
                "certificate_id": self.id, "scope_line_id": scope.id,
                "status": "approved" if effective else "pending", "price_unit": scope.price_unit,
                "scope_qty": scope.quantity, "qty_prior": scope.certified_qty, "qty_requested": requested,
                "qty_evidenced": covered, "measurement_ids": [fields.Command.set(found.ids)]})
        self.env["miqdar.certificate.line"].create(values)
        self._refresh_amounts()

    def _evaluate(self, accepted=None, approve=()):
        """Value the lines. ``accepted`` and ``approve`` describe a what-if and write nothing."""
        self.ensure_one()
        accepted = accepted or {}
        lines = [line._engine_line(accepted.get(line.id), True if line.id in approve else None)
                 for line in self.line_ids]
        return checked(self.env, valuation.evaluate, lines, self._policy_used(),
                       recorded=self._recorded_before(), places=self.currency_id.decimal_places)

    def _policy_used(self):
        """An issued certificate is always explained with the terms it was issued under."""
        terms = self._snapshot_data().get("terms") if self.state == "certified" else None
        if not terms:
            return self.contract_id._policy()
        return valuation.Policy(
            recovery_bp=terms["recovery_bp"], funded_advance=Decimal(terms["funded_advance"]),
            retention_bp=terms["retention_bp"], retention_cap=Decimal(terms["retention_cap"]))

    def _recorded_before(self):
        """Issued totals that precede this certificate."""
        earlier = self.contract_id._issued().filtered(lambda cert: cert.sequence < self.sequence)

        def total(name):
            return money(self.env, self.currency_id.round(sum(earlier.mapped(name))), self.currency_id)

        return {"certified": total("amount_certified"), "recovery": total("amount_recovery"),
                "retention": total("amount_retention")}

    def _refresh_amounts(self):
        result = self._evaluate()
        by_key = {row.key: row for row in result.lines}
        for line in self.line_ids:
            row = by_key[line.key]
            line.write({
                "amount_requested": float(row.requested), "amount_pending": float(row.pending),
                "amount_deferred": float(row.deferred), "amount_certified": float(row.certified)})
        self.write({field: float(getattr(result, name)) for field, name in AMOUNTS.items()})
        return result

    def action_refresh(self):
        self.ensure_one()
        self._require_role("miqdar_core.group_surveyor")
        self.sudo().contract_id._lock_aggregate()
        if self.state != "draft":
            raise UserError(self.env._("Start a new revision to collect measurements again."))
        self.sudo()._rebuild_lines()

    def _review_payload(self):
        """Everything the reviewer relies on. Its digest is what the decision refers to."""
        contract = self.contract_id
        return {
            "certificate": self.name, "contract": contract.id, "revision": self.revision,
            "period": [self.period_start, self.period_end], "boq_version": contract.boq_version,
            "currency": self.currency_id.name,
            "lines": [{
                "id": line.id, "key": line.key, "status": line.status, "unit": line.unit_code,
                "rate": text(money(self.env, line.price_unit, self.currency_id)),
                "scope": text(quantity(self.env, line.scope_qty)),
                "prior": text(quantity(self.env, line.qty_prior)),
                "requested": text(quantity(self.env, line.qty_requested)),
                "evidenced": text(quantity(self.env, line.qty_evidenced)),
                "measurements": sorted(f"{item.source_uuid} r{item.revision}" for item in line.measurement_ids),
                "evidence": sorted(line.evidence_ids.filtered(
                    lambda file: file.visibility == "client" and file.state == "valid").mapped("sha256")),
            } for line in self.line_ids.sorted("key")],
        }

    def action_submit(self):
        """Freeze a revision and hand it to the client representatives."""
        self.ensure_one()
        self._require_role("miqdar_core.group_surveyor")
        this = self.sudo()
        this.contract_id._lock_aggregate()
        if this.state != "draft":
            raise UserError(self.env._("This certificate was already submitted."))
        this._rebuild_lines()
        if not any(this.line_ids.mapped("qty_requested")):
            raise UserError(self.env._("There is no submitted measurement in this period."))
        if self.env.user in this.line_ids.measurement_ids.engineer_id:
            raise AccessError(self.env._("You measured this work, so another person must submit the certificate."))
        if not this.contract_id.assignment_ids:
            raise UserError(self.env._("Assign a client representative first."))
        now = fields.Datetime.now()
        this.write({
            "state": "submitted", "revision": this.revision + 1, "submitted_by_id": self.env.uid,
            "submitted_at": now, "reviewed_by_id": False, "reviewed_at": False, "review_note": False})
        payload = this._review_payload()
        self.env["miqdar.certificate.revision"].sudo().create({
            "certificate_id": this.id, "number": this.revision, "payload": canonical.dumps(payload),
            "digest": canonical.digest(payload), "submitted_by_id": self.env.uid, "submitted_at": now})
        self.env["miqdar.event"]._log(this, "submit", version=this.revision)

    def action_revise(self):
        """Reopen after a referral. The earlier revision and decision stay on record."""
        self.ensure_one()
        self._require_role("miqdar_core.group_surveyor")
        this = self.sudo()
        this.contract_id._lock_aggregate()
        if this.state not in ("submitted", "accepted", "referred", "declined"):
            raise UserError(self.env._("This certificate cannot be revised."))
        this.write({"state": "draft"})
        this._rebuild_lines()
        this.activity_unlink(["mail.mail_activity_data_todo"])
        self.env["miqdar.event"]._log(this, "revise", version=this.revision)

    def action_withdraw(self):
        self.ensure_one()
        self._require_role("miqdar_core.group_surveyor")
        this = self.sudo()
        this.contract_id._lock_aggregate()
        if this.state not in ("draft", "referred", "declined"):
            raise UserError(self.env._("Only a certificate that is not with the client can be withdrawn."))
        this.write({"state": "withdrawn"})
        self.env["miqdar.event"]._log(this, "withdraw", version=this.revision)

    # ---- client decision ----

    def _current_revision(self):
        return self.revision_ids.filtered(lambda item: item.number == self.revision)

    def _record_decision(self, revision_number, digest, decision, lines, note):
        """Record the decision of the current user, a named client representative.

        ``lines`` maps a certificate line id to ``(quantity text, reason code, reason)``.
        The portal calls this on a sudo recordset, so the assignment is checked here.
        """
        self.ensure_one()
        user, env = self.env.user, self.env
        self.contract_id._lock_aggregate()
        if user not in self.contract_id.assignment_ids.user_id:
            raise AccessError(env._("You are not assigned to this contract."))
        revision = self._current_revision()
        payload = {"revision": revision_number, "decision": decision, "note": note.strip(), "lines": [
            [line_id, *lines[line_id]] for line_id in sorted(lines)]}
        decision_digest = canonical.digest(payload)
        if revision.number != revision_number or revision.digest != digest:
            raise StaleRevisionError(env._("A newer revision replaced the one you opened. Review the new figures."))
        if revision.decision:
            if revision.decision_by_id == user and revision.decision_digest == decision_digest:
                return False  # the same click arrived twice
            raise StaleRevisionError(env._("A decision on this revision is already recorded."))
        if self.state != "submitted":
            raise StaleRevisionError(env._("This certificate is no longer waiting for your review."))
        if user in self.submitted_by_id | self.line_ids.measurement_ids.engineer_id:
            raise AccessError(env._("You took part in this request, so another person must review it."))
        if decision not in ("accepted", "referred", "declined"):
            raise UserError(env._("Choose a decision."))
        if decision != "accepted":
            if not payload["note"]:
                raise UserError(env._("Explain what must change."))
        else:
            self._apply_quantities(lines)
        now = fields.Datetime.now()
        revision.write({
            "decision": decision, "decision_by_id": user.id, "decision_at": now, "decision_note": payload["note"],
            "decision_payload": canonical.dumps(payload), "decision_digest": decision_digest})
        self.write({"state": decision, "reviewed_by_id": user.id, "reviewed_at": now, "review_note": payload["note"]})
        self._refresh_amounts()
        env["miqdar.event"]._log(self, f"client_{decision}", version=revision_number, justification=payload["note"])
        owner = self.contract_id.controller_id if decision == "accepted" else self.contract_id.surveyor_id
        if owner:
            self.with_context(mail_activity_quick_update=True).activity_schedule(
                "mail.mail_activity_data_todo", user_id=owner.id,
                summary=env._("Certify %s", self.name) if decision == "accepted"
                else env._("Answer the client on %s", self.name))
        return True

    def _apply_quantities(self, lines):
        env = self.env
        if set(lines) != set(self.line_ids.ids):
            raise UserError(env._("Decide on every line of the certificate."))
        codes = {code for code, _label in REASONS}
        for line in self.line_ids:
            raw, code, reason = lines[line.id]
            accepted, asked = quantity(env, raw), quantity(env, line.qty_requested)
            if line.status == "pending" and accepted:
                raise UserError(env._("%s is a pending variation and cannot be valued.", line.key))
            if accepted > asked:
                raise UserError(env._("%s: the accepted quantity exceeds the request.", line.key))
            if line.status == "approved" and accepted > asked - line._too_early():
                raise UserError(env._(
                    "%(key)s counts from %(date)s. %(quantity)s of the request is dated earlier and cannot be accepted.",
                    key=line.key, date=line.scope_line_id.effective_from, quantity=compact(line._too_early())))
            if self.contract_id.require_evidence and accepted > quantity(env, line.qty_evidenced):
                raise UserError(env._("%(key)s: validated evidence covers %(covered)s only.", key=line.key,
                                      covered=compact(quantity(env, line.qty_evidenced))))
            if line.scope_line_id.unit_id.indivisible and accepted % 1:
                raise UserError(env._("%s is counted in whole items.", line.key))
            lower = accepted < asked and line.status == "approved"
            if lower and (code not in codes or not reason.strip()):
                raise UserError(env._("%s: choose a reason and explain the lower quantity.", line.key))
            line.write({
                "qty_accepted": float(accepted),
                "reason_code": code if lower else ("scope" if line.status == "pending" and asked else False),
                "reason": reason.strip() if lower else (
                    env._("The variation was not approved for this period.")
                    if line.status == "pending" and asked else False)})

    # ---- certification ----

    def action_certify(self, expected_revision=None):
        """Finalize the exact revision the client reviewed."""
        self.ensure_one()
        self._require_role("miqdar_core.group_controller")
        expected = expected_revision or self.env.context.get("expected_revision")
        this, user = self.sudo(), self.env.user
        contract = this.contract_id
        contract._lock_aggregate()
        revision = this._current_revision()
        if this.state != "accepted" or revision.decision != "accepted" or (expected and expected != this.revision):
            raise StaleRevisionError(self.env._("This is not the revision the client accepted. Reload the certificate."))
        if user in this.submitted_by_id | this.reviewed_by_id | this.line_ids.measurement_ids.engineer_id:
            raise AccessError(self.env._("You already took part in this certificate, so another person must certify it."))
        for line in this.line_ids:
            if round(line.scope_line_id.certified_qty, 3) != round(line.qty_prior, 3):
                raise StaleRevisionError(self.env._("%s changed since the review. Start a new revision.", line.key))
        this._refresh_amounts()
        issued = contract._today()
        if issued < this.period_end:
            raise UserError(self.env._("The period is still open until %s.", this.period_end))
        values = {
            "certified_by_id": user.id, "certified_at": fields.Datetime.now(), "issue_date": issued,
            "current_due_date": issued + timedelta(days=contract.payment_days),
            "retention_due_date": issued + timedelta(days=contract.retention_days)}
        this.write(values)
        snapshot = this._snapshot()
        this.line_ids.measurement_ids.write({"state": "reviewed"})
        this.write({"state": "certified", "snapshot": canonical.dumps(snapshot),
                    "snapshot_sha256": canonical.digest(snapshot)})
        for line in this.line_ids.filtered("qty_accepted"):
            # Native delivered quantity mirrors certified work, for standard sales reporting.
            line.scope_line_id.sale_line_id.qty_delivered = line.scope_line_id.certified_qty
        this.activity_unlink(["mail.mail_activity_data_todo"])
        this._issue_documents()
        self.env["miqdar.event"]._log(this, "certify", version=this.revision, justification=this.snapshot_sha256)

    def _names(self, record, field="name"):
        """The label in each document language. A language that is not installed keeps the source label."""
        known = self.env["res.lang"]._get_code
        return {key: record.with_context(lang=known(lang) or None)[field] or ""
                for key, (_document, lang) in DOCUMENTS.items()}

    def _snapshot(self):
        """Client-facing decision record. It never contains internal costs or files."""
        contract, currency = self.contract_id, self.currency_id

        def amount(value):
            return text(money(self.env, value, currency))

        def qty(value):
            return text(quantity(self.env, value))

        return {
            "schema": 1, "engine": valuation.ENGINE_VERSION, "certificate": self.name, "revision": self.revision,
            "contract": contract.name, "order": contract.sale_order_id.name,
            "project": self._names(contract.project_id), "customer": contract.partner_id.name,
            "contractor": contract.company_id.name, "currency": currency.name, "places": currency.decimal_places,
            "boq_version": contract.boq_version, "period": [self.period_start, self.period_end],
            "issue_date": self.issue_date, "current_due_date": self.current_due_date,
            "retention_due_date": self.retention_due_date, "timezone": contract.timezone,
            "terms": {
                "recovery_bp": contract.recovery_bp, "funded_advance": amount(contract._funded_advance()),
                "retention_bp": contract.retention_bp, "retention_cap": amount(contract.retention_cap)},
            "actors": {
                "submitted": [self.submitted_by_id.name, self.submitted_at],
                "reviewed": [self.reviewed_by_id.name, self.reviewed_at],
                "certified": [self.certified_by_id.name, self.certified_at]},
            "review_note": self.review_note or "",
            "reviewed_digest": self._current_revision().digest,
            "amounts": {name: amount(self[field]) for field, name in AMOUNTS.items()},
            "lines": [{
                "key": line.key, "name": self._names(line.scope_line_id), "unit": line.unit_code,
                "status": line.status, "rate": amount(line.price_unit), "scope": qty(line.scope_qty),
                "prior": qty(line.qty_prior), "requested": qty(line.qty_requested), "accepted": qty(line.qty_accepted),
                "reason_code": line.reason_code or "", "reason": line.reason or "",
                "amount_requested": amount(line.amount_requested), "amount_pending": amount(line.amount_pending),
                "amount_deferred": amount(line.amount_deferred), "amount_certified": amount(line.amount_certified),
                "evidence": [{"name": file.name, "sha256": file.sha256} for file in line.evidence_ids.filtered(
                    lambda file: file.visibility == "client" and file.state == "valid").sorted("id")],
            } for line in self.line_ids.sorted("key")],
        }

    def _snapshot_data(self):
        self.ensure_one()
        return json.loads(self.snapshot) if self.snapshot else {}

    def _issue_documents(self):
        """Render each installed language once and keep the bytes. Reprints return these bytes."""
        self.ensure_one()
        report = self.env["ir.actions.report"].with_context(report_pdf_no_attachment=True)
        for field, lang in DOCUMENTS.values():
            if self[field] or not self.env["res.lang"]._get_code(lang):
                continue
            content = report.with_context(lang=lang)._render_qweb_pdf("miqdar_core.report_certificate", [self.id])[0]
            content = content if isinstance(content, bytes) else str(content).encode()
            self.write({field: BinaryBytes(content), f"{field}_sha256": canonical.digest_bytes(content)})

    def action_download(self):
        self.ensure_one()
        self.check_access("read")
        lang = "ar" if (self.env.context.get("document_lang") or self.env.lang or "").startswith("ar") else "en"
        lang = lang if self[DOCUMENTS[lang][0]] else next((key for key in DOCUMENTS if self[DOCUMENTS[key][0]]), lang)
        field = DOCUMENTS[lang][0]
        if not self[field]:
            raise UserError(self.env._("The document is available once the certificate is issued."))
        return {"type": "ir.actions.act_url", "target": "self",
                "url": f"/web/content/miqdar.certificate/{self.id}/{field}"
                       f"?download=true&filename={self.name}-{lang}.pdf"}

    def action_open_trace(self):
        self.ensure_one()
        return {"type": "ir.actions.client", "tag": "miqdar_core.trace", "name": self.name,
                "context": {"active_id": self.id, "active_model": self._name},
                "params": {"certificate_id": self.id}}

    @api.constrains("snapshot", "snapshot_sha256")
    def _check_snapshot(self):
        for certificate in self.filtered("snapshot"):
            if canonical.digest(json.loads(certificate.snapshot)) != certificate.snapshot_sha256:
                raise ValidationError(self.env._("The snapshot does not match its digest."))
