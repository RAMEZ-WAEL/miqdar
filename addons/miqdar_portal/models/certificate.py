from odoo import models
from odoo.fields import Domain

from odoo.addons.miqdar_core.engine.valuation import to_decimal
from odoo.addons.miqdar_core.models.certificate import AMOUNTS
from odoo.addons.miqdar_core.models.tools import compact, quantity, text


class MiqdarCertificate(models.Model):
    _inherit = "miqdar.certificate"

    def _client_domain(self):
        """Certificates a named representative may know about. Drafts are not among them."""
        return Domain([
            ("contract_id.assignment_ids", "any", [("user_id", "=", self.env.uid), ("active", "=", True)]),
            ("state", "in", ("submitted", "accepted", "referred", "declined", "certified")),
        ])

    def _client_files(self):
        """Explicit allowlist: validated, client-visible files used in this certificate."""
        self.ensure_one()
        return self.line_ids.evidence_ids.filtered(
            lambda file: file.visibility == "client" and file.state == "valid")

    def _client_view(self):
        """The complete projection given to the portal. Templates never receive a record."""
        self.ensure_one()
        waiting = self.state == "submitted"
        labels = dict(self._fields["state"]._description_selection(self.env))
        revision = self._current_revision()
        files = self._client_files()

        def shown(amount):
            return self._document_amount(text(to_decimal(amount, self.currency_id.decimal_places)))

        lines = []
        for line in self.line_ids.sorted("key"):
            default = line._proposed() if waiting else quantity(self.env, line.qty_accepted)
            lines.append({
                "id": line.id, "key": line.key, "name": line.name, "unit": line.unit_code or "",
                "status": line.status, "rate": shown(line.price_unit),
                "scope": self._document_quantity(line.scope_qty), "prior": self._document_quantity(line.qty_prior),
                "requested": self._document_quantity(line.qty_requested), "requested_raw": compact(quantity(self.env, line.qty_requested)),
                "evidenced": self._document_quantity(line.qty_evidenced),
                "accepted": self._document_quantity(line.qty_accepted), "default": compact(default),
                "limit": compact(line._acceptable()),
                "early": self._document_quantity(line._too_early()) if line.status == "approved" and line._too_early() else "",
                "effective_from": str(line.scope_line_id.effective_from or ""),
                "step": "1" if line.scope_line_id.unit_id.indivisible else "0.001",
                "amount_requested": shown(line.amount_requested), "amount_certified": shown(line.amount_certified),
                "reason": line.reason or "", "reason_label": self._document_reason(line.reason_code),
                "files": [{"id": file.id, "name": file.name} for file in line.evidence_ids & files],
            })
        view = {
            "id": self.id, "name": self.name, "state": self.state, "state_label": labels[self.state],
            "waiting": waiting, "revision": revision.number, "digest": revision.digest or "",
            "project": self.contract_id.project_id.name, "contractor": self.company_id.name,
            "currency": self.currency_id.name, "period_start": str(self.period_start), "period_end": str(self.period_end),
            "issue_date": str(self.issue_date or ""), "current_due": str(self.current_due_date or ""),
            "retention_due": str(self.retention_due_date or ""), "note": self.review_note or "",
            "amounts": {name: shown(self[field]) for field, name in AMOUNTS.items()}, "lines": lines,
            "reasons": [(code, label) for code, label in
                        self.env["miqdar.certificate.line"]._fields["reason_code"]._description_selection(self.env)],
            "invoice": None,
            "documents": [lang for lang in ("en", "ar") if self.state == "certified" and self[f"issued_pdf_{lang}"]],
        }
        move = self.invoice_id
        if move.state == "posted":
            current, retained = self._current_maturity(), self._retained_maturity()
            view["invoice"] = {
                "number": move.name, "as_of": str(self.contract_id._today()),
                "current_open": shown(sum(current.mapped("amount_residual_currency"))),
                "retained_open": shown(sum(retained.mapped("amount_residual_currency"))),
                "open": shown(move.amount_residual), "reversed": self.billing_state == "reversed"}
        return view
