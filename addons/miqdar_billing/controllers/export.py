import csv
import io

from odoo import http
from odoo.http import request


def _safe(cell):
    """Spreadsheet programs run text that starts like a formula."""
    text = str(cell)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


class ReconciliationExport(http.Controller):
    @http.route("/miqdar/reconciliation/<int:contract_id>.csv", type="http", auth="user", methods=["GET"], readonly=True)
    def export(self, contract_id):
        """Internal control file: certificate figures next to native invoice figures."""
        contracts = request.env["miqdar.contract"]
        if not request.env.user.has_group("miqdar_core.group_viewer"):
            raise request.not_found()
        contract = contracts.search([("id", "=", contract_id)])
        if not contract:
            raise request.not_found()
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(["contract", "certificate", "currency", "requested", "pending", "deferred", "certified",
                         "recovered", "invoice_total", "current", "retained", "native_invoice", "native_total",
                         "current_open", "retained_open", "billing_state", "as_of"])
        for certificate in contract.sudo()._issued():
            move = certificate.invoice_id
            writer.writerow([_safe(cell) for cell in (
                contract.name, certificate.name, certificate.currency_id.name, certificate.amount_requested,
                certificate.amount_pending, certificate.amount_deferred, certificate.amount_certified,
                certificate.amount_recovery, certificate.amount_invoice, certificate.amount_current,
                certificate.amount_retention, move.name or "", move.amount_total,
                sum(certificate._current_maturity().mapped("amount_residual_currency")),
                sum(certificate._retained_maturity().mapped("amount_residual_currency")),
                certificate.billing_state, contract._today())])
        return request.make_response("\ufeff" + stream.getvalue(), headers=[
            ("Content-Type", "text/csv; charset=utf-8"), ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("Content-Disposition", f'attachment; filename="miqdar-internal-{contract.id}.csv"')])
