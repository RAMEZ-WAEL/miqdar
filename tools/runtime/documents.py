"""Read every issued PDF back and compare the printed totals with the record. Writes nothing."""
import hashlib
from io import BytesIO
import json
import re

from pdfminer.high_level import extract_pages, extract_text

FIGURES = ("amount_requested", "amount_pending", "amount_deferred", "amount_certified", "amount_recovery",
           "amount_invoice", "amount_retention", "amount_current")
NUMBER = re.compile(r"[\d,]+\.\d+")


def printed(env):
    documents, problems = [], []
    for certificate in env["miqdar.certificate"].search([("state", "=", "certified")], order="id"):
        expected = {certificate._document_amount(f"{certificate[name]:.2f}") for name in FIGURES}
        for lang in ("en", "ar"):
            name = f"{certificate.contract_id.name}, {certificate.name}, {lang}"
            content = certificate[f"issued_pdf_{lang}"].content if certificate[f"issued_pdf_{lang}"] else b""
            if not content.startswith(b"%PDF-"):
                problems.append(f"{name}: no PDF is stored")
                continue
            if hashlib.sha256(content).hexdigest() != certificate[f"issued_pdf_{lang}_sha256"]:
                problems.append(f"{name}: the bytes differ from the issued digest")
            missing = sorted(expected - set(NUMBER.findall(extract_text(BytesIO(content)))))
            if missing:
                problems.append(f"{name}: not printed {', '.join(missing)}")
            documents.append({"name": name, "pages": len(list(extract_pages(BytesIO(content)))), "figures": len(expected)})
    return {"ok": bool(documents) and not problems, "documents": documents, "problems": problems}


print("MIQDAR_RESULT " + json.dumps(printed(env)))  # noqa: F821
