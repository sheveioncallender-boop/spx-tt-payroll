"""Read-only reconciliation of the attendance snapshot to saved payroll items."""
from datetime import date
from io import BytesIO

import xlsxwriter

from odoo import fields, models, _


IDENTITY = [('employee', 'Employee'), ('department', 'Department'), ('run', 'Payroll Run'),
            ('pay_date', 'Pay Date'), ('period_from', 'Period Start'), ('period_to', 'Period End'),
            ('frequency', 'Frequency'), ('status', 'Payroll Status'), ('review', 'Employee Review')]
HOURS = [('scheduled_hours', 'Expected Hours'), ('worked_hours', 'Clocked Hours'),
         ('regular_hours', 'Regular Worked Hours'), ('paid_leave_hours', 'Paid Leave Hours'),
         ('unpaid_leave_hours', 'Unpaid Leave Hours'), ('public_holiday_hours', 'Public Holiday Hours'),
         ('adjustment_hours', 'Adjustment Hours'), ('payable_hours', 'Payable Regular Hours'),
         ('overtime_hours', 'Approved Overtime Hours'), ('pending_overtime_hours', 'Pending Overtime Hours'),
         ('missing_hours', 'Missing Hours'), ('pending_time_off_hours', 'Pending Leave Hours'),
         ('overlap_hours', 'Leave Overlap Hours'), ('hours_difference', 'Payable Hours Difference')]
PAY = [('base_pay', 'Regular Pay'), ('overtime_pay', 'Attendance Overtime Pay'),
       ('other_earnings', 'Other Earnings'), ('gross', 'Gross Pay'), ('deductions', 'Deductions'),
       ('net', 'Net Pay')]
CHECKS = [('base_difference', 'Regular Pay Difference'), ('ot_difference', 'Overtime Pay Difference'),
          ('gross_difference', 'Gross Pay Difference')]
TOTAL_FIELDS = [key for key, _label in HOURS + PAY if key != 'hours_difference']


class AttendanceReconciliation(models.TransientModel):
    _inherit = 'spx.tt.payroll.reporting'

    report_kind = fields.Selection(selection_add=[('attendance_pay', 'Attendance-to-Pay Reconciliation')],
                                   ondelete={'attendance_pay': 'set default'})

    def _preview_template(self):
        if self.report_kind == 'attendance_pay':
            return 'spx_tt_payroll.attendance_reconciliation_content'
        return super()._preview_template()

    def _export_prefix(self):
        if self.report_kind == 'attendance_pay':
            return 'TT_Payroll_Attendance_to_Pay'
        return super()._export_prefix()

    def _attendance_row(self, line, row, overtime_item):
        earnings = line.item_line_ids.filtered(lambda item: item.category == 'earning')
        base = earnings.filtered(lambda item: item.source in ('basic', 'salary'))
        overtime = earnings.filtered(lambda item: item.source == 'attendance' and item.pay_item_id == overtime_item)
        money = self.currency_id.round
        row.update({key: line[key] for key in ('scheduled_hours', 'regular_hours', 'unpaid_leave_hours',
                    'public_holiday_hours', 'overtime_hours', 'pending_overtime_hours', 'missing_hours',
                    'pending_time_off_hours')})
        row.update(overlap_hours=line.time_off_attendance_overlap_hours,
                   incomplete=line.incomplete_attendance_count,
                   confirmed=_('Yes') if line.attendance_confirmed else _('No'),
                   base_pay=money(sum(base.mapped('amount'))),
                   overtime_pay=money(sum(overtime.mapped('amount'))),
                   other_earnings=money(sum((earnings - base - overtime).mapped('amount'))),
                   basis=line._selection_label('pay_basis', line.pay_basis) or _('Unrecorded'),
                   rate=line.hourly_rate if line.pay_basis == 'hourly' and not line.is_off_cycle else None,
                   period_salary=line.period_salary if line.pay_basis == 'salary' and not line.is_off_cycle else None,
                   hours_difference=None, base_difference=None, ot_difference=None)
        row['gross_difference'] = money(row['gross'] - row['base_pay'] - row['overtime_pay'] - row['other_earnings'])
        issues = []
        if line.is_off_cycle:
            row.update(basis=_('Supplementary'), confirmed=_('N/A'))
            if any(abs(row[k]) > 0.005 for k, _label in HOURS if k != 'hours_difference') or base or overtime:
                issues.append(_('Hours or automatic wages on a supplementary payment'))
        elif not line.attendance_loaded_at or not line.pay_basis:
            issues.append(_('Incomplete historical snapshot'))
        else:
            row['hours_difference'] = line.payable_hours - line._snapshot_payable_hours()
            row['base_difference'] = money(row['base_pay'] - line._primary_earning_amount())
            rate = (line.period_salary / line.scheduled_hours if line.pay_basis == 'salary' and line.scheduled_hours
                    else line.hourly_rate)
            expected_ot = money(rate * line.overtime_hours * 1.5)
            row['ot_difference'] = money(row['overtime_pay'] - expected_ot)
            if abs(row['hours_difference']) >= 0.005:
                issues.append(_('Payable hours differ'))
            if row['base_difference'] or row['ot_difference']:
                issues.append(_('Wage amount differs'))
            if line.pay_basis == 'salary' and line.scheduled_hours <= 0:
                issues.append(_('Salary has no expected hours'))
            if not line.attendance_confirmed:
                issues.append(_('Attendance awaits confirmation'))
            if line.incomplete_attendance_count:
                issues.append(_('Missing check-out'))
            if line.pending_overtime_hours or line.pending_time_off_count:
                issues.append(_('Overtime or leave awaits approval'))
            if line.time_off_attendance_overlap_hours > 0.005:
                issues.append(_('Clocking overlaps approved leave'))
        if row['gross_difference'] or not row['reconciles']:
            issues.append(_('Payroll breakdown differs'))
        row['issues'] = ' · '.join(issues)
        row['result'] = row['issues'] or (_('Supplementary payment') if line.is_off_cycle else _('Matched'))

    def _report_data(self):
        data = super()._report_data()
        if self.report_kind != 'attendance_pay':
            return data
        lines = self.env['spx.tt.payroll.run.employee'].browse([row['line_id'] for row in data['rows']])
        by_id = {line.id: line for line in lines}
        overtime_item = self.env.ref('spx_tt_payroll.pay_item_overtime_150')
        adjustments = []
        for row in data['rows']:
            line = by_id[row['line_id']]
            self._attendance_row(line, row, overtime_item)
            for change in line.hours_adjustment_ids.sorted(lambda record: (record.adjusted_at, record.id)):
                local = fields.Datetime.context_timestamp(self.with_context(tz='America/Port_of_Spain'), change.adjusted_at)
                adjustments.append(dict(employee=row['employee'], run=row['run'], pay_date=row['pay_date'],
                                        adjusted=local.strftime('%Y-%m-%d %H:%M %Z'), by=change.adjusted_by.name,
                                        change_hours=change.change_hours, new_hours=change.new_adjustment_hours,
                                        reason=change.reason))
        totals = {key: sum(row[key] for row in data['rows']) for key in TOTAL_FIELDS}
        for key, _label in PAY:
            totals[key] = self.currency_id.round(totals[key])
        data.update(title=_('Attendance-to-Pay Reconciliation'), adjustments=adjustments,
                    review_count=sum(bool(row['issues']) for row in data['rows']),
                    attendance_totals=totals)
        return data

    def _xlsx_bytes(self, data):
        if self.report_kind != 'attendance_pay':
            return super()._xlsx_bytes(data)
        stream = BytesIO()
        book = xlsxwriter.Workbook(stream, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False})
        title = book.add_format({'bold': True, 'font_size': 15, 'font_color': '#204857'})
        header = book.add_format({'bold': True, 'text_wrap': True, 'bg_color': '#204857', 'font_color': '#FFFFFF'})
        decimals = self.currency_id.decimal_places
        num = '#,##0' + ('.' + '0' * decimals if decimals else '')
        money = book.add_format({'num_format': num + ';[Red](' + num + ')'})
        hours = book.add_format({'num_format': '0.00;[Red](0.00)'})
        dt = book.add_format({'num_format': 'dd mmm yyyy'})
        money_keys = {key for key, _label in PAY + CHECKS} | {'rate', 'period_salary'}
        def sheet(name, columns, rows, totals=False):
            ws = book.add_worksheet(name)
            ws.write(0, 0, data['title'] + ' | ' + data['company'].name, title)
            ws.write(1, 0, data['filters'])
            ws.write(2, 0, ('DRAFT INCLUDED | ' if data['is_draft'] else '') + data['generated_at'])
            ws.write(3, 0, 'Saved payroll snapshots. Differences = saved minus expected. Amounts in ' + self.currency_id.name + '.')
            ws.write(4, 0, _('Calculations for review: %s. Held or excluded outside totals: %s.')
                     % (data['review_count'], len(data['omitted'])))
            ws.write_row(6, 0, [label for _, label in columns], header)
            ws.set_row(6, 34)
            ws.freeze_panes(7, 1)
            for col, (key, _label) in enumerate(columns):
                ws.set_column(col, col, 48 if key in ('result', 'reason') else 28 if key in ('employee','run') else 18)
                fmt = money if key in money_keys else hours if key.endswith('_hours') or key == 'hours_difference' else None
                for index, row in enumerate(rows, 7):
                    value = row[key]
                    if key in ('pay_date', 'period_from', 'period_to') and value:
                        ws.write_datetime(index, col, date.fromisoformat(value), dt)
                    else:
                        ws.write(index, col, value, fmt)
                if totals and key in TOTAL_FIELDS:
                    ws.write_number(7 + len(rows), col, data['attendance_totals'][key], fmt)
            if totals:
                ws.write(7 + len(rows), 0, 'REPORT TOTAL', title)
            ws.autofilter(6, 0, 6 + len(rows), len(columns) - 1)
            ws.set_landscape()
            ws.fit_to_pages(1, 0)
            ws.repeat_rows(6, 6)
            ws.set_footer('&LTT Payroll&RPage &P of &N')

        sheet('Hours', IDENTITY + HOURS + [('incomplete', 'Missing Check-outs'), ('confirmed', 'Confirmed'),
              ('result', 'Check Result')], data['rows'], True)
        sheet('Pay', IDENTITY + [('basis', 'Pay Basis'), ('rate', 'Hourly Rate'), ('period_salary', 'Period Salary'),
              ('payable_hours', 'Payable Regular Hours'), ('overtime_hours', 'Approved Overtime Hours')] + PAY + CHECKS
              + [('regular_run', 'Related Regular Payroll'), ('result', 'Check Result')], data['rows'], True)
        sheet('Hours Adjustments', [('employee', 'Employee'), ('run', 'Payroll Run'), ('pay_date', 'Pay Date'),
              ('adjusted', 'Adjusted At (Trinidad)'), ('by', 'Adjusted By'), ('change_hours', 'Hours Added / Removed'),
              ('new_hours', 'Cumulative Adjustment'), ('reason', 'Reason')], data['adjustments'])
        sheet('Held and Excluded', IDENTITY, data['omitted'])
        book.close()
        return stream.getvalue()
