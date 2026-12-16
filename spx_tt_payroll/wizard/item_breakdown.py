"""Read saved payroll additions and employee deductions for the selected pay dates."""
from collections import defaultdict
from datetime import date
from io import BytesIO

import xlsxwriter
from odoo import api, fields, models, _


class PayrollItemBreakdown(models.TransientModel):
    _inherit = 'spx.tt.payroll.reporting'

    report_kind = fields.Selection(
        selection_add=[('item_breakdown', 'Additions and Deductions Breakdown')],
        ondelete={'item_breakdown': 'set default'})

    @api.onchange('report_kind')
    def _onchange_item_breakdown_kind(self):
        if self.report_kind == 'item_breakdown':
            self.payroll_status = 'completed'

    def _preview_template(self):
        if self.report_kind == 'item_breakdown':
            return 'spx_tt_payroll.item_breakdown_content'
        return super()._preview_template()

    def _export_prefix(self):
        if self.report_kind == 'item_breakdown':
            return 'TT_Payroll_Additions_and_Deductions'
        return super()._export_prefix()

    def _report_data(self):
        report = super()._report_data()
        if self.report_kind != 'item_breakdown':
            return report

        identities = {row['line_id']: row for row in report['rows']}
        items = self.env['spx.tt.payroll.run.item'].search([
            ('run_employee_id', 'in', list(identities)), '|', ('category', '=', 'deduction'),
            '&', ('category', '=', 'earning'), ('payslip_section', '!=', 'wage')])
        sources = dict(items._fields['source']._description_selection(self.env))
        labels = {'addition': _('Addition'), 'tax': _('Statutory deduction'),
                  'loan': _('Loan or advance'), 'other': _('Other deduction')}
        amounts = defaultdict(float)
        details, item_totals = [], {}
        for item in items:
            row = identities[item.run_employee_id.id]
            if item.category == 'earning':
                group = 'addition'
            elif item.statutory_code in ('paye', 'employee_nis', 'health_surcharge'):
                group = 'tax'
            else:
                group = 'loan' if item.payslip_section == 'loan' else 'other'
            amounts[row['line_id'], group] += item.amount
            key = (group, item.pay_item_id.id, item.description)
            summary = item_totals.setdefault(key, dict(group=labels[group], description=item.description,
                                                       count=0, amount=0.0))
            summary['count'] += 1
            summary['amount'] += item.amount
            details.append(dict(employee=row['employee'], department=row['department'],
                                pay_date=row['pay_date'], run=row['run'], status=row['status'],
                                regular_run=row['regular_run'], group=labels[group], description=item.description,
                                source=sources.get(item.source, ''), visible=item.show_on_payslip,
                                amount=item.amount, line_id=row['line_id'], sequence=item.sequence, item_id=item.id))
        details.sort(key=lambda d: (d['pay_date'], d['run'], d['employee'].casefold(),
                                    d['line_id'], d['sequence'], d['item_id']))
        round_amount = self.currency_id.round
        checks = []
        for row in report['rows']:
            parts = {group: round_amount(amounts[row['line_id'], group]) for group in labels}
            deductions = round_amount(parts['tax'] + parts['other'] + parts['loan'])
            checks.append(dict(row, **parts, item_deductions=deductions,
                               gross_difference=round_amount(row['gross'] - row['wages'] - parts['addition']),
                               deduction_difference=round_amount(row['deductions'] - deductions)))
        section_totals = {k: round_amount(sum(row[k] for row in checks))
                          for k in (*labels, 'item_deductions', 'gross_difference', 'deduction_difference')}
        ordered = sorted(item_totals, key=lambda k: (list(labels).index(k[0]), k[2].casefold(), k[1]))
        report.update(title=_('Additions and Deductions Breakdown'), details=details, checks=checks,
                      item_summary=[dict(item_totals[k], amount=round_amount(item_totals[k]['amount'])) for k in ordered],
                      section_totals=section_totals, differences=sum(bool(row['gross_difference'] or row['deduction_difference'])
                                                                     for row in checks))
        return report

    def _xlsx_bytes(self, data):
        if self.report_kind != 'item_breakdown':
            return super()._xlsx_bytes(data)
        stream = BytesIO()
        book = xlsxwriter.Workbook(stream, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False})
        heading = book.add_format({'bold': True, 'bg_color': '#23434C', 'font_color': '#FFFFFF', 'text_wrap': True})
        title = book.add_format({'bold': True, 'font_size': 15, 'font_color': '#23434C'})
        digits = self.currency_id.decimal_places
        pattern = '#,##0' + ('.' + '0' * digits if digits else '')
        money = book.add_format({'num_format': pattern + ';[Red](' + pattern + ')'})
        day = book.add_format({'num_format': 'dd mmm yyyy'})
        amounts = {'amount', 'wages', 'gross', 'deductions', *data['section_totals']}
        def sheet(name, columns, rows, totals=None):
            ws = book.add_worksheet(name)
            ws.write(0, 0, data['title'] + ' | ' + data['company'].name, title)
            ws.write(1, 0, data['filters'])
            ws.write(2, 0, ('DRAFT INCLUDED | ' if data['is_draft'] else '') + data['generated_at'])
            ws.write(3, 0, _('Amounts in %s. Calculations with differences: %s.') % (self.currency_id.name, data['differences']))
            ws.write_row(5, 0, [label for _, label in columns], heading)
            ws.set_row(5, 33)
            ws.freeze_panes(6, 1)
            for col, (key, label) in enumerate(columns):
                ws.set_column(col, col, 34 if key in ('employee', 'description', 'run', 'regular_run') else 20)
                for index, row in enumerate(rows, 6):
                    if key == 'pay_date':
                        ws.write_datetime(index, col, date.fromisoformat(row[key]), day)
                    else:
                        ws.write(index, col, row[key], money if key in amounts else None)
                if totals and key in amounts:
                    ws.write_number(6 + len(rows), col, totals[key], money)
            if totals:
                ws.write(6 + len(rows), 0, 'REPORT TOTAL', title)
            ws.autofilter(5, 0, 5 + len(rows), len(columns) - 1)
            ws.set_landscape()
            ws.set_paper(1)
            ws.fit_to_pages(1, 0)
            ws.repeat_rows(5, 5)
            ws.set_footer('&LTT Payroll&RPage &P of &N')

        identity = [('employee', 'Employee'), ('pay_date', 'Pay Date'), ('run', 'Payroll Run')]
        sheet('Payroll Reconciliation', identity + [('wages', 'Wages'), ('addition', 'Additions'), ('gross', 'Saved Gross'),
              ('tax', 'Statutory Deductions'), ('loan', 'Loans and Advances'), ('other', 'Other Deductions'),
              ('item_deductions', 'Item Deductions'), ('deductions', 'Saved Deductions'),
              ('gross_difference', 'Gross Difference'), ('deduction_difference', 'Deduction Difference')],
              data['checks'], {**data['totals'], **data['section_totals']})
        sheet('Pay Item Summary', [('group', 'Type'), ('description', 'Saved Description'), ('count', 'Entries'),
              ('amount', 'Amount')], data['item_summary'])
        sheet('Employee Items', identity + [('department', 'Department'), ('status', 'Payroll Status'),
              ('regular_run', 'Related Regular Payroll'), ('group', 'Type'), ('description', 'Saved Description'),
              ('source', 'Source'), ('visible', 'Shown on Payslip'), ('amount', 'Amount')], data['details'])
        sheet('Held and Excluded', identity + [('department', 'Department'), ('review', 'Review Status')], data['omitted'])
        book.close()
        return stream.getvalue()
