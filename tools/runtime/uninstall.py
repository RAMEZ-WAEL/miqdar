"""Uninstall the suite. Run it on a disposable copy of the database only."""
import json

if not env.cr.dbname.endswith("_disposable"):  # noqa: F821
    raise SystemExit("this script runs on a disposable database only")
env["ir.module.module"].search([("name", "=", "miqdar_core")]).button_immediate_uninstall()  # noqa: F821
env.invalidate_all()  # noqa: F821
left = env["ir.module.module"].search([("name", "like", "miqdar_"), ("state", "=", "installed")]).mapped("name")  # noqa: F821
invoices = env["account.move"].search_count([("move_type", "=", "out_invoice"), ("state", "=", "posted")])  # noqa: F821
print("MIQDAR_RESULT " + json.dumps({"ok": not left and invoices > 0, "left": left, "posted_invoices": invoices}))
