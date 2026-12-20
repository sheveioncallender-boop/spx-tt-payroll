"""Payment-date reconciliation, not a filing or a recalculation of deductions.

NIS figures here are amounts on payments, NOT NI184 contribution-week allocation.
TD4 classification, employment/HS weeks and legacy opening balances require a
separate verified annual return. Never infer these from amounts or live HR data.
"""
from collections import defaultdict
from datetime import date
from io import BytesIO

import xlsxwriter

from odoo import api, fields, models, _
from odoo.exceptions import UserError

KINDS = ('statutory', 'annual')
MONEY = ('gross', 'taxable', 'excluded', 'paye', 'hs', 'ird_total', 'nis', 'employer_nis')
COLUMNS = [('gross', 'Gross Pay'), ('taxable', 'PAYE Taxable Earnings'),
           ('excluded', 'Excluded from PAYE'), ('paye', 'PAYE'), ('hs', 'Health Surcharge'),
           ('ird_total', 'PAYE + Health Surcharge'), ('nis', 'Employee NIS'),
           ('employer_nis', 'Employer NIS')]


class StatutoryReporting(models.TransientModel):
    _inherit = 'spx.tt.payroll.reporting'

    report_kind = fields.Selection(selection_add=[
        ('statutory', 'PAYE & Health Surcharge Reconciliation'),
        ('annual', 'Annual Statutory Reconciliation')],
        ondelete={'statutory': 'set default', 'annual': 'set default'})

    @api.onchange('report_kind')
    def _onchange_statutory_kind(self):
        if self.report_kind in KINDS:
            self.payroll_status = 'paid'
        if self.report_kind == 'annual' and self.date_from:
            self.date_from = date(self.date_from.year, 1, 1)
            self.date_to = date(self.date_from.year, 12, 31)

    def _preview_template(self):
        if self.report_kind in KINDS:
            return 'spx_tt_payroll.statutory_reporting_content'
        return super()._preview_template()

    def _allow_empty_report(self):
        return self.report_kind == 'annual' or super()._allow_empty_report()

    def _report_data(self):
        if self.report_kind not in KINDS:
            return super()._report_data()
        self.ensure_one()
        self.check_access('read')
        if self.payroll_status not in ('paid', 'approved', 'completed'):
            raise UserError(_('Use Paid Only, Approved Only or Approved and Paid for statutory reconciliation. Draft figures remain available in the Payroll Register.'))
        if self.report_kind == 'annual' and (
                self.date_from != date(self.date_from.year, 1, 1)
                or self.date_to != date(self.date_from.year, 12, 31)):
            raise UserError(_('For annual reconciliation, select 1 January to 31 December of the same year.'))
        data = super()._report_data()
        data['title'] = (_('Annual Statutory Reconciliation') if self.report_kind == 'annual'
                         else _('PAYE & Health Surcharge Reconciliation'))
        # TTD filing preparation must never silently mix or convert currencies.
        if self.currency_id.name != 'TTD':
            raise UserError(_('Select TTD for Trinidad and Tobago statutory reconciliation. No exchange-rate conversion is performed.'))
        checks = []
        def issue(code, employee, payroll, message):
            checks.append(dict(code=code, employee=employee, run=payroll, message=message))
        if not data['rows']:
            issue('no_payments', '', '', _('No payable calculations match this scope. A zero report total does not establish that no annual income was paid; check opening balances and the selected payroll status.'))
        month_groups, employee_groups = defaultdict(list), defaultdict(list)
        lines = {line.id: line for line in self.env['spx.tt.payroll.run.employee'].browse(
            [row['line_id'] for row in data['rows']])}
        for row in data['rows']:
            line = lines[row['line_id']]
            identity = line.locked_identity or {}
            row['bir'] = identity.get('bir', '')
            row['nis_number'] = identity.get('nis', '')
            row['identity_source'] = (_('Saved at approval') if identity.get('statutory_identity_version')
                                      else _('Not saved on this historical payroll'))
            if not identity.get('statutory_identity_version'):
                issue('historical_identity', row['employee'], row['run'],
                      _('BIR/NIS identifiers were not saved at approval. Verify against the original records; current employee details have not been substituted.'))
            else:
                if not row['bir']:
                    issue('missing_bir', row['employee'], row['run'], _('The saved BIR number is missing.'))
                elif (len(row['bir']) not in (7, 10) or not row['bir'].isascii()
                      or not row['bir'].isdigit() or len(set(row['bir'])) == 1):
                    issue('bir_format', row['employee'], row['run'], _('Check the saved BIR number format against the original registration.'))
                if not row['nis_number']:
                    issue('missing_nis', row['employee'], row['run'], _('The saved NIS number is missing.'))
                elif (len(row['nis_number']) != 9 or not row['nis_number'].isascii() or not row['nis_number'].isdigit()):
                    issue('nis_format', row['employee'], row['run'], _('Check the saved NIS number format against the original registration.'))
            earnings = line.item_line_ids.filtered(lambda item: item.category == 'earning')
            row['taxable'] = self.currency_id.round(sum(item.amount for item in earnings if not item.exclude_from_paye))
            row['excluded'] = self.currency_id.round(sum(item.amount for item in earnings if item.exclude_from_paye))
            row['ird_total'] = self.currency_id.round(row['paye'] + row['hs'])
            row['month'] = row['pay_date'][:7]
            row['paid'] = line.run_id.state == 'paid'
            row['payment_status'] = line.run_id._report_status_label({'paid': _('Paid'), 'approved': _('Approved — unpaid')})
            if not row['reconciles']:
                issue('breakdown', row['employee'], row['run'], _('Saved earnings and deductions do not reconcile with payroll totals.'))
            if not self.currency_id.is_zero(row['excluded']):
                issue('paye_exclusion', row['employee'], row['run'],
                      _('PAYE-excluded earnings need annual return classification. Exclusion alone does not establish an approved TD4 non-taxed benefit.'))
            if any(row[key] < 0 for key in ('paye', 'hs', 'nis', 'employer_nis')):
                issue('correction', row['employee'], row['run'],
                      _('Negative statutory amounts are included as saved. Review the correction reference and the affected filing period.'))
            month_groups[(row['month'], row['paid'])].append(row)
            employee_groups[(row['employee_id'], row['paid'])].append(row)

        def totals(rows):
            return dict({key: self.currency_id.round(sum(row[key] for row in rows)) for key in MONEY},
                        employees=len({row['employee_id'] for row in rows}), calculations=len(rows))

        employees = []
        identity_groups = defaultdict(list)
        for row in data['rows']:
            identity_groups[row['employee_id']].append(row)
        for rows in identity_groups.values():
            if len({(r['bir'], r['nis_number']) for r in rows}) > 1:
                issue('identity_changed', rows[-1]['employee'], '',
                      _('Saved statutory identifiers differ between payments. Check the detailed rows before preparing a return.'))
        for (employee_id, paid), rows in employee_groups.items():
            employees.append(dict(employee_id=employee_id, employee=rows[-1]['employee'],
                bir=' / '.join(sorted({r['bir'] for r in rows if r['bir']})),
                nis_number=' / '.join(sorted({r['nis_number'] for r in rows if r['nis_number']})),
                payment_status=rows[0]['payment_status'], paid=paid, **totals(rows)))
        data.update(
            statutory_employees=sorted(employees, key=lambda r: (r['employee'].casefold(), not r['paid'], r['employee_id'])),
            statutory_months=[dict(month=key[0], payment_status=rows[0]['payment_status'],
                                   paid=key[1], **totals(rows))
                              for key, rows in sorted(month_groups.items())],
            statutory_totals=totals(data['rows']),
            paid_totals=totals([r for r in data['rows'] if r['paid']]),
            unpaid_totals=totals([r for r in data['rows'] if not r['paid']]),
            statutory_checks=checks, opening_balances=[],
            partial_scope=bool(self.search_domain or self.run_ids or self.employee_id or self.department_id
                               or self.pay_frequency_id or self.payroll_group_id))
        if self.report_kind == 'annual':
            # These are live migration balances, not approved payment records.
            # Show company-wide so employees with only pre-Odoo pay aren't lost.
            profiles = self.env['spx.tt.employee.statutory.profile'].with_context(active_test=False).search([
                ('company_id', '=', self.company_id.id), ('opening_ytd_year', '=', self.date_from.year)])
            for profile in profiles:
                values = dict(gross=profile.opening_gross, taxable=profile.opening_taxable_earnings,
                              paye=profile.opening_paye, hs=profile.opening_health_surcharge,
                              nis=profile.opening_employee_nis)
                if not any(values.values()) and not profile.opening_period_count:
                    continue
                data['opening_balances'].append(dict(employee=profile.employee_id.name,
                    through=fields.Date.to_string(profile.opening_ytd_date) or '', **values))
                issue('opening_balance', profile.employee_id.name, '',
                      _('Opening balances exist outside this report total. Reconcile the original payroll, date cutoff and any overlap before preparing the full annual return.'))
        return data

    def _xlsx_bytes(self, data):
        if self.report_kind not in KINDS:
            return super()._xlsx_bytes(data)
        output = BytesIO()
        book = xlsxwriter.Workbook(output, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False})
        title = book.add_format({'bold': True, 'font_size': 15, 'font_color': '#23434C'})
        heading = book.add_format({'bold': True, 'bg_color': '#23434C', 'font_color': 'white', 'text_wrap': True})
        money = book.add_format({'num_format': '#,##0.00;[Red](#,##0.00)'})
        wrap = book.add_format({'text_wrap': True, 'valign': 'top'})
        total_format = book.add_format({'bold': True, 'num_format': '#,##0.00;[Red](#,##0.00)', 'top': 1})
        def sheet(name, columns, rows, total=None):
            ws = book.add_worksheet(name)
            ws.write(0, 0, data['company'].name + ' — ' + data['title'], title)
            ws.write(1, 0, data['filters'])
            ws.write(2, 0, 'Reconciliation only — not a TD4, NI184, filing or proof of remittance. Amounts in TTD.')
            ws.write(3, 0, 'Paid and approved-unpaid payrolls are separate. Opening balances are outside totals. Generated '+data['generated_at'])
            ws.write(4, 0, 'FILTERED SCOPE — not a company-wide return.' if data['partial_scope'] else 'Scope: selected company and currency; see dates and payroll status above.')
            ws.write_row(6, 0, [label for key, label in columns], heading)
            ws.set_row(6, 32)
            ws.freeze_panes(7, 1)
            for col, (key, label) in enumerate(columns):
                ws.set_column(col, col, 75 if key == 'message' else 19 if key in MONEY else 28)
            for index, row in enumerate(rows, 7):
                for col, (key, label) in enumerate(columns):
                    ws.write(index, col, row.get(key, ''), money if key in MONEY else wrap)
            if rows:
                ws.autofilter(6, 0, 6+len(rows), len(columns)-1)
            if total is not None:
                ws.write(7+len(rows), 0, 'SELECTED TOTAL', total_format)
                for col, (key, label) in enumerate(columns):
                    if key in MONEY:
                        ws.write_number(7+len(rows), col, total[key], total_format)
            ws.set_landscape()
            ws.fit_to_pages(1, 0)
            ws.repeat_rows(0, 6)
            ws.set_footer('&CTT Payroll | Page &P of &N')
        sheet('Employee Totals', [('employee', 'Employee'), ('bir', 'Saved BIR Number'),
              ('nis_number', 'Saved NIS Number'), ('payment_status', 'Payment Status'), ('calculations', 'Calculations')]+COLUMNS,
              data['statutory_employees'], data['statutory_totals'])
        sheet('Monthly Totals', [('month', 'Pay Month'), ('payment_status', 'Payment Status'),
              ('employees', 'Employees'), ('calculations', 'Calculations')]+COLUMNS,
              data['statutory_months'], data['statutory_totals'])
        sheet('Payroll Detail', [('employee', 'Employee'), ('bir', 'Saved BIR Number'), ('nis_number', 'Saved NIS Number'),
              ('identity_source', 'Identifier Source'), ('run', 'Payroll'), ('pay_date', 'Pay Date'),
              ('period_from', 'Period Start'), ('period_to', 'Period End'), ('payment_status', 'Payment Status')]+COLUMNS+
              [('regular_run', 'Related Regular Payroll'), ('correction_of', 'Corrects Payroll'),
               ('determination', 'Statutory Reference')], data['rows'], data['statutory_totals'])
        sheet('Checks', [('employee', 'Employee'), ('run', 'Payroll'), ('message', 'Check Before Filing')], data['statutory_checks'])
        sheet('Opening Balances', [('employee', 'Employee — company-wide'), ('through', 'Balances Through'),
              ('gross', 'Opening Gross'), ('taxable', 'Opening Taxable'), ('paye', 'Opening PAYE'),
              ('hs', 'Opening Health Surcharge'), ('nis', 'Opening Employee NIS')], data['opening_balances'])
        sheet('Held and Excluded', [('employee', 'Employee'), ('run', 'Payroll'), ('pay_date', 'Pay Date'),
                                  ('review', 'Reason Outside Totals')], data['omitted'])
        book.close()
        return output.getvalue()
