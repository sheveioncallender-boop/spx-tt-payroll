"""Employee earnings history from saved payroll calculations, without writes."""
from collections import defaultdict
from datetime import date
from io import BytesIO

import xlsxwriter

from odoo import api, fields, models, _

from .payroll_reporting import AMOUNTS


MONEY_COLUMNS = [
    ('wages', 'Wages'), ('additions', 'Additions'), ('gross', 'Gross Pay'),
    ('paye', 'PAYE'), ('nis', 'Employee NIS'), ('hs', 'Health Surcharge'),
    ('other', 'Other Deductions'), ('loans', 'Loans'), ('deductions', 'Total Deductions'),
    ('net', 'Net Pay'), ('employer_nis', 'Employer NIS'),
    ('employer_other', 'Other Employer Contributions'),
    ('employer', 'Employer Contributions'), ('cost', 'Payroll Cost'),
]


class EarningsHistory(models.TransientModel):
    _inherit = 'spx.tt.payroll.reporting'

    report_kind = fields.Selection(
        selection_add=[('earnings_history', 'Employee Earnings History')],
        ondelete={'earnings_history': 'set default'})

    @api.onchange('report_kind')
    def _onchange_earnings_history_kind(self):
        if self.report_kind == 'earnings_history':
            self.payroll_status = 'completed'

    def _preview_template(self):
        if self.report_kind == 'earnings_history':
            return 'spx_tt_payroll.earnings_history_content'
        return super()._preview_template()

    def _report_data(self):
        data = super()._report_data()
        if self.report_kind != 'earnings_history':
            return data
        employees, months = defaultdict(list), defaultdict(list)
        for row in data['rows']:
            # Group by the employee record, never by a name that can change or collide.
            employees[row['employee_id']].append(row)
            months[row['pay_date'][:7]].append(row)

        def totals(rows):
            return dict({key: self.currency_id.round(sum(row[key] for row in rows))
                         for key in AMOUNTS},
                        calculations=len(rows), employees=len({row['employee_id'] for row in rows}))

        sections = []
        for employee_id, rows in employees.items():
            # The base report orders rows by pay date, run and calculation.
            sections.append(dict(employee_id=employee_id, employee=rows[-1]['employee'],
                                 names=' / '.join(dict.fromkeys(row['employee'] for row in rows)),
                                 departments=' / '.join(dict.fromkeys(row['department'] for row in rows)),
                                 rows=rows, totals=totals(rows)))
        sections.sort(key=lambda section: (section['employee'].casefold(), section['employee_id']))
        for number, section in enumerate(sections, 1):
            # A report-local number distinguishes different people with the same saved name.
            section['number'] = number
            for row in section['rows']:
                row['employee_number'] = number
        data.update(title=_('Employee Earnings History'), employees=sections,
                    history_rows=[row for section in sections for row in section['rows']],
                    months=[dict(month=month, totals=totals(rows))
                            for month, rows in sorted(months.items())])
        return data

    def _xlsx_bytes(self, data):
        if self.report_kind != 'earnings_history':
            return super()._xlsx_bytes(data)
        stream = BytesIO()
        workbook = xlsxwriter.Workbook(stream, {
            'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False})
        title = workbook.add_format({'bold': True, 'font_size': 16, 'font_color': '#23434C'})
        header = workbook.add_format({'bold': True, 'bg_color': '#23434C',
                                      'font_color': '#FFFFFF', 'text_wrap': True})
        pattern = '#,##0' + ('.' + '0' * data['currency'].decimal_places if data['currency'].decimal_places else '')
        money = workbook.add_format({'num_format': pattern + ';[Red](' + pattern + ')'})
        total_money = workbook.add_format({'bold': True, 'top': 1, 'num_format': money.num_format})
        total_text = workbook.add_format({'bold': True, 'top': 1})
        date_format = workbook.add_format({'num_format': 'dd mmm yyyy'})
        hours = workbook.add_format({'num_format': '0.00'})
        wrapped = workbook.add_format({'text_wrap': True, 'valign': 'top'})

        def sheet(name, columns, rows, total=None):
            ws = workbook.add_worksheet(name)
            ws.write(0, 0, data['title'], title)
            ws.write(1, 0, data['company'].name)
            ws.write(2, 0, data['filters'])
            ws.write(3, 0, ('DRAFT INCLUDED — NOT FINAL | ' if data['is_draft'] else '')
                     + 'Generated ' + data['generated_at'])
            ws.write(4, 0, 'Amounts in ' + data['currency'].name
                     + '. Selected pay-date range only; opening balances are not included. Approved does not mean paid.')
            ws.write(5, 0, 'Held/excluded calculations are outside totals. Employee No. identifies a person within this report only.'
                     + (f" REVIEW: {data['mismatch_count']} calculation(s) have a breakdown difference."
                        if data['mismatch_count'] else ''))
            ws.write_row(7, 0, [label for key, label in columns], header)
            ws.set_row(7, 34)
            ws.freeze_panes(8, min(2, len(columns)))
            for col, (key, label) in enumerate(columns):
                ws.set_column(col, col, 17 if key in AMOUNTS or key.endswith('_hours') else 25)
            for index, row in enumerate(rows, 8):
                for col, (key, label) in enumerate(columns):
                    value = row.get(key, '')
                    if key in ('pay_date', 'period_from', 'period_to') and value:
                        ws.write_datetime(index, col, date.fromisoformat(value), date_format)
                    else:
                        fmt = money if key in AMOUNTS else hours if key.endswith('_hours') else wrapped
                        ws.write(index, col, value, fmt)
            if rows:
                ws.autofilter(7, 0, 7 + len(rows), len(columns) - 1)
            if total is not None:
                end = 8 + len(rows)
                ws.write(end, 0, 'REPORT TOTAL', total_text)
                for col, (key, label) in enumerate(columns):
                    if key in AMOUNTS:
                        ws.write_number(end, col, total[key], total_money)
            ws.set_landscape()
            ws.set_paper(1)  # US Letter, matching the PDF.
            ws.fit_to_pages(1, 0)
            ws.repeat_rows(0, 7)
            ws.print_area(0, 0, 8 + len(rows), len(columns) - 1)
            ws.set_footer('&LConfidential&CEmployee Earnings History&RPage &P of &N')

        sheet('Employee Summary', [('number', 'Employee No.'), ('employee', 'Employee'),
              ('names', 'Names Saved on Payroll'), ('departments', 'Departments Saved on Payroll'),
              ('calculations', 'Calculations')] + MONEY_COLUMNS,
              [dict(section, **section['totals']) for section in data['employees']], data['totals'])
        sheet('Earnings History', [('employee_number', 'Employee No.'), ('employee', 'Employee'),
              ('department', 'Department'), ('pay_date', 'Pay Date'), ('run', 'Payroll Run'),
              ('period_from', 'Period Start'), ('period_to', 'Period End'), ('status', 'Payroll Status'),
              ('review', 'Employee Review'), ('frequency', 'Pay Frequency')] + MONEY_COLUMNS
              + [('worked_hours', 'Worked Hours'), ('paid_leave_hours', 'Paid Leave Hours'),
                 ('adjustment_hours', 'Hours Adjustment'), ('payable_hours', 'Payable Hours'),
                 ('regular_run', 'Related Regular Payroll'), ('correction_of', 'Corrects Paid Payroll'),
                 ('determination', 'Statutory Reference'), ('reconciles', 'Breakdown Reconciles')],
              data['history_rows'], data['totals'])
        sheet('Monthly Summary', [('month', 'Pay Month'), ('employees', 'Distinct Employees'),
              ('calculations', 'Calculations')] + MONEY_COLUMNS,
              [dict(month=section['month'], **section['totals']) for section in data['months']], data['totals'])
        sheet('Held and Excluded', [('employee', 'Employee'), ('department', 'Department'),
              ('pay_date', 'Pay Date'), ('run', 'Payroll Run'), ('review', 'Reason Outside Totals')], data['omitted'])
        workbook.close()
        return stream.getvalue()
