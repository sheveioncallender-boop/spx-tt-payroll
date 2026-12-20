"""Synchronize open payroll at operator checkpoints without rewriting signed-off history."""
from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .calculation_security import INTERNAL, LOCKED, WORKFLOW, internal


class PayrollSources(models.Model):
    _inherit = "spx.tt.payroll.run.employee"

    recurring_source = fields.Json(readonly=True, copy=False)

    def _recurring_source(self):
        if self.is_off_cycle:
            return {"items": {}}
        result = {}
        for item in self._eligible_recurring_items():
            values = self._prepare_recurring_item_values(item, 0)
            result[str(item.id)] = values
        return {"items": result}

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for line in lines:
            line.with_context(tt_payroll_internal_write=INTERNAL, tt_payroll_workflow=WORKFLOW).write({
                "recurring_source": line._recurring_source()})
        return lines

    def write(self, vals):
        if "recurring_source" in vals and not internal(self):
            raise UserError(_("Payroll records recurring pay sources automatically."))
        return super().write(vals)

    @staticmethod
    def _matches_values(record, values):
        for name, value in values.items():
            field = record._fields[name]
            if not value and not record[name]:
                continue
            if field.convert_to_cache(record[name], record) != field.convert_to_cache(value, record):
                return False
        return True

    def _sources_changed(self):
        self.ensure_one()
        profile = self._employee_snapshot_values(self.employee_id, self.run_id)
        # These are operator decisions, separate from pay and bank details.
        profile.pop("review_state")
        profile.pop("hold_reason")
        profile_changed = not self._matches_values(self, profile)
        recurring = self._recurring_source()
        if not self.recurring_source:
            # Open pre-upgrade calculations already have their source item IDs.
            saved = {str(row.employee_pay_item_id.id): row for row in self.item_line_ids
                     if row.source == "recurring" and row.employee_pay_item_id}
            recurring_changed = saved.keys() != recurring["items"].keys() or any(
                not self._matches_values(saved[key], {k: v for k, v in vals.items() if k != "base_amount"})
                for key, vals in recurring["items"].items())
        else:
            recurring_changed = recurring != self.recurring_source
        if self.is_off_cycle:
            return profile_changed, recurring_changed, False, recurring
        values, rows = self._attendance_source()
        existing = {row.leave_id.id: row for row in self.time_off_snapshot_ids}
        hours_changed = (not self.attendance_loaded_at or not self._matches_values(self, values)
                         or len(existing) != len(rows)
                         or any(row["leave_id"] not in existing
                                or not self._matches_values(existing[row["leave_id"]], row) for row in rows))
        return profile_changed, recurring_changed, hours_changed, recurring

    def _sync_open_sources(self):
        self.check_access("read")
        if self.env.uid != SUPERUSER_ID and not self.env.user.has_group("spx_tt_payroll.group_tt_payroll_user"):
            raise AccessError(_("Payroll access is required."))
        changed = False
        for visible in self.filtered(lambda line: line.run_state not in LOCKED):
            # Read native HR inputs consistently across clerk and reviewer permissions.
            # The caller can name only readable payroll rows in an active company.
            if visible.company_id not in self.env.companies:
                raise AccessError(_("Select the payroll company first."))
            line = visible.sudo().with_company(visible.company_id)
            profile, recurring, hours, sources = line._sources_changed()
            trusted = line.with_context(tt_payroll_internal_write=INTERNAL, tt_payroll_workflow=WORKFLOW)
            if not (profile or recurring or hours):
                if not line.recurring_source:
                    trusted.write({"recurring_source": sources})
                continue
            line.run_id._assert_open()
            if profile or recurring:
                line.action_refresh_from_employee()
            else:
                line.action_refresh_attendance()
            if hours and line.attendance_review_note:
                trusted.write({"attendance_review_note": False})
            trusted.write({"recurring_source": sources})
            if line.run_state in ("calculated", "under_review"):
                line.run_id._set_state("attendance_review")
            line.run_id._record_change(_("Payroll inputs updated; confirm the employee again"),
                                       {"attendance": bool(hours), "employee_profile": profile,
                                        "recurring_pay": recurring}, line.employee_id.name)
            changed = True
        return changed

    def action_sync_sources(self):
        self.ensure_one()
        return self._sync_open_sources()

    def action_confirm_attendance(self):
        if self._sync_open_sources():
            return {"type": "ir.actions.client", "tag": "reload"}
        return super().action_confirm_attendance()

    def action_mark_reviewed(self):
        if not self.env.su and not self.env.user.has_group("spx_tt_payroll.group_tt_payroll_reviewer"):
            raise AccessError(_("A Payroll Reviewer must review employee calculations."))
        if self._sync_open_sources():
            return {"type": "ir.actions.client", "tag": "reload"}
        return super().action_mark_reviewed()


class PayrollRunSources(models.Model):
    _inherit = "spx.tt.payroll.run"

    def action_sync_sources(self):
        self.check_access("read")
        return self.employee_line_ids._sync_open_sources()

    def action_calculate(self):
        if self.action_sync_sources():
            return {"type": "ir.actions.client", "tag": "reload"}
        return super().action_calculate()

    def action_submit_for_review(self):
        if self.action_sync_sources():
            return {"type": "ir.actions.client", "tag": "reload"}
        return super().action_submit_for_review()

    def action_approve(self):
        if not self.env.user.has_group("spx_tt_payroll.group_tt_payroll_manager"):
            raise UserError(_("Only a Payroll Manager can approve payroll."))
        if self.action_sync_sources():
            return {"type": "ir.actions.client", "tag": "reload"}
        return super().action_approve()
