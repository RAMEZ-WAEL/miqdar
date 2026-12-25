"""Seed the demonstration. Runs inside ``odoo shell`` and only on an empty scenario."""
import json

from odoo.addons.miqdar_demo import scenario

with open("/run/miqdar/logins.json", encoding="utf-8") as stream:
    LOGINS = json.load(stream)

env.ref("base.user_admin").password = LOGINS["admin"]  # noqa: F821
ping = env.ref("mail.ir_cron_module_update_notification", raise_if_not_found=False)  # noqa: F821
if ping:
    ping.active = False
# wkhtmltopdf reads the style sheets from inside the container, not through the published port.
env["ir.config_parameter"].set_str("report.url", "http://127.0.0.1:8069")  # noqa: F821
env.cr.commit()  # noqa: F821
created = scenario.seed(env, LOGINS)  # noqa: F821
env.cr.commit()  # noqa: F821
print("MIQDAR_RESULT " + json.dumps({"ok": True, "created": created}))
