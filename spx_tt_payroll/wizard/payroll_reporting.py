"""Read-only payroll reporting. Never refresh, calculate or approve a payroll."""
import base64
from io import BytesIO

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
import xlsxwriter

AMOUNTS = ('wages', 'additions', 'gross', 'paye', 'nis', 'hs', 'other', 'loans',
           'deductions', 'net', 'employer_nis', 'employer_other', 'employer', 'cost')
DRAFT_STATES = ('draft', 'attendance_review', 'calculated', 'under_review')
REPORT_FILTERS = ('company_id', 'currency_id', 'date_from', 'date_to', 'previous_from', 'previous_to',
                  'report_kind', 'payroll_status', 'run_ids', 'employee_id', 'department_id',
                  'pay_frequency_id', 'payroll_group_id')


class PayrollReporting(models.TransientModel):
    _name = 'spx.tt.payroll.reporting'
    _description = 'Payroll Register and Summary'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one('res.currency', required=True, default=lambda self: self.env.company.currency_id)
    date_from = fields.Date(string='Pay Date From', required=True,
                            default=lambda self: fields.Date.start_of(fields.Date.context_today(self), 'month'))
    date_to = fields.Date(string='Pay Date To', required=True,
                          default=lambda self: fields.Date.end_of(fields.Date.context_today(self), 'month'))
    report_kind = fields.Selection([('register', 'Payroll Register'), ('summary', 'Payroll Summary')],
                                   required=True, default='register', string='Report')
    payroll_status = fields.Selection([
        ('completed', 'Approved and Paid'), ('approved', 'Approved Only'), ('paid', 'Paid Only'),
        ('draft', 'Draft / In Preparation'), ('all', 'All Active Payrolls (including drafts)')],
        default='completed', required=True, string='Payroll Status')
    run_ids = fields.Many2many('spx.tt.payroll.run', string='Payroll Runs', check_company=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', check_company=True)
    department_id = fields.Many2one('hr.department', string='Department', check_company=True)
    pay_frequency_id = fields.Many2one('spx.tt.pay.frequency', string='Pay Frequency')
    payroll_group_id = fields.Many2one('spx.tt.payroll.group', string='Payroll Group', check_company=True)
    preview_html = fields.Html(readonly=True)
    export_file = fields.Binary(readonly=True, attachment=False)
    export_filename = fields.Char(readonly=True)

    def _compute_display_name(self):
        for wizard in self:
            wizard.display_name = _('Payroll Reports')

    @api.onchange('company_id')
    def _onchange_company(self):
        self.currency_id = self.company_id.currency_id
        self.run_ids = False
        self.employee_id = False
        self.department_id = False
        self.payroll_group_id = False

    @api.onchange(*REPORT_FILTERS)
    def _clear_preview(self):
        self.preview_html = False
        self.export_file = False
        self.export_filename = False

    def write(self, vals):
        # The form omits readonly outputs when saving an onchange. Invalidate
        # them with the filters, even if the next report action finds no data.
        if not vals.keys().isdisjoint((*REPORT_FILTERS, "search_domain", "search_caption")):
            vals = dict(vals, preview_html=False, export_file=False, export_filename=False)
        return super().write(vals)

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for wizard in self:
            if wizard.date_from > wizard.date_to:
                raise ValidationError(_('The ending pay date must be on or after the starting pay date.'))

    def _pay_date_domain(self):
        return [('payment_date', '>=', self.date_from), ('payment_date', '<=', self.date_to)]

    def _report_data(self):
        self.ensure_one()
        self.check_access('read')
        if not self.env.user.has_group('spx_tt_payroll.group_tt_payroll_user'):
            raise AccessError(_('Payroll access is required to view these reports.'))
        if self.company_id not in self.env.companies:
            raise AccessError(_('Select a company you are currently allowed to access.'))
        self._check_dates()
        states = {'completed': ('approved', 'paid'), 'approved': ('approved',), 'paid': ('paid',),
                  'draft': DRAFT_STATES, 'all': (*DRAFT_STATES, 'approved', 'paid')}[self.payroll_status]
        if self.run_ids:
            self.run_ids.check_access('read')
            if any(r.company_id != self.company_id or r.currency_id != self.currency_id for r in self.run_ids):
                raise UserError(_('Selected payrolls must belong to the report company and currency.'))
        domain = [('company_id', '=', self.company_id.id), ('currency_id', '=', self.currency_id.id),
                  ('state', 'in', states)] + self._pay_date_domain()
        if self.run_ids:
            domain.append(('id', 'in', self.run_ids.ids))
        if self.pay_frequency_id:
            domain.append(('pay_frequency_id', '=', self.pay_frequency_id.id))
        if self.payroll_group_id:
            domain.append(('payroll_group_id', '=', self.payroll_group_id.id))
        runs = self.env['spx.tt.payroll.run'].search(domain, order='payment_date, id')
        line_domain = [('run_id', 'in', runs.ids)]
        if self.employee_id:
            line_domain.append(('employee_id', '=', self.employee_id.id))
        if self.department_id:
            line_domain.append(('department_id', '=', self.department_id.id))
        lines = self.env['spx.tt.payroll.run.employee'].search(line_domain + (self.search_domain or []), order='run_id, id')
        if not lines and not self._allow_empty_report():
            raise UserError(_('No employee payroll calculations match these filters. Check the pay dates and payroll status.'))
        round_money = self.currency_id.round
        run_labels = dict(self.env['spx.tt.payroll.run']._fields['state']._description_selection(self.env))
        rows, omitted, groups, departments = [], [], {}, {}
        for line in lines:
            run = line.run_id
            identity = line._payslip_identity()
            row = dict(line_id=line.id, employee_id=line.employee_id.id, employee=identity['employee'],
                       department=identity.get('department') or _('Unassigned'), run_id=run.id,
                       run=run.name, pay_date=fields.Date.to_string(run.payment_date),
                       period_from=fields.Date.to_string(run.date_start), period_to=fields.Date.to_string(run.date_end),
                       status=run._report_status_label(run_labels), is_draft=run.state in DRAFT_STATES,
                       review=line._selection_label('review_state', line.review_state),
                       frequency=identity.get('frequency') or run.pay_frequency_id.name,
                       regular_run=run.regular_run_id.name or '',
                       correction_of=line._report_correction_reference(),
                       determination=line.statutory_direction_id.reference or '',
                       worked_hours=line.actual_worked_hours, paid_leave_hours=line.paid_leave_hours,
                       adjustment_hours=line.attendance_adjustment_hours, payable_hours=line.payable_hours)
            if line.review_state in ('on_hold', 'excluded'):
                omitted.append(row)
                continue
            # Include every saved item, even if hidden on the employee payslip.
            items = line.item_line_ids
            wages = sum(i.amount for i in items if i.category == 'earning' and i.payslip_section == 'wage')
            additions = sum(i.amount for i in items if i.category == 'earning' and i.payslip_section != 'wage')
            loans = sum(i.amount for i in items if i.category == 'deduction' and i.payslip_section == 'loan')
            other = sum(i.amount for i in items if i.category == 'deduction'
                        and i.statutory_code not in ('paye', 'employee_nis', 'health_surcharge')
                        and i.payslip_section != 'loan')
            statutory = {code: sum(i.amount for i in items if i.statutory_code == code)
                         for code in ('paye', 'employee_nis', 'health_surcharge', 'employer_nis')}
            row.update(wages=wages, additions=additions, gross=line.gross_pay,
                       paye=statutory['paye'], nis=statutory['employee_nis'], hs=statutory['health_surcharge'],
                       other=other, loans=loans, deductions=line.total_deductions, net=line.net_pay,
                       employer_nis=statutory['employer_nis'],
                       employer_other=line.employer_contribution_total-statutory['employer_nis'],
                       employer=line.employer_contribution_total, cost=line.gross_pay+line.employer_contribution_total)
            row.update({key: round_money(row[key]) for key in AMOUNTS})
            row['reconciles'] = all(self.currency_id.is_zero(diff) for diff in (
                row['gross']-row['wages']-row['additions'],
                row['deductions']-row['paye']-row['nis']-row['hs']-row['other']-row['loans'],
                row['net']-row['gross']+row['deductions']))
            rows.append(row)
            groups.setdefault(run.id, []).append(row)
            departments.setdefault((line.department_id.id, row['department']), []).append(row)
        rows.sort(key=lambda r: (r['pay_date'], r['run_id'], r['employee'].casefold(), r['line_id']))
        def totals(values):
            return dict({key: round_money(sum(row[key] for row in values)) for key in AMOUNTS},
                        employees=len({row['employee_id'] for row in values}), calculations=len(values))
        sections = [dict(run=run.name, status=run._report_status_label(run_labels), is_draft=run.state in DRAFT_STATES,
                         pay_date=fields.Date.to_string(run.payment_date), period_from=fields.Date.to_string(run.date_start),
                         period_to=fields.Date.to_string(run.date_end), regular_run=run.regular_run_id.name or '',
                         rows=sorted(groups[run.id], key=lambda r: (r['employee'].casefold(), r['line_id'])),
                         totals=totals(groups[run.id])) for run in runs if run.id in groups]
        filters = [f"{self.date_from} to {self.date_to} (pay date)",
                   dict(self._fields['payroll_status']._description_selection(self.env))[self.payroll_status],
                   self.currency_id.name]
        for label, value in ((_('Employee'), self.employee_id.name), (_('Department'), self.department_id.name),
                             (_('Pay frequency'), self.pay_frequency_id.name), (_('Payroll group'), self.payroll_group_id.name)):
            if value:
                filters.append(f'{label}: {value}')
        if self.search_domain:
            filters.append(self.search_caption or _('Filtered calculations'))
        if self.run_ids:
            filters.append(_('Selected payrolls: %s') % ', '.join(self.run_ids.mapped('name')))
        return dict(title=_('Payroll Register') if self.report_kind == 'register' else _('Payroll Summary'),
                    kind=self.report_kind, company=self.company_id, currency=self.currency_id,
                    filters=' | '.join(filters), rows=rows, sections=sections, omitted=omitted,
                    departments=[dict(name=key[1], totals=totals(value)) for key, value in sorted(departments.items(), key=lambda pair: pair[0][1])],
                    statement_lines=self._statement_lines() if self.report_kind == 'summary' else [],
                    totals=totals(rows), is_draft=any(row['is_draft'] for row in rows+omitted),
                    mismatch_count=sum(not row['reconciles'] for row in rows),
                    generated_at=fields.Datetime.context_timestamp(self.with_context(tz='America/Port_of_Spain'),
                                                                  fields.Datetime.now()).strftime('%d %b %Y %I:%M %p %Z'))

    def _statement_lines(self):
        return [
            (_('Gross pay'), 'gross', [(_('Wages'), 'wages'), (_('Additions'), 'additions')]),
            (_('Employee deductions'), 'deductions', [
                (_('PAYE'), 'paye'), (_('Employee NIS'), 'nis'), (_('Health Surcharge'), 'hs'),
                (_('Other deductions'), 'other'), (_('Loans'), 'loans')]),
            (_('Net pay'), 'net', []),
            (_('Employer contributions'), 'employer', [
                (_('Employer NIS'), 'employer_nis'), (_('Other contributions'), 'employer_other')]),
            (_('Total payroll cost'), 'cost', []),
        ]

    def _allow_empty_report(self):
        return False

    def action_preview(self):
        data = self._report_data()
        self.preview_html = self.env['ir.qweb']._render(self._preview_template(), {'report': data})
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    def _preview_template(self):
        return 'spx_tt_payroll.payroll_reporting_content'

    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'current', 'name': _('Payroll Reports')}

    def action_print_pdf(self):
        self._report_data()
        return self.env.ref('spx_tt_payroll.action_report_payroll_register').report_action(self)

    def _xlsx_bytes(self, data):
        stream = BytesIO()
        workbook = xlsxwriter.Workbook(stream, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False})
        heading = workbook.add_format({'bold': True, 'bg_color': '#23434C', 'font_color': '#FFFFFF', 'text_wrap': True})
        title = workbook.add_format({'bold': True, 'font_size': 16, 'font_color': '#23434C'})
        decimals = data['currency'].decimal_places
        pattern = '#,##0' + ('.' + '0' * decimals if decimals else '')
        money_format = pattern + ';[Red](' + pattern + ')'
        number = workbook.add_format({'num_format': money_format})
        total_format = workbook.add_format({'bold': True, 'num_format': money_format, 'top': 1})
        def sheet(name, columns, values, total=None):
            ws = workbook.add_worksheet(name)
            ws.write(0, 0, data['company'].name, title)
            ws.write(1, 0, data['filters'])
            ws.write(2, 0, ('DRAFT INCLUDED — NOT FINAL | ' if data['is_draft'] else '') + 'Generated ' + data['generated_at'])
            ws.write(3, 0, 'Saved payroll figures. Held/excluded employees are outside totals. Amounts in ' + data['currency'].name)
            ws.write_row(5, 0, [label for key, label in columns], heading)
            ws.set_row(5, 34)
            ws.freeze_panes(6, 2)
            for index, (key, label) in enumerate(columns):
                ws.set_column(index, index, 16 if key in AMOUNTS else 24)
            for index, row in enumerate(values, 6):
                for col, (key, label) in enumerate(columns):
                    value = row.get(key, '')
                    ws.write(index, col, value, number if key in AMOUNTS or key.endswith('_hours') else None)
            if values:
                ws.autofilter(5, 0, 5+len(values), len(columns)-1)
            if total is not None:
                end = 6 + len(values)
                ws.write(end, 0, 'TOTAL', total_format)
                for col, (key, label) in enumerate(columns):
                    if key in AMOUNTS:
                        ws.write_number(end, col, total[key], total_format)
            ws.set_landscape()
            ws.fit_to_pages(1, 0)
            ws.repeat_rows(0, 5)
            ws.set_footer('&CTT Payroll | Page &P of &N')
            return ws
        money_columns = [('wages', 'Wages'), ('additions', 'Additions'), ('gross', 'Gross Pay'),
                         ('paye', 'PAYE'), ('nis', 'Employee NIS'), ('hs', 'Health Surcharge'),
                         ('other', 'Other Deductions'), ('loans', 'Loans'), ('deductions', 'Total Deductions'),
                         ('net', 'Net Pay'), ('employer_nis', 'Employer NIS'), ('employer_other', 'Other Employer Contributions'),
                         ('employer', 'Employer Contributions'), ('cost', 'Payroll Cost')]
        if self.report_kind == 'summary':
            statement = workbook.add_worksheet('Statement')
            statement.set_column(0, 0, 44)
            statement.set_column(1, 1, 20)
            statement.write(0, 0, data['title'], title)
            statement.write(1, 0, data['company'].name)
            statement.merge_range(2, 0, 2, 1, data['filters'], workbook.add_format({'text_wrap': True}))
            statement.set_row(2, 42)
            statement.write_row(4, 0, [_('Description'), data['currency'].name], heading)
            statement.outline_settings(True, False, True, False)
            index = 5
            for label, key, children in data['statement_lines']:
                statement.write(index, 0, label, total_format)
                statement.write_number(index, 1, data['totals'][key], total_format)
                index += 1
                for child_label, child_key in children:
                    statement.set_row(index, None, None, {'level': 1})
                    statement.write(index, 0, child_label)
                    statement.write_number(index, 1, data['totals'][child_key], number)
                    index += 1
            if data['is_draft']:
                statement.write(index + 1, 0, _('Includes draft payroll. Figures may change.'))
            if data['mismatch_count']:
                statement.write(index + 2, 0, _('Calculations with a breakdown difference: %s') % data['mismatch_count'])
            statement.freeze_panes(5, 0)
            statement.fit_to_pages(1, 1)
        sheet('Register', [('run', 'Payroll Run'), ('employee', 'Employee'), ('department', 'Department'),
                          ('pay_date', 'Pay Date'), ('period_from', 'Period Start'), ('period_to', 'Period End'),
                          ('status', 'Payroll Status'), ('review', 'Employee Review'), ('frequency', 'Pay Frequency')]
              + money_columns + [('worked_hours', 'Worked Hours'), ('paid_leave_hours', 'Paid Leave Hours'),
                ('adjustment_hours', 'Hours Adjustment'), ('payable_hours', 'Payable Hours'),
                ('regular_run', 'Related Regular Payroll'), ('correction_of', 'Corrects Paid Payroll'),
                ('determination', 'Statutory Reference'), ('reconciles', 'Breakdown Reconciles')], data['rows'], data['totals'])
        sheet('Payroll Summary', [('run', 'Payroll Run'), ('pay_date', 'Pay Date'), ('status', 'Status'),
                                 ('employees', 'Employees'), ('calculations', 'Calculations')] + money_columns,
              [dict(section, **section['totals']) for section in data['sections']], data['totals'])
        sheet('Department Summary', [('name', 'Department'), ('employees', 'Employees'), ('calculations', 'Calculations')]+money_columns,
              [dict(name=group['name'], **group['totals']) for group in data['departments']], data['totals'])
        sheet('Held and Excluded', [('run', 'Payroll Run'), ('employee', 'Employee'), ('department', 'Department'),
                                    ('pay_date', 'Pay Date'), ('review', 'Reason Outside Totals')], data['omitted'])
        workbook.close()
        return stream.getvalue()

    def _export_prefix(self):
        return 'TT_Payroll_Employee_Earnings_History' if self.report_kind == 'earnings_history' else 'TT_Payroll'

    def action_export_xlsx(self):
        data = self._report_data()
        self.write({'export_file': base64.b64encode(self._xlsx_bytes(data)),
                    'export_filename': f'{self._export_prefix()}_{self.date_from}_{self.date_to}.xlsx'})
        return {'type': 'ir.actions.act_url', 'target': 'self',
                'url': f'/web/content?model={self._name}&id={self.id}&field=export_file&filename_field=export_filename&download=true'}


class PayrollReportValues(models.AbstractModel):
    _name = 'report.spx_tt_payroll.report_payroll_register'
    _description = 'Payroll Register PDF Values'

    @api.model
    def _get_report_values(self, docids, data=None):
        wizard = self.env['spx.tt.payroll.reporting'].browse(docids).exists()
        wizard.ensure_one()
        report = wizard._report_data()
        return {'doc_ids': wizard.ids, 'doc_model': wizard._name, 'docs': wizard, 'report': report}


class PayrollRunReporting(models.Model):
    _inherit = 'spx.tt.payroll.run'

    def _report_status_label(self, labels):
        return labels[self.state]

    def action_open_reports(self):
        self.check_access('read')
        if not self or len(self.company_id) != 1 or len(self.currency_id) != 1:
            raise UserError(_('Select payrolls from one company and one currency.'))
        wizard = self.env['spx.tt.payroll.reporting'].create({
            'company_id': self.company_id.id, 'currency_id': self.currency_id.id,
            'date_from': min(self.mapped('payment_date')), 'date_to': max(self.mapped('payment_date')),
            'run_ids': [(6, 0, self.ids)],
            'payroll_status': 'all' if any(run.state in DRAFT_STATES for run in self) else 'completed'})
        return wizard._workspace_action()


class PayrollReportEmployee(models.Model):
    _inherit = 'spx.tt.payroll.run.employee'

    def _report_correction_reference(self):
        return self.statutory_direction_id.correction_of_id.run_id.name or ''
