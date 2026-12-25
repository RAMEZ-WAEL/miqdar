from odoo import api, models
from odoo.exceptions import AccessError


class GuardedMixin(models.AbstractModel):
    """Fields that only the server-side workflow may set.

    ``ir.access`` decides who may touch a record. This mixin decides which fields
    a direct create or write may carry. Workflow methods check the role first,
    then write these fields on a narrow ``sudo()`` recordset.
    """

    _name = "miqdar.guarded.mixin"
    _description = "Workflow guarded fields"
    _guarded_fields = frozenset()

    def _guarded_names(self):
        """Extension point for add-ons that add workflow fields."""
        return self._guarded_fields

    def _refuse_guarded(self, names):
        if self.env.su:
            return
        names = set(names) | {
            key[len("default_"):] for key in self.env.context if key.startswith("default_")}
        if blocked := sorted(self._guarded_names() & names):
            raise AccessError(self.env._(
                "These values are set by the workflow only: %s", ", ".join(blocked)))

    @api.model_create_multi
    def create(self, vals_list):
        self._refuse_guarded(name for vals in vals_list for name in vals)
        return super().create(vals_list)

    def write(self, vals):
        self._refuse_guarded(vals)
        return super().write(vals)

    def _require_role(self, *groups):
        """Authority check for a state change, on the real user even under sudo."""
        user = self.env.user
        if not any(user.has_group(group) for group in groups):
            raise AccessError(self.env._("Your role does not allow this step."))
        self.with_user(user).sudo(False).check_access("read")
