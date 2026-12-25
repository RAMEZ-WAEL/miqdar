from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.binary import BinaryBytes

from ..engine import boq_csv, canonical
from .tools import StaleRevisionError, money, quantity, text


class MiqdarBoqImport(models.Model):
    """Two-step import. The preview writes only to itself, applying is atomic."""

    _name = "miqdar.boq.import"
    _description = "BOQ import"
    _inherit = ["miqdar.guarded.mixin"]
    _order = "id desc"
    _guarded_fields = frozenset({"state", "row_ids", "sha256", "error_count", "live_digest", "applied_at"})

    contract_id = fields.Many2one("miqdar.contract", required=True, index=True, ondelete="cascade",
                                  domain=[("state", "=", "draft")])
    company_id = fields.Many2one(related="contract_id.company_id", store=True, index=True)
    content = fields.Binary("CSV file", attachment=True, required=True)
    filename = fields.Char()
    name = fields.Char(compute="_compute_name")
    state = fields.Selection(
        [("new", "New"), ("previewed", "Previewed"), ("applied", "Applied")], default="new", readonly=True)
    sha256 = fields.Char("File digest", readonly=True)
    live_digest = fields.Char(readonly=True, help="State of the scope when the preview was made.")
    row_ids = fields.One2many("miqdar.boq.import.row", "import_id", readonly=True)
    error_count = fields.Integer(readonly=True)
    applied_at = fields.Datetime(readonly=True)

    @api.depends("filename")
    def _compute_name(self):
        for item in self:
            item.name = item.filename or self.env._("BOQ import")

    def _live_digest(self):
        return canonical.digest([
            [line.key, text(round(line.quantity, 3)), text(round(line.price_unit, 6)), line.unit_id.code]
            for line in self.contract_id.sudo().scope_line_ids.sorted("key")])

    def _analyse(self):
        """Compare the stored file with live records and describe each row."""
        contract = self.contract_id
        units = {unit.code: unit for unit in self.env["miqdar.unit"].search([("company_id", "=", contract.company_id.id)])}
        no_task = self.env["project.task"].sudo()
        tasks = {task.name: task for task in no_task.search([("project_id", "=", contract.project_id.id)])}
        content = self.content.content if self.content else b""
        try:
            rows = boq_csv.parse(
                content, units={code: unit.indivisible for code, unit in units.items()}, tasks=set(tasks),
                places=contract.currency_id.decimal_places)
        except boq_csv.TemplateError as error:
            raise UserError(self._file_error(error)) from error
        existing = {line.key: line for line in contract.sudo().scope_line_ids}
        plan = []
        for row in rows:
            live = existing.get(row.key)
            before = self._row_text(live.quantity, live.unit_id.code, live.price_unit) if live else False
            if row.errors:
                action = "error"
            elif not live:
                action = "create"
            elif (float(row.quantity), float(row.unit_price), row.unit, tasks.get(row.task, no_task)) == (
                    round(live.quantity, 3), live.price_unit, live.unit_id.code, live.task_id):
                action = "same"
            else:
                action = "update"
            plan.append((row, action, before, units.get(row.unit), tasks.get(row.task, no_task)))
        return content, plan

    def _file_error(self, error):
        env = self.env
        return {
            "too_big": env._("The file is larger than 512 KB."),
            "not_utf8": env._("Save the file as UTF-8 CSV."),
            "bad_csv": env._("The file is not valid CSV: %s", error.detail),
            "columns": env._("The first row must be exactly: %s", error.detail),
            "no_rows": env._("The file has no rows."),
            "too_many_rows": env._("The file has more than %s rows.", error.detail),
        }[error.code]

    def _row_error(self, code, detail):
        env = self.env
        fixed = {
            "cell_count": env._("The row has %s cells.", detail),
            "bad_key": env._("The code is not valid: %s", detail),
            "duplicate_key": env._("The code repeats row %s.", detail),
            "no_description": env._("The description is empty."),
            "unknown_unit": env._("Unknown unit: %s", detail),
            "unknown_task": env._("No project task is named: %s", detail),
            "fractional_item": env._("This unit is counted in whole items: %s", detail),
        }
        if code in fixed:
            return fixed[code]
        field, _sep, problem = code.partition(":")
        label = env._("Quantity") if field == "quantity" else env._("Unit price")
        if problem == "zero":
            return env._("%s must be above zero.", label)
        if problem == "precision":
            return env._("%(field)s has too many decimal places: %(value)s", field=label, value=detail)
        return env._("%(field)s is not a valid positive number: %(value)s", field=label, value=detail)

    def action_preview(self):
        self.ensure_one()
        self._require_role("miqdar_core.group_controller")
        if self.state == "applied":
            raise UserError(self.env._("This file was already applied."))
        content, plan = self._analyse()
        this = self.sudo()
        this.row_ids.unlink()
        this.write({
            "state": "previewed", "sha256": canonical.digest_bytes(content), "live_digest": self._live_digest(),
            "error_count": sum(action == "error" for _row, action, *_rest in plan),
            "row_ids": [fields.Command.create({
                "number": row.number, "key": row.key, "description": row.description, "action": action,
                "message": "\n".join(self._row_error(*error) for error in row.errors),
                "before": before,
                "after": False if row.errors else self._row_text(row.quantity, row.unit, row.unit_price),
            }) for row, action, before, _unit, _task in plan]})

    def _row_text(self, amount, unit, price):
        certificate = self.env["miqdar.certificate"]
        return (f"{certificate._document_quantity(quantity(self.env, amount))} {unit} × "
                f"{certificate._document_amount(money(self.env, price, self.contract_id.currency_id))}")

    def action_apply(self):
        """Apply all rows or none. Replaying an applied file changes nothing."""
        self.ensure_one()
        self._require_role("miqdar_core.group_controller")
        contract = self.contract_id
        contract.sudo()._lock_aggregate()
        if self.state == "applied":
            return
        if contract.state != "draft":
            raise UserError(self.env._("The baseline is frozen. Use a variation to change the scope."))
        if contract.sale_order_id.state not in ("draft", "sent"):
            raise UserError(self.env._("Import the BOQ while the order is still a quotation."))
        content, plan = self._analyse()
        if self.state != "previewed" or canonical.digest_bytes(content) != self.sha256 \
                or self.live_digest != self._live_digest():
            raise StaleRevisionError(self.env._("The scope or the file changed since the preview. Preview it again."))
        if any(action == "error" for _row, action, *_rest in plan):
            raise UserError(self.env._("Correct the rows in error, then preview the file again."))
        existing = {line.key: line for line in contract.sudo().scope_line_ids}
        for row, action, _before, unit, task in plan:
            if action == "same":
                continue
            values = {"name": row.description, "unit_id": unit.id, "quantity": float(row.quantity),
                      "price_unit": float(row.unit_price), "task_id": task.id}
            line = existing.get(row.key)
            if line:
                line.write(values)
                line.sale_line_id.with_env(self.env).write({
                    name: value for name, value in line._sale_line_values().items() if name != "order_id"})
            else:
                line = self.env["miqdar.scope.line"].sudo().create({
                    **values, "key": row.key, "contract_id": contract.id, "status": "approved"})
                line.sale_line_id = self.env["sale.order.line"].create(line._sale_line_values()).id
            if row.description_ar and self.env["res.lang"]._get_data(code="ar_001"):
                line.with_context(lang="ar_001").name = row.description_ar
        self.sudo().write({"state": "applied", "applied_at": fields.Datetime.now()})
        self.env["miqdar.event"]._log(self, "boq_import", version=self.sha256[:12])

    def write(self, vals):
        if {"content", "contract_id"} & set(vals):
            if any(item.state == "applied" for item in self):
                raise UserError(self.env._("This file was already applied."))
            super().write(vals)
            return self.sudo().write({"state": "new", "error_count": 0, "row_ids": [fields.Command.clear()]})
        return super().write(vals)

    @api.model
    def _from_bytes(self, contract, content, filename):
        return self.create({"contract_id": contract.id, "content": BinaryBytes(content), "filename": filename})


class MiqdarBoqImportRow(models.Model):
    _name = "miqdar.boq.import.row"
    _description = "BOQ import row"
    _order = "number"

    import_id = fields.Many2one("miqdar.boq.import", required=True, index=True, ondelete="cascade")
    company_id = fields.Many2one(related="import_id.company_id", store=True, index=True)
    number = fields.Integer("Row")
    key = fields.Char("Code")
    description = fields.Char()
    action = fields.Selection(
        [("create", "New"), ("update", "Change"), ("same", "No change"), ("error", "Error")], required=True)
    message = fields.Text()
    before = fields.Char("On record")
    after = fields.Char("In the file")
