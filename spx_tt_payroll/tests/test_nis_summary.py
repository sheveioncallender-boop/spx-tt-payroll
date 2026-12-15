"""NI187 uses frozen NI184 allocations; never creates a remittance."""
import base64
from io import BytesIO
from unittest.mock import patch

from odoo.tests import tagged
from odoo.tests.common import HttpCase, Form, new_test_user
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import file_open
from odoo.tools.pdf import PdfReader
from . import test_nis_reporting as nis_reporting
from ..reports.ni187_pdf import render_ni187


@tagged('post_install', '-at_install')
class TestNISSummary(HttpCase):
    regular = nis_reporting.TestNISReporting.regular
    supplement = nis_reporting.TestNISReporting.supplement
    complete = nis_reporting.TestNISReporting.complete
    allocation = nis_reporting.TestNISReporting.allocation

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.env.company.write(dict(currency_id=cls.env.ref('base.TTD').id,
            tt_nis_employer_number='123456', street='1 Synthetic Street', city='Port of Spain', phone='+1 868 555 0123'))
        cls.employee = cls.env['hr.employee'].create({
            'name':'NI187 QA', 'tt_nis_reporting_name':'NI187 QA', 'birthday':'1980-01-01',
            'company_id':cls.env.company.id, 'tt_payroll_status':'active', 'tt_pay_type':'monthly',
            'tt_monthly_salary':9500, 'tt_pay_frequency_id':cls.env.ref('spx_tt_payroll.pay_frequency_monthly').id,
            'tt_payment_method':'cash', 'tt_bir_number':'0001234567', 'tt_nis_number':'012345678',
            'contract_date_start':'2026-01-01'})

    def summary(self, **values):
        return self.env['spx.tt.nis.summary'].create(dict({
            'date_from':'2026-01-01', 'date_to':'2026-01-31',
            'declarant_name':'QA TEST ONLY', 'declarant_position':'Payroll Manager',
            'verification_note':'Synthetic NI184 reconciliation. Opening balance, penalty and interest checked; no actual remittance.',
            'evidence':base64.b64encode(b'Synthetic evidence; not a NIB assessment'), 'evidence_name':'QA.txt'}, **values))

    def ready(self, **values):
        result=self.summary(**values)
        result.action_load()
        result.amounts_confirmed=True
        result.action_verify()
        return result

    def test_single_month_matches_ni184_and_does_not_modify_payroll(self):
        run,line=self.regular()
        saved=line.read(['write_date','locked_summary','locked_identity','gross_pay','net_pay'])
        with patch.object(type(line),'_calculate_statutory_items',side_effect=AssertionError('Report recalculated payroll')):
            summary=self.ready()
            action=summary.action_print()
        self.assertEqual(summary.contributions,1464)
        self.assertEqual(summary.total_due,1464)
        self.assertEqual(summary.employee_count,1)
        self.assertEqual(summary.state,'ready')
        self.assertEqual(summary.verified_by,self.env.user)
        self.assertTrue(summary.verified_at)
        self.assertEqual(action['target'],'self')
        self.assertEqual(line.read(['write_date','locked_summary','locked_identity','gross_pay','net_pay']),saved)
        self.assertEqual(run.state,'approved')
        pages=PdfReader(BytesIO(base64.b64decode(summary.pdf_file)),strict=False).pages
        self.assertEqual(len(pages),2)
        for page in pages:
            self.assertEqual(tuple(map(float,[page.mediabox.width,page.mediabox.height])),(612,792))
        self.assertIn('1,464',pages[0].extract_text())
        self.assertIn('THENATIONALINSURANCEBOARD',''.join(pages[0].extract_text().split()))
        self.assertNotIn('2026/01/01',pages[1].extract_text())

    def test_multiple_months_deduplicate_employee_and_round_adjustments(self):
        self.regular()
        self.regular(start='2026-02-01',end='2026-02-28')
        self.regular(start='2026-03-01',end='2026-03-31')
        summary=self.summary(date_to='2026-03-31')
        summary.with_context(default_penalty=999, default_interest=999).action_load()
        self.assertEqual(summary.penalties,0)
        self.assertEqual(summary.interest,0)
        self.assertEqual(summary.month_ids.mapped('contributions'),[1464,1464,1830])
        self.assertEqual(summary.employee_count,1)
        # Same command used by the native editable list.
        summary.write({'balance_bf':100.005,'month_ids':[(1,summary.month_ids[0].id,{'penalty':12.344,'interest':1.235})]})
        self.assertEqual(summary.balance_bf,100.01)
        defaulted=self.env['spx.tt.nis.summary'].with_context(default_balance_bf=100.005).create(dict(date_from='2026-01-01',date_to='2026-01-31'))
        self.assertEqual(defaulted.balance_bf,100.01)
        self.assertEqual(summary.penalties,12.34)
        self.assertEqual(summary.interest,1.24)
        self.assertAlmostEqual(summary.total_due,4871.59,places=2)
        summary.amounts_confirmed=True
        summary.action_verify()
        page=PdfReader(BytesIO(base64.b64decode(summary.pdf_file)),strict=False).pages[1]
        for value in ['2026/01/01','2026/03/31','4,758','4,771']:
            self.assertIn(value,page.extract_text())
        self.assertTrue(summary.audit_ids.filtered(lambda a:'Monthly adjustment' in a.description))

    def test_native_form_load_and_edit(self):
        self.regular()
        with Form(self.env['spx.tt.nis.summary']) as form:
            form.date_from='2026-01-01'
            form.date_to='2026-01-31'
        summary=form.record
        self.assertEqual(summary.employer_number,'123456')
        summary.action_load()
        with Form(summary) as form:
            form.balance_bf=50
            with form.month_ids.edit(0) as month:
                month.penalty=2.50
        self.assertEqual(summary.total_due,1516.50)

    def test_verification_requires_evidence_confirmation_and_details(self):
        self.regular()
        summary=self.summary()
        with self.assertRaises(UserError):summary.action_verify()
        summary.action_load()
        for key,value in [('amounts_confirmed',False),('verification_note',' '),('evidence',False),
                          ('evidence_name',False),('declarant_name',' '),('employer_number','123'),('employer_phone','123')]:
            old=summary[key]
            summary.amounts_confirmed=True
            summary[key]=value
            with self.assertRaises(UserError),self.env.cr.savepoint():summary.action_verify()
            summary[key]=old
        summary.amounts_confirmed=True
        summary.action_verify()
        self.assertEqual(summary.state,'ready')

    def test_ready_records_and_audit_cannot_be_rewritten_or_spoofed(self):
        self.regular()
        summary=self.ready()
        for values in [dict(balance_bf=0),dict(state='draft'),dict(pdf_file=False),dict(source=[]),dict(verified_at=False)]:
            with self.assertRaises(UserError):summary.with_context(ni187=True).write(values)
        with self.assertRaises(UserError):summary.month_ids.write({'penalty':1})
        with self.assertRaises(UserError):summary.month_ids.unlink()
        with self.assertRaises(UserError):summary.audit_ids[:1].write({'details':'Changed'})
        with self.assertRaises(UserError):summary.audit_ids.unlink()
        with self.assertRaises(UserError):summary.unlink()
        with self.assertRaises(AccessError):self.env['spx.tt.nis.summary.month'].with_context(ni187=True).create({'summary_id':summary.id})
        with self.assertRaises(AccessError):self.env['spx.tt.nis.summary.audit'].with_context(ni187=True).create({'summary_id':summary.id})
        with self.assertRaises(UserError):self.summary(state='ready')
        for name,value in [('state','ready'),('source',[]),('source_hash','forged'),('pdf_file',base64.b64encode(b'forged'))]:
            with self.assertRaises(UserError):
                self.env['spx.tt.nis.summary'].with_context(**{'default_'+name:value}).create({})

    def test_revision_preserves_original_and_requires_reason(self):
        self.regular()
        summary=self.summary(balance_bf=100)
        summary.action_load()
        summary.month_ids.penalty=12.34
        summary.amounts_confirmed=True
        summary.action_verify()
        original=summary.pdf_file
        action=summary.with_context(default_state='ready',default_pdf_file='forged').action_revision()
        revision=self.env['spx.tt.nis.summary'].browse(action['res_id'])
        self.assertEqual(revision.previous_id,summary)
        self.assertEqual(revision.penalties,12.34)
        self.assertFalse(revision.amounts_confirmed)
        revision.amounts_confirmed=True
        with self.assertRaises(UserError):revision.action_verify()
        revision.write({'revision_reason':'Correct synthetic opening balance','balance_bf':90})
        revision.action_verify()
        self.assertEqual(summary.pdf_file,original)
        self.assertEqual(summary.balance_bf,100)
        self.assertEqual(revision.total_due,1566.34)

    def test_new_supplement_invalidates_print_and_revision_updates_total(self):
        run,line=self.regular()
        summary=self.ready()
        original=summary.pdf_file
        extra,addition,_=self.supplement(run,5000)
        self.complete(extra,addition)
        with self.assertRaises(UserError):summary.action_print()
        revision=self.env['spx.tt.nis.summary'].browse(summary.action_revision()['res_id'])
        self.assertEqual(revision.contributions,2034)
        self.assertEqual(summary.contributions,1464)
        self.assertEqual(summary.pdf_file,original)

    def test_missing_month_and_unverified_allocation_are_blocked(self):
        with patch.object(type(self.env['spx.tt.payroll.run.employee']),'_build_nis_reporting_snapshot',return_value={}):
            _,line=self.regular()
        summary=self.summary()
        with self.assertRaises(UserError):summary.action_load()
        self.allocation(line).action_confirm()
        summary.action_load()
        self.assertEqual(summary.contributions,1464)
        with self.assertRaises(UserError):self.summary(date_to='2026-02-28').action_load()

    def test_dates_currency_negative_and_nonfinite_amounts_are_blocked(self):
        for values in [dict(date_from='2026-01-02'),dict(date_to='2026-02-27'),
                       dict(date_to='2025-12-31'),dict(date_to='2028-01-31'),dict(balance_bf=-1),
                       dict(balance_bf=float('nan')),dict(balance_bf=float('inf'))]:
            with self.assertRaises(ValidationError),self.env.cr.savepoint():self.summary(**values)
        self.regular()
        summary=self.summary()
        summary.action_load()
        for bad in [-.001,float('nan'),float('inf')]:
            with self.assertRaises(ValidationError):summary.month_ids.penalty=bad
        with self.assertRaises(UserError):summary.date_to='2026-02-28'
        with self.assertRaises(UserError):summary.month_ids.contributions=0
        with self.assertRaises(UserError):summary.write({'month_ids':[(5,0,0)]})
        self.env.company.currency_id=self.env.ref('base.USD')
        with self.assertRaises(ValidationError):summary._source_data()

    def test_adjustment_reload_and_foreign_month_commands_are_blocked(self):
        self.regular()
        summary=self.summary();summary.action_load()
        other=self.summary();other.action_load()
        with self.assertRaises(UserError):summary.write({'month_ids':[(1,other.month_ids.id,{'penalty':1})]})
        with self.assertRaises(UserError):summary.write({'month_ids':[(1,summary.month_ids.id,{'contributions':1})]})
        summary.month_ids.interest=1
        with self.assertRaises(UserError):summary.action_load()

    def test_reader_and_other_company_cannot_prepare(self):
        self.regular()
        summary=self.ready()
        reader=new_test_user(self.env,login='ni187_reader',groups='spx_tt_payroll.group_tt_payroll_user',
            company_id=self.env.company.id,company_ids=[(6,0,self.env.company.ids)])
        for method in ['action_load','action_verify','action_revision']:
            with self.assertRaises(AccessError):getattr(summary.with_user(reader),method)()
        with self.assertRaises(AccessError):summary.with_user(reader).write({'balance_bf':1})
        with self.assertRaises(AccessError):self.env['spx.tt.nis.summary'].with_user(reader).create({})
        company=self.env['res.company'].create({'name':'Other NI187','currency_id':self.env.ref('base.TTD').id})
        outsider=new_test_user(self.env,login='ni187_other',groups='spx_tt_payroll.group_tt_payroll_manager',
            company_id=company.id,company_ids=[(6,0,company.ids)])
        draft=self.summary()
        with self.assertRaises(AccessError):draft.with_context(allowed_company_ids=self.env.company.ids).company_id=company
        with self.assertRaises(AccessError):summary.with_user(outsider).read(['source'])
        with self.assertRaises(AccessError):summary.month_ids.with_user(outsider).read(['contributions'])
        with self.assertRaises(AccessError):summary.audit_ids.with_user(outsider).read(['details'])

    def test_original_template_maximum_months_and_overflow(self):
        with file_open('spx_tt_payroll/reports/forms/ni187.pdf','rb') as f:template=f.read()
        values=dict(name='QA',address='Synthetic address',number='123456',phone='5550123',start='2026-01-01',
            end='2027-12-31',count=1,balance=0,contributions=24000,penalty=0,interest=0,total=24000,
            declarant='QA',position='Tester',months=[dict(start=f'{year}-{month:02d}-01',end=f'{year}-{month:02d}-28',
                contributions=1000,penalty=0,interest=0,total=1000,count=1) for year in (2026,2027) for month in range(1,13)])
        pages=PdfReader(BytesIO(render_ni187(template,values)),strict=False).pages
        self.assertIn('2027/12/01',pages[1].extract_text())
        self.assertIn('24,000',pages[1].extract_text())
        with self.assertRaises(ValueError):render_ni187(template,dict(values,address='Long registered address '*100))
        with self.assertRaises(ValueError):render_ni187(template,dict(values,months=values['months']*2))

    def test_download_serves_frozen_two_page_pdf(self):
        self.regular()
        summary=self.ready()
        self.authenticate('admin','admin')
        response=self.url_open(summary.action_print()['url'])
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.content,base64.b64decode(summary.pdf_file))
        self.assertTrue(response.content.startswith(b'%PDF'))
