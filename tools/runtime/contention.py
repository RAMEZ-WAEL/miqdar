"""M07: two committed connections meet at a barrier. Runs on the verification database only.

Both transactions take their snapshot before either acts, so a check that trusts a
stale read would let both through.
"""
from datetime import date
import json
import threading

from odoo import api
from odoo.modules.registry import Registry

from odoo.addons.miqdar_demo.scenario import Contract, Site

NAME = env.cr.dbname  # noqa: F821
if "verify" not in NAME:
    raise SystemExit("this script runs on the verification database only")
RETRY = {"40001", "40P01"}


def sqlstate(error):
    return getattr(error, "pgcode", None) or getattr(error, "sqlstate", None)


def race(*calls):
    """Run ``(uid, function(env))`` pairs together and return their outcomes."""
    barrier, outcomes = threading.Barrier(len(calls), timeout=30), [None] * len(calls)

    def worker(position, uid, function):
        retries = 0
        for attempt in range(5):
            with Registry(NAME).cursor() as cr:
                own = api.Environment(cr, uid, {})
                cr.execute("SELECT count(*) FROM miqdar_contract")
                if attempt == 0:
                    barrier.wait()
                try:
                    value = function(own)
                    own.flush_all()
                    cr.commit()
                    outcomes[position] = {"result": value, "retries": retries}
                    return
                except Exception as error:
                    cr.rollback()
                    if sqlstate(error) in RETRY:
                        retries += 1
                        continue
                    outcomes[position] = {"error": type(error).__name__, "retries": retries}
                    return
        outcomes[position] = {"error": "retries exhausted", "retries": retries}

    threads = [threading.Thread(target=worker, args=(index, *call)) for index, call in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    return outcomes


def count(model, domain):
    with Registry(NAME).cursor() as cr:
        return api.Environment(cr, api.SUPERUSER_ID, {})[model].search_count(domain)


site = Site(env, "race", "Miqdar Race Contracting LLC", "ae", "AED", "Race Workspace")  # noqa: F821
story = Contract(site, "contention", "Contention")
story.advance(date(2026, 9, 1))
story.on(date(2026, 9, 30))
day = date(2026, 9, 20)
env.cr.commit()  # noqa: F821
users = {role: user.id for role, user in site.users.items()}
report = {}

items = [story.item("D03", "60", day, tag=tag) for tag in "ab"]
outcome = race(*((users["engineer"], lambda own, item=item: own["miqdar.measurement"].intake_batch([item])[0]["status"])
                 for item in items))
report["last_quantity"] = {
    "outcome": outcome, "ok": sorted(str(row.get("result")) for row in outcome) == ["created", "rejected"]}

item = story.item("F01", "10", day)
outcome = race(*[(users["engineer"], lambda own: own["miqdar.measurement"].intake_batch([item])[0]["status"])] * 2)
report["same_measurement"] = {
    "outcome": outcome, "ok": sorted(str(row.get("result")) for row in outcome) == ["created", "existing"]}

env.invalidate_all()  # noqa: F821
env.cr.rollback()  # noqa: F821
evidence = env["miqdar.evidence"].search([  # noqa: F821
    ("measurement_id.contract_id", "=", story.contract.id), ("state", "=", "new")])
story.as_("surveyor", evidence).action_validate()
certificate = story.submit(date(2026, 9, 1), date(2026, 9, 30))
env.cr.commit()  # noqa: F821
certificate_id = certificate.id


def decide(own):
    record = own["miqdar.certificate"].sudo().browse(certificate_id)
    lines = {line.id: (f"{line._proposed():f}", "", "") for line in record.line_ids}
    return record._record_decision(record.revision, record._current_revision().digest, "accepted", lines, "")


outcome = race(*[(users["client"], decide)] * 2)
report["same_decision"] = {"outcome": outcome, "ok": sorted(str(row.get("result")) for row in outcome) == ["False", "True"]}


def certify(own):
    own["miqdar.certificate"].browse(certificate_id).action_certify(1)
    return "certified"


outcome = race(*[(users["controller"], certify)] * 2)
report["same_certification"] = {
    "outcome": outcome, "ok": [row.get("result") for row in outcome].count("certified") == 1
    and count("miqdar.event", [("contract_id", "=", story.contract.id), ("action", "=", "certify")]) == 1}


def invoice(own):
    return own["miqdar.certificate"].browse(certificate_id).action_create_invoice()["res_id"]


order_id = story.contract.sale_order_id.id
outcome = race((users["accountant"], invoice), (users["accountant"], invoice),
               (api.SUPERUSER_ID, lambda own: own["sale.order"].browse(order_id)._create_invoices().ids))
made = {row.get("result") for row in outcome[:2]}
report["billing"] = {
    "outcome": outcome, "ok": len(made) == 1 and None not in made and "error" in outcome[2]
    and count("miqdar.billing.link", [("certificate_id", "=", certificate_id)]) == 1
    and count("account.move", [("line_ids.sale_line_ids.order_id", "=", order_id)]) == 2}

report["ok"] = all(part["ok"] for part in report.values())
print("MIQDAR_RESULT " + json.dumps(report))
