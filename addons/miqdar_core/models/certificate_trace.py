"""Read-only explanation of a certificate. Nothing in this file writes."""
from decimal import Decimal
import unicodedata

from odoo import api, models
from odoo.exceptions import UserError
from odoo.tools import formatLang

from .tools import compact, isolated, quantity, text


class MiqdarCertificate(models.Model):
    _inherit = "miqdar.certificate"

    @api.readonly
    def get_trace(self):
        """Data for the reconciliation view, limited to what the user may read."""
        self.ensure_one()
        self.check_access("read")
        this = self.sudo()
        result = this._shown_result()
        amounts = result.totals()
        return {
            "certificate": this._trace_header(),
            "headline": {"zero": this._shown(0 * amounts["requested"])["value"], **{
                name: this._shown(amount) for name, amount in (
                    ("requested", amounts["requested"]), ("current", amounts["current"]),
                    ("gap", amounts["requested"] - amounts["current"]))}},
            "steps": self._openable(self._trace_steps(result)),
            "comparison": this._trace_comparison(amounts),
            "later": this._trace_later(),
            "what_if": [{
                "id": line.id, "key": line.key, "name": line.name, "unit": line.unit_code or "",
                "status": line.status, "requested": compact(quantity(self.env, line.qty_requested)),
                "accepted": compact(quantity(self.env, line.qty_accepted) if this._is_decided() else line._proposed()),
                "step": "1" if line.scope_line_id.unit_id.indivisible else "0.001",
            } for line in this.line_ids.sorted("key") if line.qty_requested],
        }

    @api.readonly
    def what_if(self, accepted, approve_ids=()):
        """Recalculate with other quantities. The stored certificate stays as it is."""
        self.ensure_one()
        self.check_access("read")
        this = self.sudo()
        if not isinstance(accepted, dict) or not isinstance(approve_ids, (list, tuple)):
            raise UserError(self.env._("The preview request is not valid."))
        lines = {str(line.id): line for line in this.line_ids}
        if set(accepted) - set(lines) or {str(item) for item in approve_ids} - set(lines):
            raise UserError(self.env._("The preview refers to an unknown line."))
        baseline = this._shown_result()
        chosen = {line.id: quantity(self.env, line.qty_accepted) if this._is_decided() else line._proposed()
                  for line in this.line_ids}
        chosen.update({lines[key].id: quantity(self.env, value) for key, value in accepted.items()})
        result = this._evaluate(chosen, approve=set(approve_ids))
        return [{"code": name, "label": label, "before": this._shown(getattr(baseline, name)),
                 "after": this._shown(getattr(result, name)),
                 "changed": getattr(baseline, name) != getattr(result, name)}
                for name, label in this._amount_labels()]

    # ---- helpers, all on sudo recordsets after the access check ----

    def _is_decided(self):
        return self.state in ("accepted", "certified")

    def _shown_result(self):
        """Decided figures, or the suggestion supported by evidence before a decision."""
        if self._is_decided():
            return self._evaluate()
        return self._evaluate({line.id: line._proposed() for line in self.line_ids})

    def _shown(self, amount):
        value = Decimal(amount)
        return {"value": text(value), "text": formatLang(self.env, float(value), currency_obj=self.currency_id)}

    def _amount_labels(self):
        env = self.env
        return [
            ("requested", env._("Site request")), ("pending", env._("Pending variation")),
            ("deferred", env._("Deferred")), ("certified", env._("Certified this period")),
            ("recovery", env._("Advance recovered")), ("invoice", env._("Invoice total")),
            ("retention", env._("Retained, due later")), ("current", env._("Current installment"))]

    def _trace_header(self):
        labels = dict(self._fields["state"]._description_selection(self.env))
        return {
            "id": self.id, "name": self.name, "state": self.state, "state_label": labels[self.state],
            "decided": self._is_decided(), "revision": self.revision, "contract": self.contract_id.name,
            "project": self.contract_id.project_id.name, "customer": self.partner_id.name,
            "company": self.company_id.name, "currency": self.currency_id.name,
            "period_start": self.period_start.isoformat(), "period_end": self.period_end.isoformat(),
            "issue_date": self.issue_date.isoformat() if self.issue_date else "",
            "digest": (self.snapshot_sha256 or "")[:12],
            "siblings": [{"id": cert.id, "name": cert.name} for cert in self.contract_id.certificate_ids.filtered(
                lambda cert: cert.state != "withdrawn").sorted("sequence")],
        }

    def _record(self, record, label):
        return {"model": record._name, "id": record.id, "label": label}

    def _trace_steps(self, result):
        """Running total from the site request down to the current installment."""
        this, env = self.sudo(), self.env
        labels = dict(this._amount_labels())
        contract = this.contract_id
        explain = {
            "requested": env._("Work the site team reported for this period only."),
            "pending": env._("The variation was not approved for this period, so its work is excluded."),
            "deferred": env._("Requested on approved scope, but not accepted yet. It can be sent again."),
            "certified": env._("What the client accepted and the controller certified."),
            "recovery": env._(
                "%(rate)s%% of certified work to date, up to the advance received, less what was recovered before. "
                "It offsets the earlier advance invoice.", rate=text(Decimal(contract.recovery_bp) / 100)),
            "invoice": env._("The customer invoice for this certificate."),
            "retention": env._(
                "%(rate)s%% of certified work to date, up to the cap, less what was retained before. "
                "It is billed now and due later.", rate=text(Decimal(contract.retention_bp) / 100)),
            "current": env._("The part of the invoice that falls due first."),
        }
        subtotal = {"requested", "certified", "invoice", "current"}
        steps, running = [], Decimal(0)
        for code, label in this._amount_labels():
            amount = getattr(result, code)
            if code == "requested":
                running = amount
            elif code not in subtotal:
                running -= amount
            steps.append({
                "code": code, "label": labels[code], "kind": "total" if code in subtotal else "less",
                "amount": this._shown(amount), "running": this._shown(running), "explain": explain[code],
                "lines": self._trace_lines(code, result)})
        return steps

    def _trace_lines(self, code, result):
        this, env = self.sudo(), self.env
        lines = {line.key: line for line in this.line_ids}
        if code in ("recovery", "retention"):
            before = getattr(result, f"{code}_to_date") - getattr(result, code)
            return [{
                "key": "", "name": env._("Cumulative calculation"), "plain": False, "amount": this._shown(getattr(result, code)),
                "formula": env._("%(after)s to date − %(before)s before = %(now)s now",
                                 after=isolated(this._shown(getattr(result, f"{code}_to_date"))["text"]),
                                 before=isolated(this._shown(before)["text"]),
                                 now=isolated(this._shown(getattr(result, code))["text"])),
                "decision": "", "reason": "", "records": [self._record(this.contract_id, env._("Contract terms"))]}]
        if code in ("invoice", "current"):
            return []
        entries = []
        for row in result.lines:
            amount = getattr(row, code)
            if not amount:
                continue
            line = lines[row.key]
            asked, taken = quantity(env, line.qty_requested), quantity(env, line.qty_accepted)
            if not this._is_decided():
                taken = line._proposed()
            shown = {"requested": asked, "pending": asked, "deferred": asked - taken, "certified": taken}[code]
            records = [self._record(line.scope_line_id, env._(
                "Scope %(key)s, BOQ version %(version)s", key=line.key,
                version=line.scope_line_id.version_from or "–"))]
            if line.scope_line_id.variation_id:
                records.append(self._record(line.scope_line_id.variation_id, line.scope_line_id.variation_id.name))
            records += [self._record(item, env._("Measurement by %s", item.engineer_id.name))
                        for item in line.measurement_ids]
            records += [self._record(file, file.name) for file in line.evidence_ids]
            if line.scope_line_id.task_id:
                records.append(self._record(line.scope_line_id.task_id, line.scope_line_id.task_id.name))
            # Pending work is excluded by the effective date, nobody decided on it in this certificate.
            decided = this.reviewed_by_id if code in ("deferred", "certified") else this.reviewed_by_id.browse()
            entries.append({
                "key": line.key, "name": line.name, "amount": this._shown(amount), "plain": True,
                "formula": f"{this._document_quantity(shown)} {line.unit_code} × {this._shown(Decimal(str(line.price_unit)))['text']}",
                "decision": env._("Decided by %s", decided.name) if decided else "",
                "reason": (line.reason or "") if code in ("pending", "deferred") else "",
                "records": records})
        return entries

    def _openable(self, steps):
        """Filter the links of all steps with one access check for each model."""
        entries = [entry for step in steps for entry in step["lines"]]
        kept = {(row["model"], row["id"]) for row in self._readable(
            [record for entry in entries for record in entry["records"]])}
        for entry in entries:
            entry["records"] = [row for row in entry["records"] if (row["model"], row["id"]) in kept]
        return steps

    def _readable(self, records):
        """Drop links that the current user cannot open."""
        user_env = self.with_user(self.env.user).env
        wanted = {}
        for entry in records:
            wanted.setdefault(entry["model"], set()).add(entry["id"])
        kept = {model: set(user_env[model].browse(ids)._filtered_access("read").ids) for model, ids in wanted.items()}
        return [entry for entry in records if entry["id"] in kept[entry["model"]]]

    def _trace_comparison(self, amounts):
        """This period next to the one before. Issued figures come from the frozen snapshots."""
        previous = self.contract_id._issued().filtered(lambda cert: cert.sequence < self.sequence)[-1:]
        earlier = previous._snapshot_data().get("amounts", {}) if previous else {}
        frozen = self._snapshot_data().get("amounts", {})
        rows = []
        for code, label in [*self._amount_labels(), ("cumulative", self.env._("Certified to date"))]:
            now = Decimal(frozen.get(code, amounts[code]))
            before = Decimal(earlier.get(code, "0"))
            rows.append({"code": code, "label": label, "previous": self._shown(before),
                         "now": self._shown(now), "change": self._shown(now - before)})
        return {
            "previous": previous.name or "", "rows": rows,
            # A certified figure that no longer equals its snapshot would be a defect worth showing.
            "intact": all(Decimal(frozen[code]) == amounts[code] for code in frozen if code in amounts)}

    def _trace_later(self):
        """Where work deferred or excluded here was sent again."""
        later = []
        targets = {}
        for target in self.env["miqdar.certificate.line"].search([
                ("measurement_ids", "in", self.line_ids.resubmission_ids.ids), ("certificate_id.state", "!=", "withdrawn")]):
            for item in target.measurement_ids:
                targets[item] = target
        for line in self.line_ids:
            for item in line.resubmission_ids.filtered(lambda entry: entry.state in ("submitted", "reviewed")):
                target = targets.get(item, self.env["miqdar.certificate.line"])
                later.append({
                    "key": line.key, "name": line.name, "quantity": self._document_quantity(quantity(self.env, item.quantity)),
                    "unit": line.unit_code or "", "certificate": target.certificate_id.name or "",
                    "certificate_id": target.certificate_id.id or 0,
                    "certified": target.certificate_id.state == "certified"})
        return later

    # ---- helpers of the issued document ----

    @api.model
    def _document_amount(self, value):
        return f"{Decimal(str(value)):,}"

    @api.model
    def _document_quantity(self, value):
        number = Decimal(str(value))
        return f"{number.to_integral_value() if number == number.to_integral_value() else number.normalize():,f}"

    def _document_dir(self, value):
        """Direction of a free text by its first letter, so a Latin name keeps its brackets in an Arabic page."""
        first = next((kind for kind in map(unicodedata.bidirectional, value or "") if kind in ("L", "R", "AL")), "L")
        return "ltr" if first == "L" else "rtl"

    def _document_reason(self, code):
        field = self.env["miqdar.certificate.line"]._fields["reason_code"]
        return dict(field._description_selection(self.env)).get(code, "")
