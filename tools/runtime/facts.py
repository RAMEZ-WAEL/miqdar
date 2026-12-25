"""Read the native figures of the seeded story. Writes nothing."""
import json


def facts(env):
    result = {"odoo": env["ir.module.module"].search([("name", "=", "base")]).latest_version, "contracts": {}}
    for contract in env["miqdar.contract"].search([], order="id"):
        rows = {}
        for certificate in contract.certificate_ids.sorted("sequence"):
            move = certificate.invoice_id
            rows[certificate.name] = {
                "id": certificate.id, "state": certificate.state, "snapshot": certificate.snapshot_sha256 or "",
                "pdf_en": certificate.issued_pdf_en_sha256 or "", "pdf_ar": certificate.issued_pdf_ar_sha256 or "",
                "requested": certificate.amount_requested, "certified": certificate.amount_certified,
                "native_total": move.amount_total, "native_residual": move.amount_residual,
                "maturities": [[str(line.date_maturity), line.amount_currency, line.amount_residual_currency]
                               for line in move._miqdar_maturities()]}
        key = (env["ir.model.data"].search([
            ("model", "=", "account.move"), ("res_id", "in", contract.certificate_ids.invoice_id.ids),
            ("module", "=", "__import__")], limit=1).name or "").removeprefix("miqdar_").removesuffix("_c001_invoice")
        result["contracts"][key or f"contract_{contract.currency_id.name.lower()}"] = {
            "id": contract.id, "order": contract.sale_order_id.id, "currency": contract.currency_id.name, "approved_scope": contract.approved_scope,
            "certified": contract.certified_amount, "open": contract.open_balance, "certificates": rows,
            "measurements": len(contract.measurement_ids), "events": len(contract.event_ids)}
    return result


print("MIQDAR_RESULT " + json.dumps(facts(env)))  # noqa: F821
