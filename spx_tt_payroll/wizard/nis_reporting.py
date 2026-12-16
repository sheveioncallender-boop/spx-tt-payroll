"""NI184 contribution-month preparation from frozen or verified allocations."""
from collections import defaultdict
import base64
from io import BytesIO
import xlsxwriter

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError
from odoo.tools import file_open
from ..models.calculation_math import monday_dates
from ..reports.ni184_pdf import render_ni184


class NISReporting(models.TransientModel):
    _inherit = 'spx.tt.payroll.reporting'
    report_kind = fields.Selection(selection_add=[('nis', 'NIS / NI184 Contribution Report')],
                                   ondelete={'nis': 'set default'})

    @api.onchange('report_kind')
    def _onchange_nis_kind(self):
        if self.report_kind == 'nis':
            self.date_from = fields.Date.start_of(self.date_from or fields.Date.context_today(self), 'month')
            self.date_to = fields.Date.end_of(self.date_from, 'month')
            self.payroll_status = 'completed'

    def _preview_template(self):
        if self.report_kind == 'nis':
            return 'spx_tt_payroll.nis_reporting_content'
        return super()._preview_template()

    def _report_data(self):
        if self.report_kind != 'nis':
            return super()._report_data()
        self.ensure_one()
        self.check_access('read')
        if not self.env.user.has_group('spx_tt_payroll.group_tt_payroll_user') or self.company_id not in self.env.companies:
            raise AccessError(_('Payroll access to the selected company is required.'))
        if self.currency_id.name != 'TTD':
            raise UserError(_('Select TTD for NIS reporting.'))
        if self.date_from.day != 1 or self.date_to != fields.Date.end_of(self.date_from, 'month'):
            raise UserError(_('Select the first and last day of one contribution month.'))
        if self.payroll_status not in ('completed', 'approved', 'paid'):
            raise UserError(_('NIS reporting uses approved and paid payroll. Draft calculations are not contribution records.'))
        states = {'completed': ['approved', 'paid'], 'approved': ['approved'], 'paid': ['paid']}[self.payroll_status]
        self.run_ids.check_access('read')
        if any(r.company_id != self.company_id or r.currency_id != self.currency_id for r in self.run_ids):
            raise UserError(_('Selected payrolls must belong to the report company and currency.'))
        # Look back to the Monday of the first partial week and forward through
        # the last Sunday so a weekly payroll crossing month-end is included.
        from datetime import timedelta
        range_end = self.date_to + timedelta(days=6)
        domain = [('company_id', '=', self.company_id.id), ('currency_id', '=', self.currency_id.id),
                  ('run_id.state', 'in', states), ('review_state', 'not in', ['on_hold', 'excluded']),
                  '|', '&', ('run_id.date_start', '<=', range_end), ('run_id.date_end', '>=', self.date_from),
                       '&', ('statutory_direction_id.correction_of_id.run_id.date_start', '<=', range_end),
                            ('statutory_direction_id.correction_of_id.run_id.date_end', '>=', self.date_from)]
        for field, record in [('run_id', self.run_ids), ('employee_id', self.employee_id),
                              ('department_id', self.department_id), ('run_id.pay_frequency_id', self.pay_frequency_id),
                              ('run_id.payroll_group_id', self.payroll_group_id)]:
            if record:
                domain.append((field, 'in', record.ids))
        lines = self.env['spx.tt.payroll.run.employee'].search(domain + (self.search_domain or []), order='run_id,id')
        dates = [day.isoformat() for day in monday_dates(self.date_from, self.date_to)]
        checks, detail, unresolved, grouped = [], [], [], defaultdict(list)
        def check(employee, run, message):
            checks.append(dict(employee=employee, run=run, message=message))
        for line in lines:
            saved = line._nis_reporting_data()
            name = line._payslip_identity()['employee']
            if not saved.get('complete'):
                start, end = line._nis_reporting_bounds()
                if not any(start <= fields.Date.to_date(day) <= end for day in dates):
                    continue
                unresolved.append(dict(employee=name, run=line.run_id.name, calculation=line.id,
                    employee_nis=sum(i.amount for i in line.item_line_ids if i.statutory_code == 'employee_nis'),
                    employer_nis=sum(i.amount for i in line.item_line_ids if i.statutory_code == 'employer_nis')))
                check(name, line.run_id.name, saved.get('reason') or _('Weekly NIS allocation was not saved. A Payroll Manager must verify it from the original records.'))
                continue
            for week in saved['weeks']:
                if week['monday'] not in dates:
                    continue
                entry = dict(week, identity=saved['identity'], employee_id=line.employee_id.id,
                             employee_name=name, run=line.run_id.name, calculation=line.id,
                             pay_date=line.run_id.payment_date.isoformat(),
                             status=_('Paid') if line.run_state == 'paid' else _('Approved — unpaid'),
                             correction=line.statutory_direction_id.correction_of_id.run_id.name or '')
                detail.append(entry)
                grouped[line.employee_id.id].append(entry)
        rows = []
        for employee_id, entries in grouped.items():
            identity = entries[-1]['identity']
            if any(entry['identity'] != identity for entry in entries):
                check(entries[-1]['employee_name'], '', _('Reporting identity differs between payrolls. Verify the allocations before preparing NI184.'))
            for field, label in [('name', _('surname and first names')), ('nis', _('NIS number')),
                                 ('birth', _('date of birth')), ('employed', _('date employed'))]:
                if not identity.get(field):
                    check(entries[-1]['employee_name'], '', _('Check the saved %s. Use Verify NIS Reporting Allocation; do not change approved payroll.') % label)
            nis = identity.get('nis', '')
            if nis and (len(nis) != 9 or not nis.isascii() or not nis.isdigit()):
                check(entries[-1]['employee_name'], '', _('Check the NIS number against the registration record.'))
            amounts = [self.currency_id.round(sum(e['employee']+e['employer'] for e in entries if e['monday'] == day)) for day in dates]
            row = dict(employee=entries[-1]['employee_name'], employee_id=employee_id, identity=identity,
                       salary=self.currency_id.round(sum(e['salary'] for e in entries)), weeks=amounts,
                       employee_nis=self.currency_id.round(sum(e['employee'] for e in entries)),
                       employer_nis=self.currency_id.round(sum(e['employer'] for e in entries)),
                       total=self.currency_id.round(sum(amounts)))
            if any(e[key] < 0 for e in entries for key in ('employee', 'employer', 'salary')):
                check(row['employee'], '', _('Negative corrections require reconciliation with NIB before submission.'))
            rows.append(row)
        if not rows:
            check('', '', _('No verified contribution rows match this month. This is not evidence of a nil return.'))
        registrations = defaultdict(list)
        for row in rows:
            if row['identity'].get('nis'):
                registrations[row['identity']['nis']].append(row['employee'])
        for names in registrations.values():
            if len(names) > 1:
                check(', '.join(names), '', _('The same NIS number is assigned to different employees. Verify their registration records.'))
        if unresolved:
            check('', '', _('Totals below include verified allocations only. Unallocated payroll amounts may cover other contribution months and are listed separately.'))
        filtered = bool(self.search_domain or self.run_ids or self.employee_id or self.department_id or self.pay_frequency_id
                        or self.payroll_group_id or self.payroll_status != 'completed')
        if filtered:
            check('', '', _('This report is filtered. It is not a complete company NI184.'))
        company = self.company_id
        if not company.tt_nis_employer_number:
            check('', '', _('Enter the employer NIS registration number in TT Payroll Settings.'))
        totals = {key: self.currency_id.round(sum(row[key] for row in rows))
                  for key in ('salary', 'employee_nis', 'employer_nis', 'total')}
        return dict(kind='nis', title=_('NIS / NI184 Contribution Report'), company=company, currency=self.currency_id,
                    date_from=self.date_from, date_to=self.date_to, dates=dates,
                    filters=_('%s to %s · Contribution Mondays · %s') % (self.date_from, self.date_to,
                        dict(self._fields['payroll_status']._description_selection(self.env))[self.payroll_status])
                        + (' · ' + (self.search_caption or _('Filtered calculations')) if self.search_domain else ''),
                    rows=sorted(rows, key=lambda r:(r['identity'].get('name') or r['employee']).casefold()),
                    details=detail, checks=checks, unresolved=unresolved, totals=totals,
                    ready=not checks, filtered=filtered)

    def _xlsx_bytes(self, data):
        if self.report_kind != 'nis':
            return super()._xlsx_bytes(data)
        out = BytesIO()
        book = xlsxwriter.Workbook(out, {'in_memory':True, 'strings_to_formulas':False, 'strings_to_urls':False})
        heading = book.add_format({'bold':True, 'bg_color':'#23434c', 'font_color':'white', 'text_wrap':True})
        money = book.add_format({'num_format':'#,##0.00;[Red](#,##0.00)'})
        wrap = book.add_format({'text_wrap':True, 'valign':'top'})
        def sheet(name, columns, rows):
            ws = book.add_worksheet(name)
            ws.write(0,0,data['company'].name)
            ws.write(1,0,data['filters'])
            ws.write(2,0,'PREPARATION REPORT — not proof of remittance. Review the Checks sheet before submission.')
            ws.write(3,0,'INCOMPLETE — verified allocations only' if data['checks'] else 'Verified allocations reconcile to saved payroll.')
            ws.write_row(5,0,[label for key,label in columns],heading)
            ws.set_row(5,32)
            for col,(key,label) in enumerate(columns):
                ws.set_column(col,col,70 if key=='message' else 22)
            for index,row in enumerate(rows,6):
                for col,(key,label) in enumerate(columns):
                    value=row.get(key,'')
                    ws.write(index,col,value,money if isinstance(value,(int,float)) and not isinstance(value,bool) else wrap)
            if rows: ws.autofilter(5,0,5+len(rows),len(columns)-1)
            ws.freeze_panes(6,2)
            ws.set_landscape(); ws.fit_to_pages(1,0); ws.repeat_rows(0,5)
            ws.set_footer('&CTT Payroll | Page &P of &N')
        rows=[dict(employee=r['identity'].get('name') or r['employee'], nis=r['identity'].get('nis',''),
                   birth=r['identity'].get('birth',''), employed=r['identity'].get('employed',''),
                   last_worked=r['identity'].get('last_worked',''), salary=r['salary'], total=r['total'],
                   employee_nis=r['employee_nis'], employer_nis=r['employer_nis'],
                   **{'week'+str(i):amount for i,amount in enumerate(r['weeks'])}) for r in data['rows']]
        cols=[('employee','Surname / First Names'),('nis','NIS Number'),('birth','Date of Birth'),
              ('employed','Date Employed'),('last_worked','Last Date Worked'),('salary','Salary for Contribution Month')]
        cols += [('week'+str(i),day) for i,day in enumerate(data['dates'])]
        cols += [('employee_nis','Employee NIS'),('employer_nis','Employer NIS'),('total','Total Contributions')]
        total=dict(employee='VERIFIED TOTAL',**data['totals'],**{
            'week'+str(i):self.currency_id.round(sum(row['weeks'][i] for row in data['rows'])) for i in range(len(data['dates']))})
        sheet('NI184 Preparation',cols,rows+[total])
        sheet('Contribution Detail',[('employee_name','Employee'),('run','Payroll'),('pay_date','Payment Date'),('status','Payroll Status'),
              ('monday','Contribution Monday'),('employee','Employee NIS'),('employer','Employer NIS'),
              ('salary','Salary Allocation'),('treatment','Treatment'),('correction','Corrects Payroll')],
              [dict(e, employee_name=e['identity'].get('name') or e['employee_name']) for e in data['details']])
        sheet('Checks',[('employee','Employee'),('run','Payroll'),('message','Check')],data['checks'])
        sheet('Unallocated Payrolls',[('employee','Employee'),('run','Payroll'),('employee_nis','Employee NIS — whole payroll'),
              ('employer_nis','Employer NIS — whole payroll')],data['unresolved'])
        book.close()
        return out.getvalue()

    def action_print_ni184(self):
        self.ensure_one()
        if self.report_kind != 'nis':
            raise UserError(_('Select NIS / NI184 Contribution Report.'))
        data = self._report_data()
        if data['checks']:
            raise UserError(_('Resolve the report checks before printing NI184. View Report shows the items to correct.'))
        company = self.company_id
        registration = (company.tt_nis_employer_number or '').strip()
        centre = (company.tt_nis_service_centre or '').strip()
        phone = ''.join(c for c in (company.phone or '') if c.isascii() and c.isdigit())
        if len(phone) == 11 and phone.startswith('1868'):
            phone = phone[4:]
        elif len(phone) == 10 and phone.startswith('868'):
            phone = phone[3:]
        if (len(registration) != 6 or not registration.isascii() or not registration.isdigit()
                or not centre or len(centre) > 6 or not centre.isascii() or not centre.isalnum()
                or len(phone) != 7 or not company.street or not company.city):
            raise UserError(_('Check the six-digit employer NIS number and service centre code in TT Payroll Settings, and the company address and Trinidad and Tobago telephone number in Odoo company settings.'))
        employer = dict(name=company.name, registration=registration, centre=centre, phone=phone,
                        address1=', '.join(filter(None, [company.street, company.street2])),
                        address2=', '.join(filter(None, [company.city, company.state_id.name, company.country_id.name])))
        with file_open('spx_tt_payroll/reports/forms/ni184.pdf.b64', 'rb') as source:
            template = base64.b64decode(source.read())
        try:
            pdf = render_ni184(template, data, employer, self.env.user.name,
                               fields.Date.context_today(self.with_context(tz='America/Port_of_Spain')))
        except (ValueError, UnicodeEncodeError) as error:
            raise UserError(_('A name, address or amount cannot fit the printed NI184. Use the Excel preparation report to complete the NIB form without shortening registered names.')) from error
        self.write({'export_file': base64.b64encode(pdf),
                    'export_filename': f'NI184_{self.date_from}_{self.date_to}.pdf'})
        return {'type': 'ir.actions.act_url', 'target': 'self',
                'url': f'/web/content?model={self._name}&id={self.id}&field=export_file&filename_field=export_filename&download=true'}
