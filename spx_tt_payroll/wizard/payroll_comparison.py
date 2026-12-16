"""Compare two pay-date ranges using the same saved rows as the payroll register."""
from collections import defaultdict
from datetime import timedelta
from io import BytesIO

import xlsxwriter
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

from .earnings_history import MONEY_COLUMNS
from .payroll_reporting import AMOUNTS


class PayrollComparison(models.TransientModel):
    _inherit = 'spx.tt.payroll.reporting'

    report_kind = fields.Selection(selection_add=[('comparison', 'Payroll Comparison')],
                                   ondelete={'comparison': 'set default'})
    previous_from = fields.Date(string='Previous Pay Date From')
    previous_to = fields.Date(string='Previous Pay Date To')

    @api.onchange('report_kind')
    def _onchange_comparison_kind(self):
        if self.report_kind != 'comparison':
            return
        self.payroll_status = 'completed'
        if self.date_from and self.date_to and not (self.previous_from or self.previous_to):
            self.previous_to = self.date_from - timedelta(days=1)
            if (self.date_from.day == 1 and
                    self.date_to == fields.Date.end_of(self.date_from, 'month')):
                self.previous_from = fields.Date.start_of(self.previous_to, 'month')
            else:
                self.previous_from = self.previous_to - (self.date_to - self.date_from)

    @api.onchange('previous_from', 'previous_to')
    def _clear_comparison_preview(self):
        self._clear_preview()

    @api.constrains('previous_from', 'previous_to', 'date_from', 'date_to', 'report_kind')
    def _check_comparison_dates(self):
        for wizard in self.filtered(lambda record: record.report_kind == 'comparison'):
            if not (wizard.previous_from and wizard.previous_to):
                raise ValidationError(_('Enter both previous pay dates for Payroll Comparison.'))
            if wizard.previous_from > wizard.previous_to or wizard.previous_to >= wizard.date_from:
                raise ValidationError(_('The previous range must end on or after its start and before the current range.'))

    def _pay_date_domain(self):
        current = super()._pay_date_domain()
        if self.report_kind != 'comparison':
            return current
        self._check_comparison_dates()
        return ['|', '&', ('payment_date', '>=', self.previous_from),
                ('payment_date', '<=', self.previous_to), '&', *current]

    def _preview_template(self):
        if self.report_kind == 'comparison':
            return 'spx_tt_payroll.payroll_comparison_content'
        return super()._preview_template()

    def _export_prefix(self):
        if self.report_kind == 'comparison':
            return f'TT_Payroll_Comparison_{self.previous_from}_{self.previous_to}_vs'
        return super()._export_prefix()

    def _report_data(self):
        data = super()._report_data()
        if self.report_kind != 'comparison':
            return data

        cutoff = fields.Date.to_string(self.date_from)
        rounding = self.currency_id.round
        totals = [{key: 0.0 for key in AMOUNTS} for _ in range(2)]
        by_employee = defaultdict(lambda: [[], []])
        counts = [0, 0]
        for row in data['rows']:
            side = int(row['pay_date'] >= cutoff)
            by_employee[row['employee_id']][side].append(row)
            counts[side] += 1
            for key in AMOUNTS:
                totals[side][key] += row[key]

        def compare(previous, current):
            previous, current = rounding(previous), rounding(current)
            change = rounding(current - previous)
            return dict(previous=previous, current=current, change=change,
                        rate=change / abs(previous) if previous else None)

        employees = []
        headcount = [0, 0]
        for employee_id, periods in by_employee.items():
            previous, current = periods
            latest = (current or previous)[-1]
            figures = {key: compare(sum(row[key] for row in previous),
                                    sum(row[key] for row in current)) for key in AMOUNTS}
            presence = _('Both periods') if previous and current else (
                _('Current only') if current else _('Previous only'))
            employees.append(dict(employee_id=employee_id, name=latest['employee'],
                                  department=latest['department'], presence=presence, figures=figures))
            headcount[0] += bool(previous)
            headcount[1] += bool(current)
        employees.sort(key=lambda employee: (employee['name'].casefold(), employee['employee_id']))
        for number, employee in enumerate(employees, 1):
            employee['number'] = number

        for row in data['omitted']:
            row['period'] = _('Current') if row['pay_date'] >= cutoff else _('Previous')
        summary = [dict(key=key, label=label, **compare(totals[0][key], totals[1][key]))
                   for key, label in MONEY_COLUMNS]
        data.update(title=_('Payroll Comparison'), comparison=summary, employees=employees,
                    headcount=headcount, counts=counts,
                    filters=f'Previous: {self.previous_from} to {self.previous_to} | Current: {data["filters"]}')
        return data

    def _xlsx_bytes(self, data):
        if self.report_kind != 'comparison':
            return super()._xlsx_bytes(data)
        stream = BytesIO()
        book = xlsxwriter.Workbook(stream, {'in_memory': True, 'strings_to_formulas': False,
                                            'strings_to_urls': False})
        head = book.add_format({'bold': True, 'bg_color': '#23434C', 'font_color': '#FFFFFF'})
        bold = book.add_format({'bold': True, 'font_size': 14})
        decimals = data['currency'].decimal_places
        pattern = '#,##0' + ('.' + '0' * decimals if decimals else '')
        money = book.add_format({'num_format': pattern + ';[Red](' + pattern + ')'})
        percent = book.add_format({'num_format': '0.0%;[Red](0.0%)'})
        note = 'Change = current minus previous. % change uses the absolute previous amount and is blank when it is zero.'
        def sheet(name, columns, widths):
            ws = book.add_worksheet(name)
            ws.write(0, 0, data['title'] + ' | ' + data['company'].name, bold)
            ws.write(1, 0, data['filters'])
            ws.write(2, 0, ('DRAFT INCLUDED | ' if data['is_draft'] else '') +
                     data['currency'].name + ' | ' + data['generated_at'])
            ws.write(3, 0, note)
            ws.write(4, 0, _('Held/excluded calculations: %s. Calculations with breakdown differences: %s.')
                     % (len(data['omitted']), data['mismatch_count']))
            ws.write_row(6, 0, columns, head)
            for col, width in enumerate(widths):
                ws.set_column(col, col, width)
            ws.freeze_panes(7, 1)
            ws.set_landscape()
            ws.fit_to_pages(1, 0)
            ws.repeat_rows(6, 6)
            return ws

        labels = ['Previous', 'Current', 'Change', '% Change']
        def write_figures(ws, row, col, figures, amount_format=money):
            ws.write_row(row, col, [figures[k] for k in ('previous', 'current', 'change')], amount_format)
            ws.write(row, col + 3, figures['rate'], percent)

        summary = sheet('Period Summary', ['Measure', *labels], [32, 22, 22, 22, 18])
        for row, item in enumerate(data['comparison'], 7):
            summary.write(row, 0, item['label'])
            write_figures(summary, row, 1, item)
        for offset, (label, pair) in enumerate([('Employees', data['headcount']),
                                                 ('Calculations', data['counts'])]):
            row = 7 + len(data['comparison']) + offset
            summary.write_row(row, 0, [label, *pair, pair[1] - pair[0]])
            summary.write(row, 4, (pair[1] - pair[0]) / pair[0] if pair[0] else None, percent)

        detail = sheet('Employee Comparison', ['No.', 'Employee', 'Department', 'Included in', 'Measure', *labels],
                       [8, 30, 24, 18, 30, 19, 19, 19, 16])
        row = 7
        for employee in data['employees']:
            for key, label in MONEY_COLUMNS:
                detail.write_row(row, 0, [employee['number'], employee['name'], employee['department'],
                                          employee['presence'], label])
                write_figures(detail, row, 5, employee['figures'][key])
                row += 1
        detail.autofilter(6, 0, max(6, row - 1), 8)
        omitted = sheet('Held and Excluded', ['Period', 'Pay Date', 'Payroll Run', 'Employee', 'Reason'],
                        [17, 18, 26, 30, 22])
        date_format = book.add_format({'num_format': 'dd mmm yyyy'})
        for row, item in enumerate(data['omitted'], 7):
            omitted.write(row, 0, item['period'])
            omitted.write_datetime(row, 1, fields.Date.to_date(item['pay_date']), date_format)
            omitted.write_row(row, 2, [item['run'], item['employee'], item['review']])
        omitted.autofilter(6, 0, 6 + len(data['omitted']), 4)
        book.close()
        return stream.getvalue()
