"""Interactive report entry points. Exports use the exact displayed wizard."""
from dateutil.relativedelta import relativedelta
from lxml import html
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import format_date
from .payroll_reporting import REPORT_FILTERS


class PayrollReportWorkspace(models.TransientModel):
    _inherit = "spx.tt.payroll.reporting"

    search_domain = fields.Json(copy=False)
    search_caption = fields.Char(copy=False)
    # The last displayed immutable wizard for each report in this workspace.
    report_scopes = fields.Json(copy=False)

    workspace_date_from = fields.Date(copy=False)
    workspace_date_to = fields.Date(copy=False)

    def write(self, vals):
        # A custom period is an explicit change of the workspace reporting period.
        if {"date_from", "date_to"}.intersection(vals):
            for wizard in self:
                values = dict(vals, report_scopes=False,
                              workspace_date_from=vals.get("date_from", wizard.date_from),
                              workspace_date_to=vals.get("date_to", wizard.date_to))
                super(PayrollReportWorkspace, wizard).write(values)
            return True
        return super().write(vals)

    @api.constrains("search_domain")
    def _check_search_domain(self):
        line_model = self.env["spx.tt.payroll.run.employee"]
        for wizard in self:
            domain = fields.Domain(wizard.search_domain or [])
            for condition in domain.iter_conditions():
                field = line_model._fields.get(condition.field_expr)
                if not field or field.type in ("binary", "html", "one2many", "many2many") or condition.operator not in (
                    "=", "!=", ">", ">=", "<", "<=", "in", "not in", "like", "not like", "ilike",
                    "not ilike", "=like", "=ilike", "child_of", "parent_of",
                ):
                    raise ValidationError(_("Choose a searchable payroll calculation field for this filter."))
            domain.validate(line_model)

    @api.model
    def workspace_start(self, wizard_id=False):
        if not self.env.user.has_group("spx_tt_payroll.group_tt_payroll_user"):
            raise AccessError(_("Payroll access is required."))
        wizard = self.browse(wizard_id).exists() if wizard_id else self.browse()
        if wizard:
            wizard.check_access("read")
            if wizard.company_id not in self.env.companies:
                raise AccessError(_("Select an allowed payroll company."))
        else:
            company = self.env.company
            today = fields.Date.context_today(self)
            last = self.env["spx.tt.payroll.run"].search([
                ("company_id", "=", company.id), ("currency_id", "=", company.currency_id.id),
                ("state", "in", ["approved", "paid"]), ("payment_date", "<=", today),
                ("employee_line_ids", "!=", False),
            ], order="payment_date desc, id desc", limit=1)
            day = last.payment_date or today
            wizard = self.create({"report_kind": "summary", "company_id": company.id,
                                  "currency_id": company.currency_id.id,
                                  "date_from": fields.Date.start_of(day, "month"),
                                  "date_to": fields.Date.end_of(day, "month")})
        return {"id": wizard.id, "search_view_id": self.env.ref("spx_tt_payroll.view_tt_report_search").id}

    def workspace_render(self, domain, caption="", kind=False, period=False):
        self.ensure_one()
        self.check_access("read")
        if self.company_id not in self.env.companies or not self.env.user.has_group("spx_tt_payroll.group_tt_payroll_user"):
            raise AccessError(_("Payroll access to this company is required."))
        kinds = dict(self._fields["report_kind"]._description_selection(self.env))
        if kind and kind not in kinds:
            raise UserError(_("Choose a payroll report."))
        history = dict(self.report_scopes or {})
        history[self.report_kind] = self.id
        source = self
        if kind and kind in history:
            previous = self.browse(history[kind]).exists()
            if previous:
                previous.check_access("read")
                if previous.company_id == self.company_id and previous.report_kind == kind:
                    source = previous
                    kind = False
        values = source._convert_to_write({name: source[name] for name in REPORT_FILTERS})
        values["report_scopes"] = history
        values.update(search_domain=domain or [], search_caption=caption if domain else False)
        if kind:
            values["report_kind"] = kind
        selected = values["report_kind"]
        start = self.workspace_date_from or self.date_from
        end = self.workspace_date_to or self.date_to
        if kind:
            # Annual statutory and NI184 have their own display periods. Other
            # reports still start from the operator's chosen period.
            values.update(date_from=start, date_to=end)
        if period:
            today = fields.Date.context_today(self)
            if period in ("this_month", "last_month"):
                anchor = today - relativedelta(months=int(period == "last_month"))
                unit = "month"
            elif period in ("this_year", "last_year"):
                anchor = today - relativedelta(years=int(period == "last_year"))
                unit = "year"
            else:
                raise UserError(_("Choose a report period."))
            start, end = fields.Date.start_of(anchor, unit), fields.Date.end_of(anchor, unit)
            values.update(date_from=start, date_to=end, report_scopes=False)
        values.update(workspace_date_from=start, workspace_date_to=end)
        if kind or period:
            proposed = self.new(values)
            if selected == "comparison":
                if period or self.report_kind != selected:
                    proposed.previous_from = proposed.previous_to = False
                proposed._onchange_comparison_kind()
            elif selected in ("statutory", "annual"):
                proposed._onchange_statutory_kind()
            elif selected == "nis":
                proposed._onchange_nis_kind()
            for name in ("date_from", "date_to", "previous_from", "previous_to", "payroll_status"):
                # Changing a date preset preserves an explicitly selected status.
                if name != "payroll_status" or kind:
                    values[name] = proposed[name]
        # A displayed report keeps its own filter snapshot, including during rapid searches.
        wizard = self.create(values)
        status = dict(self._fields["payroll_status"]._description_selection(self.env))[wizard.payroll_status]
        payload = {"id": wizard.id, "kind": wizard.report_kind, "title": kinds[wizard.report_kind],
                   "kinds": list(kinds.items()), "period": "%s – %s" % (
                       format_date(self.env, wizard.date_from), format_date(self.env, wizard.date_to)),
                   "company": wizard.company_id.display_name, "currency": wizard.currency_id.name,
                   "status": status, "runs": ", ".join(wizard.run_ids.mapped("name")), "html": "", "message": ""}
        try:
            report = wizard._report_data()
        except AccessError:
            raise
        except UserError as error:
            payload["message"] = str(error)
            return payload
        template = {"summary": "spx_tt_payroll.workspace_summary", "register": "spx_tt_payroll.workspace_register"}.get(
            wizard.report_kind, wizard._preview_template())
        rendered = self.env["ir.qweb"]._render(template, {"report": report})
        # PDF templates have their own print styles. Screen tables use the active Odoo theme.
        fragment = html.fragment_fromstring(str(rendered), create_parent="div")
        for style in fragment.xpath(".//style"):
            style.drop_tree()
        for element in fragment.xpath(".//*[@style]"):
            del element.attrib["style"]
        payload["html"] = html.tostring(fragment, encoding="unicode")
        return payload

    def action_workspace_filters(self):
        self.ensure_one()
        self.check_access("read")
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id,
                "name": _("Report options"), "target": "new", "view_mode": "form",
                "views": [(self.env.ref("spx_tt_payroll.view_tt_report_options").id, "form")]}

    def _workspace_action(self):
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id("spx_tt_payroll.action_tt_report_workspace")
        action.update(params={"wizard_id": self.id}, res_id=self.id)
        return action


class PayrollDashboardReporting(models.TransientModel):
    _inherit = "spx.tt.payroll.dashboard"

    def action_report_register(self):
        return self._require_current_run().action_open_reports()

    def action_report_summary(self):
        self.ensure_one()
        if not self.payroll_run_id:
            return self.env["ir.actions.actions"]._for_xml_id("spx_tt_payroll.action_tt_report_workspace")
        action = self.payroll_run_id.action_open_reports()
        self.env["spx.tt.payroll.reporting"].browse(action["res_id"]).report_kind = "summary"
        return action
