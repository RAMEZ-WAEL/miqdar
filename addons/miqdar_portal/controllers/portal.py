from odoo import http
from odoo.exceptions import AccessError, UserError
from odoo.fields import Domain
from odoo.http import request

from odoo.addons.miqdar_core.models.tools import StaleRevisionError
from odoo.addons.portal.controllers.portal import CustomerPortal

HEADERS = [("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff")]
DOCUMENT_FIELDS = {"en": "issued_pdf_en", "ar": "issued_pdf_ar"}
MAX_TEXT = 2000


class MiqdarPortal(CustomerPortal):
    """Portal users hold no access right on Miqdar models.

    Each request looks the certificate up through the live assignment, then hands
    the template a plain projection. Revoking an assignment works at once.
    """

    def _prepare_portal_counter_values(self, counter):
        domain = request.env["miqdar.certificate"]._client_domain()
        if counter == "miqdar_review_count":
            return "miqdar.certificate", domain & Domain("state", "=", "submitted"), "sudo"
        if counter == "miqdar_certificate_count":
            return "miqdar.certificate", domain, "sudo"
        return super()._prepare_portal_counter_values(counter)

    def _certificate(self, certificate_id):
        """Return the certificate on sudo, or a 404 that does not reveal it exists."""
        Certificate = request.env["miqdar.certificate"]
        certificate = Certificate.sudo().search(
            Certificate._client_domain() & Domain("id", "=", certificate_id), limit=1)
        if not certificate:
            raise request.not_found()
        return certificate

    @http.route("/my/certificates", type="http", auth="user", website=True, methods=["GET"])
    def certificates(self, **_kwargs):
        Certificate = request.env["miqdar.certificate"]
        found = Certificate.sudo().search(Certificate._client_domain(), order="period_end desc, id desc", limit=200)
        items = [found.browse(record.id)._client_view() for record in found]
        return request.render("miqdar_portal.certificate_list", {
            **self._prepare_portal_layout_values(), "items": items, "page_name": "miqdar_certificates"}, headers=HEADERS)

    @http.route("/my/certificates/<int:certificate_id>", type="http", auth="user", website=True, methods=["GET"])
    def certificate(self, certificate_id, saved=None, **_kwargs):
        return self._render(self._certificate(certificate_id), saved=bool(saved))

    def _render(self, certificate, *, typed=None, error="", stale=False, saved=False, status=200):
        return request.render("miqdar_portal.certificate_page", {
            **self._prepare_portal_layout_values(), "cert": certificate._client_view(), "typed": typed or {},
            "error": error, "stale": stale, "saved": saved, "page_name": "miqdar_certificate",
        }, headers=HEADERS, status=status)

    @http.route("/my/certificates/<int:certificate_id>/decide", type="http", auth="user", website=True,
                methods=["POST"], csrf=True)
    def decide(self, certificate_id, **form):
        """Record a decision on the revision that the page displayed."""
        certificate = self._certificate(certificate_id)
        typed = {name: value[:MAX_TEXT] for name, value in form.items() if isinstance(value, str)}
        env = request.env
        try:
            revision = typed.get("revision", "")
            if not revision.isdecimal():
                raise UserError(env._("Open the certificate again, the form is incomplete."))
            lines = {line.id: (
                typed.get(f"qty_{line.id}", "0").strip(), typed.get(f"code_{line.id}", ""),
                typed.get(f"reason_{line.id}", "").strip()) for line in certificate.line_ids}
            # The savepoint undoes a rejected decision while the page still renders.
            with env.cr.savepoint():
                certificate._record_decision(
                    int(revision), typed.get("digest", ""), typed.get("decision", ""), lines, typed.get("note", ""))
        except StaleRevisionError as error:
            certificate.invalidate_recordset()
            return self._render(certificate, typed=typed, error=str(error), stale=True, status=409)
        except (UserError, AccessError) as error:
            certificate.invalidate_recordset()
            return self._render(certificate, typed=typed, error=str(error), status=422)
        return request.redirect(f"/my/certificates/{certificate.id}?saved=1")

    @http.route("/my/certificates/<int:certificate_id>/files/<int:file_id>", type="http", auth="user", methods=["GET"])
    def evidence(self, certificate_id, file_id, **_kwargs):
        file = self._certificate(certificate_id)._client_files().filtered(lambda item: item.id == file_id)
        if not file:
            raise request.not_found()
        return self._send(file.content.content, file.mimetype, f"evidence-{file.id}")

    @http.route("/my/certificates/<int:certificate_id>/document/<string:lang>", type="http", auth="user", methods=["GET"])
    def document(self, certificate_id, lang, **_kwargs):
        certificate = self._certificate(certificate_id)
        field = DOCUMENT_FIELDS.get(lang)
        if not field or certificate.state != "certified" or not certificate[field]:
            raise request.not_found()
        return self._send(certificate[field].content, "application/pdf", f"{certificate.name}-{lang}")

    def _send(self, content, mimetype, name):
        extension = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}.get(mimetype)
        if not extension:
            raise request.not_found()
        return request.make_response(content, headers=[
            *HEADERS, ("Content-Type", mimetype), ("Content-Length", str(len(content))),
            ("Content-Disposition", f'attachment; filename="{name}.{extension}"')])
