import csv
import io

from odoo import fields, models
from odoo.exceptions import UserError

from odoo.addons.miqdar_core.engine import canonical
from odoo.addons.miqdar_core.engine.valuation import ValuationError, to_decimal
from odoo.addons.miqdar_core.models.tools import StaleRevisionError, money, text

AMOUNTS = ("certified", "recovered", "invoice_total", "current", "retained", "current_open", "retained_open")
COLUMNS = ("external_id", "certificate", *AMOUNTS)


class MiqdarOpeningCheck(models.Model):
    """Reconciles legacy opening figures with native documents that already exist.

    It never creates a journal entry. A wrong file shows its exact differences, a
    right one is confirmed once.
    """

    _name = "miqdar.opening.check"
    _description = "Opening balance check"
    _inherit = ["miqdar.guarded.mixin"]
    _order = "id desc"
    _guarded_fields = frozenset({"state", "sha256", "row_ids", "difference_count", "confirmed_at", "confirmed_by_id"})

    contract_id = fields.Many2one("miqdar.contract", required=True, index=True, ondelete="restrict")
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)
    content = fields.Binary("CSV file", attachment=True, required=True)
    name = fields.Char("File name", default="opening.csv")
    state = fields.Selection(
        [("new", "New"), ("previewed", "Compared"), ("confirmed", "Confirmed")], default="new", readonly=True)
    sha256 = fields.Char(readonly=True)
    row_ids = fields.One2many("miqdar.opening.check.row", "check_id", readonly=True)
    difference_count = fields.Integer(readonly=True)
    confirmed_at = fields.Datetime(readonly=True)
    confirmed_by_id = fields.Many2one("res.users", readonly=True)

    _confirmed_once = models.UniqueIndex(
        "(contract_id, sha256) WHERE state = 'confirmed'", "This opening file was already confirmed.")

    def _compare(self):
        raw = self.content.content if self.content else b""
        try:
            reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
            if tuple(reader.fieldnames or ()) != COLUMNS:
                raise UserError(self.env._("The first row must be exactly: %s", ",".join(COLUMNS)))
            records = list(reader)
        except (UnicodeDecodeError, csv.Error) as error:
            raise UserError(self.env._("Save the file as UTF-8 CSV.")) from error
        if not records or len({record["external_id"] for record in records}) != len(records):
            raise UserError(self.env._("Give one row for each document, without repeats."))
        found, matched = [], set()
        for number, record in enumerate(records, start=2):
            certificate = self._certificate_of(record["external_id"])
            if not certificate or certificate.name != record["certificate"]:
                found.append((number, record["external_id"] or "", "certificate", record["certificate"] or "",
                              certificate.name or self.env._("no such document")))
                continue
            matched.add(certificate.id)
            for field, native in self._native_values(certificate).items():
                given = record[field] or ""
                try:
                    same = to_decimal(given, self.contract_id.currency_id.decimal_places) == native
                except ValuationError:
                    same = False
                if not same:
                    found.append((number, record["external_id"], field, given, text(native)))
        for certificate in self._billed_certificates().filtered(lambda item: item.id not in matched):
            found.append((0, "", "certificate", self.env._("missing"), certificate.name))
        return canonical.digest_bytes(raw), found

    def _billed_certificates(self):
        return self.contract_id.sudo()._issued().filtered(lambda item: item._current_link().move_id.state == "posted")

    def _certificate_of(self, external_id):
        move = self.env.ref(external_id or "", raise_if_not_found=False) if "." in (external_id or "") else None
        if not move or move._name != "account.move":
            return self.env["miqdar.certificate"]
        return self._billed_certificates().filtered(lambda item: item._current_link().move_id == move.sudo())

    def _native_values(self, certificate):
        current, retained = certificate._current_maturity(), certificate._retained_maturity()
        move = certificate._current_link().move_id
        advance = move.invoice_line_ids.filtered("is_downpayment")
        invoiced = move.invoice_line_ids - advance
        values = {
            "certified": sum(invoiced.mapped("price_subtotal")), "recovered": -sum(advance.mapped("price_subtotal")),
            "invoice_total": move.amount_total, "current": sum(current.mapped("amount_currency")),
            "retained": sum(retained.mapped("amount_currency")),
            "current_open": sum(current.mapped("amount_residual_currency")),
            "retained_open": sum(retained.mapped("amount_residual_currency"))}
        currency = certificate.currency_id
        return {name: money(self.env, abs(currency.round(value)), currency) for name, value in values.items()}

    def action_preview(self):
        self.ensure_one()
        self._require_role("miqdar_billing.group_accountant")
        if self.state == "confirmed":
            raise UserError(self.env._("This file was already confirmed."))
        digest, found = self._compare()
        this = self.sudo()
        this.row_ids.unlink()
        this.write({"state": "previewed", "sha256": digest, "difference_count": len(found), "row_ids": [
            fields.Command.create({"number": number, "external_id": external, "field": field,
                                   "legacy_value": given, "native_value": native})
            for number, external, field, given, native in found]})

    def action_confirm(self):
        self.ensure_one()
        self._require_role("miqdar_billing.group_accountant")
        self.contract_id.sudo()._lock_aggregate()
        if self.state == "confirmed":
            return
        digest, found = self._compare()
        if self.state != "previewed" or digest != self.sha256:
            raise StaleRevisionError(self.env._("The file changed since the comparison. Compare it again."))
        if found:
            raise UserError(self.env._("The file still has %s differences. Nothing was confirmed.", len(found)))
        if self.sudo().search_count([
                ("contract_id", "=", self.contract_id.id), ("sha256", "=", digest), ("state", "=", "confirmed")], limit=1):
            raise UserError(self.env._("This opening file was already confirmed."))
        self.sudo().write({
            "state": "confirmed", "confirmed_at": fields.Datetime.now(), "confirmed_by_id": self.env.uid})
        self.env["miqdar.event"]._log(self, "opening_confirm", version=digest[:12])

    def write(self, vals):
        if {"content", "contract_id"} & set(vals):
            if any(item.state == "confirmed" for item in self):
                raise UserError(self.env._("This file was already confirmed."))
            super().write(vals)
            return self.sudo().write({"state": "new", "row_ids": [fields.Command.clear()], "difference_count": 0})
        return super().write(vals)


class MiqdarOpeningCheckRow(models.Model):
    _name = "miqdar.opening.check.row"
    _description = "Opening balance difference"
    _order = "number, id"

    check_id = fields.Many2one("miqdar.opening.check", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one(related="check_id.company_id", store=True, index=True)
    number = fields.Integer("Row")
    external_id = fields.Char("External ID")
    field = fields.Char("Figure")
    legacy_value = fields.Char("In the file")
    native_value = fields.Char("In Odoo")
