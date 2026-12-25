import base64
import binascii
from datetime import date
import re
import uuid

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools.binary import BinaryBytes

from ..engine import canonical
from .tools import compact, quantity, text

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
ITEM_KEYS = {"source_uuid", "revision", "contract_id", "scope_key", "work_date", "quantity", "location",
             "note", "origin_line_id", "evidence"}
REQUIRED = ITEM_KEYS - {"note", "origin_line_id", "evidence"}
EVIDENCE_KEYS = {"name", "covered_qty", "visibility", "content"}
MAX_ITEMS = 50


class IntakeProblem(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message
        super().__init__(message)


class MiqdarMeasurement(models.Model):
    """Work done in a period. The quantity is always an increment, never a running total."""

    _name = "miqdar.measurement"
    _description = "Site measurement"
    _inherit = ["miqdar.guarded.mixin"]
    _order = "work_date desc, id desc"
    _guarded_fields = frozenset({
        "state", "revision", "digest", "engineer_id", "submitted_at", "supersedes_id"})

    source_uuid = fields.Char(
        "Source ID", required=True, index=True, copy=False, default=lambda self: str(uuid.uuid4()))
    revision = fields.Integer(default=1, required=True, readonly=True, copy=False)
    digest = fields.Char(readonly=True, copy=False)
    contract_id = fields.Many2one("miqdar.contract", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)
    scope_line_id = fields.Many2one(
        "miqdar.scope.line", required=True, index=True, ondelete="restrict",
        domain="[('contract_id', '=', contract_id), ('status', '!=', 'rejected')]")
    unit_code = fields.Char(related="scope_line_id.unit_id.code", string="Unit")
    task_id = fields.Many2one(related="scope_line_id.task_id", store=True)
    work_date = fields.Date(required=True)
    location = fields.Char(required=True)
    quantity = fields.Float("Quantity this period", digits=(16, 3), required=True)
    note = fields.Text()
    evidence_ids = fields.One2many("miqdar.evidence", "measurement_id")
    engineer_id = fields.Many2one(
        "res.users", required=True, readonly=True, default=lambda self: self.env.user, ondelete="restrict")
    submitted_at = fields.Datetime(readonly=True, copy=False)
    supersedes_id = fields.Many2one("miqdar.measurement", readonly=True, copy=False, ondelete="restrict")
    origin_line_id = fields.Many2one(
        "miqdar.certificate.line", index=True, ondelete="restrict",
        domain="[('contract_id', '=', contract_id), ('scope_line_id', '=', scope_line_id), "
               "('certificate_id.state', '=', 'certified')]",
        help="The certificate line that deferred or excluded this work earlier.")
    state = fields.Selection(
        [("draft", "Draft"), ("submitted", "Submitted"), ("reviewed", "Decided in a certificate"),
         ("superseded", "Replaced"), ("cancelled", "Cancelled")],
        default="draft", required=True, readonly=True, copy=False, index=True)
    certified_qty = fields.Float("Accepted earlier", related="scope_line_id.certified_qty")
    remaining_qty = fields.Float("Still in scope", related="scope_line_id.remaining_qty")

    _source_unique = models.Constraint(
        "UNIQUE (source_uuid, revision)", "This measurement was already received.")
    _current_unique = models.UniqueIndex(
        "(source_uuid) WHERE state IN ('draft', 'submitted', 'reviewed')",
        "Another revision of this measurement is current.")
    _quantity_positive = models.Constraint("CHECK (quantity > 0)", "Enter a quantity above zero.")

    @api.depends("scope_line_id.key", "quantity", "work_date")
    def _compute_display_name(self):
        for item in self:
            if item.scope_line_id:
                amount = item.env["miqdar.certificate"]._document_quantity(compact(quantity(item.env, item.quantity)))
                item.display_name = f"{item.scope_line_id.key} · {amount} · {item.work_date or ''}"
            else:
                item.display_name = item.env._("New measurement")

    @api.constrains("source_uuid")
    def _check_uuid(self):
        for item in self:
            if not UUID.fullmatch(item.source_uuid):
                raise UserError(self.env._("The source ID must be a lowercase UUID."))

    @api.constrains("scope_line_id", "contract_id", "quantity", "origin_line_id")
    def _check_scope(self):
        for item in self:
            scope = item.scope_line_id
            if scope.contract_id != item.contract_id:
                raise UserError(self.env._("Choose a scope line of the same contract."))
            if quantity(self.env, item.quantity) % 1 and scope.unit_id.indivisible:
                raise UserError(self.env._("%s is counted in whole items.", scope.key))
            origin = item.origin_line_id
            if origin and (origin.scope_line_id != scope or origin.certificate_id.state != "certified"):
                raise UserError(self.env._("The earlier decision belongs to another scope line."))

    def write(self, vals):
        content = {"contract_id", "scope_line_id", "work_date", "location", "quantity", "note",
                   "origin_line_id", "source_uuid", "evidence_ids"}
        if content & set(vals) and any(item.state != "draft" for item in self):
            raise UserError(self.env._("A submitted measurement is not edited. Send a new revision."))
        return super().write(vals)

    def unlink(self):
        if any(item.state != "draft" for item in self):
            raise UserError(self.env._("A submitted measurement stays on record."))
        return super().unlink()

    # ---- workflow ----

    def _in_open_review(self):
        return bool(self.env["miqdar.certificate.line"].sudo().search_count([
            ("measurement_ids", "in", self.ids),
            ("certificate_id.state", "in", ("submitted", "accepted"))], limit=1))

    def _check_site_authority(self):
        self.ensure_one()
        self._require_role("miqdar_core.group_engineer")
        if self.env.user not in self.contract_id.sudo().engineer_ids or self.engineer_id != self.env.user:
            raise AccessError(self.env._("Only the assigned engineer who measured the work can submit it."))

    def action_submit(self):
        for item in self:
            item._check_site_authority()
            item.contract_id.sudo()._lock_aggregate()
            if item.state != "draft":
                if item.state == "submitted":
                    continue
                raise UserError(self.env._("This measurement was already decided or replaced."))
            item._submit()

    def _submit(self):
        """Validate against locked history, then make the measurement countable."""
        self.ensure_one()
        contract, scope = self.contract_id.sudo(), self.scope_line_id.sudo()
        if contract.state != "active":
            raise UserError(self.env._("The contract is not active."))
        if scope.status == "rejected":
            raise UserError(self.env._("This scope line was rejected."))
        if self.work_date > contract._today():
            raise UserError(self.env._("The work date is in the future."))
        closed = contract._issued()[-1:].period_end
        if closed and self.work_date <= closed:
            raise UserError(self.env._(
                "The period up to %s is certified. Date the new inspection in the open period.", closed))
        if scope.status == "approved" and not scope._is_effective(self.work_date):
            raise UserError(self.env._(
                "%(key)s counts from %(date)s. Earlier work is not part of the approved scope.",
                key=scope.key, date=scope.effective_from))
        if not self.origin_line_id:
            self._warn_about_deferral()
        else:
            allowance = self.origin_line_id.sudo()._open_deferral()
            if quantity(self.env, self.quantity) > allowance:
                raise UserError(self.env._(
                    "Only %s of the earlier deferral is still open.", compact(allowance)))
        waiting = sum(self.sudo().search([
            ("scope_line_id", "=", scope.id), ("state", "=", "submitted"), ("id", "!=", self.id),
        ]).mapped("quantity"))
        asked = quantity(self.env, round(scope.certified_qty + waiting + self.quantity, 3))
        if asked > quantity(self.env, scope.quantity):
            raise UserError(self.env._(
                "%(key)s: %(asked)s would exceed the scope of %(scope)s.", key=scope.key,
                asked=compact(asked), scope=compact(quantity(self.env, scope.quantity))))
        self.sudo().write({
            "state": "submitted", "submitted_at": fields.Datetime.now(),
            "digest": self.digest or canonical.digest(self._payload())})
        self.env["miqdar.event"]._log(
            self, "measure", version=f"{self.source_uuid} r{self.revision}", justification=self.note)
        if contract.surveyor_id and not self.evidence_ids:
            contract.with_context(mail_activity_quick_update=True).activity_schedule(
                "mail.mail_activity_data_todo", user_id=contract.surveyor_id.id,
                summary=self.env._("Evidence missing for %s", scope.key))

    def _warn_about_deferral(self):
        """New work and resubmitted work must not be confused.

        While a deferral is open, the engineer has to say which one this is.
        """
        lines = self.env["miqdar.certificate.line"].sudo().search([
            ("scope_line_id", "=", self.scope_line_id.id), ("certificate_id.state", "=", "certified")])
        if any(line._open_deferral() for line in lines) and not (self.note or "").strip():
            raise UserError(self.env._(
                "%s has work deferred earlier. Link the earlier decision, or write in the note why this is new work.",
                self.scope_line_id.key))

    def action_cancel(self):
        for item in self:
            item._check_site_authority()
            item.contract_id.sudo()._lock_aggregate()
            if item.state not in ("draft", "submitted") or item._in_open_review():
                raise UserError(self.env._("This measurement is already under review."))
            item.sudo().write({"state": "cancelled"})
            self.env["miqdar.event"]._log(item, "measure_cancel", version=item.revision)

    def _payload(self):
        """The business content that a replay must repeat exactly."""
        self.ensure_one()
        return self._payload_of({
            "source_uuid": self.source_uuid, "revision": self.revision, "contract_id": self.contract_id.id,
            "scope_key": self.scope_line_id.key, "work_date": self.work_date.isoformat(),
            "quantity": text(quantity(self.env, self.quantity)), "location": self.location,
            "note": self.note or "", "origin_line_id": self.origin_line_id.id or False,
        }, [(e.name, e.sha256, text(quantity(self.env, e.covered_qty)), e.visibility) for e in self.evidence_ids])

    @api.model
    def _payload_of(self, values, evidence):
        return {**values, "evidence": sorted([list(entry) for entry in evidence])}

    # ---- device intake, called through Odoo's JSON-2 API with the user's own key ----

    @api.model
    def intake_batch(self, items):
        """Receive measurements. Every item gets its own explicit result.

        ``created`` and ``existing`` are successes, so a client may resend a batch
        until it has an answer. ``conflict``, ``stale`` and ``rejected`` need a person.
        """
        if not self.env.user.has_group("miqdar_core.group_engineer"):
            raise AccessError(self.env._("Your role does not allow this step."))
        if not isinstance(items, list) or not 0 < len(items) <= MAX_ITEMS:
            raise UserError(self.env._("Send between 1 and %s measurements.", MAX_ITEMS))
        results = []
        for item in items:
            identity = item if isinstance(item, dict) else {}
            result = {"source_uuid": str(identity.get("source_uuid", ""))[:64],
                      "revision": identity.get("revision") if type(identity.get("revision")) is int else 0}
            try:
                with self.env.cr.savepoint():
                    status, record = self._intake_one(item)
                result.update(status=status, id=record.id)
            except IntakeProblem as problem:
                result.update(status=problem.status, message=problem.message)
            except (UserError, AccessError) as error:
                result.update(status="rejected", message=str(error))
            results.append(result)
        return results

    def _parse_item(self, item):
        def reject(message):
            raise IntakeProblem("rejected", message)

        if not isinstance(item, dict) or set(item) - ITEM_KEYS or REQUIRED - set(item):
            reject(self.env._("The measurement has missing or unknown fields."))
        texts = ("source_uuid", "scope_key", "work_date", "quantity", "location")
        if any(not isinstance(item[name], str) for name in texts) or type(item["revision"]) is not int \
                or type(item["contract_id"]) is not int or not isinstance(item.get("note", ""), str):
            reject(self.env._("A field has the wrong type. Send quantities as text."))
        if not UUID.fullmatch(item["source_uuid"]) or item["revision"] < 1:
            reject(self.env._("The source ID must be a lowercase UUID."))
        try:
            work_date = date.fromisoformat(item["work_date"])
        except ValueError:
            reject(self.env._("The work date is invalid."))
        origin = item.get("origin_line_id") or False
        if origin and type(origin) is not int:
            reject(self.env._("A field has the wrong type. Send quantities as text."))
        files = item.get("evidence", [])
        if not isinstance(files, list) or len(files) > 5:
            reject(self.env._("Send at most 5 evidence files."))
        evidence = []
        for entry in files:
            if not isinstance(entry, dict) or set(entry) != EVIDENCE_KEYS \
                    or any(not isinstance(entry[name], str) for name in EVIDENCE_KEYS) \
                    or entry["visibility"] not in ("internal", "client"):
                reject(self.env._("An evidence file has missing or unknown fields."))
            try:
                content = base64.b64decode(entry["content"], validate=True)
            except (binascii.Error, ValueError):
                reject(self.env._("An evidence file is not valid base64."))
            evidence.append({"name": entry["name"], "visibility": entry["visibility"], "content": content,
                             "covered_qty": quantity(self.env, entry["covered_qty"])})
        values = {
            "source_uuid": item["source_uuid"], "revision": item["revision"], "contract_id": item["contract_id"],
            "scope_key": item["scope_key"], "work_date": work_date.isoformat(),
            "quantity": text(quantity(self.env, item["quantity"])), "location": item["location"].strip(),
            "note": item.get("note", ""), "origin_line_id": origin}
        digest = canonical.digest(self._payload_of(values, [
            (e["name"], canonical.digest_bytes(e["content"]), text(e["covered_qty"]), e["visibility"])
            for e in evidence]))
        return values, evidence, digest

    def _intake_one(self, item):
        env = self.env
        values, evidence, digest = self._parse_item(item)
        contract = env["miqdar.contract"].search([("id", "=", values["contract_id"])])
        if not contract or env.user not in contract.sudo().engineer_ids:
            raise IntakeProblem("rejected", env._("You are not assigned to this contract."))
        contract.sudo()._lock_aggregate()
        latest = self.sudo().search(
            [("source_uuid", "=", values["source_uuid"])], order="revision desc", limit=1)
        revision = values["revision"]
        if latest:
            if latest.contract_id != contract or latest.engineer_id != env.user:
                raise IntakeProblem("conflict", env._("This source ID is already used for other work."))
            if revision == latest.revision:
                if latest.digest != digest:
                    raise IntakeProblem("conflict", env._("This revision was already received with different content."))
                return "existing", latest
            if revision < latest.revision:
                raise IntakeProblem("stale", env._("Revision %s is already on record.", latest.revision))
        if revision != (latest.revision if latest else 0) + 1:
            raise IntakeProblem("conflict", env._("An earlier revision is missing."))
        if latest:
            if latest.state not in ("draft", "submitted") or latest._in_open_review():
                raise IntakeProblem("conflict", env._("The earlier revision is already under review."))
            latest.write({"state": "superseded"})
            latest.flush_recordset()  # the unique index must see it before the insert
        scope = env["miqdar.scope.line"].search([
            ("contract_id", "=", contract.id), ("key", "=", values["scope_key"])])
        if not scope:
            raise IntakeProblem("rejected", env._("Unknown scope code: %s", values["scope_key"][:32]))
        # sudo only to set the workflow fields. The engineer stays the author.
        record = self.sudo().create({
            "source_uuid": values["source_uuid"], "revision": revision, "contract_id": contract.id,
            "scope_line_id": scope.id, "work_date": values["work_date"], "quantity": float(values["quantity"]),
            "location": values["location"], "note": values["note"] or False,
            "origin_line_id": values["origin_line_id"], "supersedes_id": latest.id,
            "engineer_id": env.uid, "digest": digest,
            "evidence_ids": [fields.Command.create({
                "name": entry["name"], "visibility": entry["visibility"], "covered_qty": float(entry["covered_qty"]),
                "content": BinaryBytes(entry["content"])}) for entry in evidence],
        }).sudo(False)
        record._submit()
        return "created", record
