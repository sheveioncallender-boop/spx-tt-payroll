"""Mixed annual certificates reconcile to saved payroll without changing it."""
import base64
from io import BytesIO
from zipfile import ZipFile
from unittest.mock import patch

from odoo.tests import tagged
from odoo.tests.common import TransactionCase, Form, new_test_user
from odoo.exceptions import AccessError, UserError
from odoo.tools import file_open
from odoo.tools.pdf import PdfReader
from . import test_td4_return as annual_tests
from ..models.td4_return import SOURCE_KEYS, _INTERNAL
from ..reports.td4_pdf import FIELD_MAP, _field_name


@tagged('post_install', '-at_install')
class TestTD4Types(TransactionCase):
    annual = annual_tests.TestTD4Return.annual
    verify = annual_tests.TestTD4Return.verify

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.env.company.currency_id = cls.env.ref('base.TTD')
        cls.employee = cls.env['hr.employee'].create({'name': 'Mixed TD4 QA TEST ONLY', 'company_id': cls.env.company.id})
        cls.profile = cls.env['spx.tt.employee.statutory.profile'].create({
            'employee_id': cls.employee.id, 'opening_ytd_year': 2026, 'opening_ytd_date': '2026-12-31',
            'opening_gross': 1000, 'opening_taxable_earnings': 900,
            'opening_paye': 20, 'opening_employee_nis': 40, 'opening_health_surcharge': 33})

    def loaded(self):
        report = self.annual(rounding_reference='QA ONLY - not IRD confirmation')
        report.action_load_payroll()
        report.line_ids.write({'employee_bir': '1234567', 'employee_nis': '012345678',
                               'employee_address': '1 Synthetic Street Port of Spain'})
        return report

    def wizard(self, report, **values):
        action = report.line_ids[0].action_allocate_types()
        wizard = self.env[action['res_model']].browse(action['res_id'])
        wizard.write(dict({'pension_gross': 200, 'pension_paye': 5,
                           'severance_gross': 300, 'severance_paye': 10, 'severance_excluded': 100,
                           'reason': 'Synthetic split of recorded income; no tax determination.',
                           'evidence': base64.b64encode(b'QA ALLOCATION ONLY'), 'evidence_name': 'qa-allocation.txt'}, **values))
        return wizard

    def finalized(self):
        report = self.loaded()
        self.wizard(report).action_apply()
        for line in report.line_ids:
            self.verify(line, td1_deductions=0, weeks_employed=4 if line.certificate_type == 'Income' else 0,
                        hs_high_weeks=4 if line.certificate_type == 'Income' else 0)
        report.action_finalize()
        return report

    def test_mixed_types_reconcile_and_export_27_columns(self):
        before = self.profile.read()[0]
        report = self.finalized()
        self.assertEqual((report.employee_count, report.certificate_count), (1, 3))
        self.assertEqual((report.gross_total, report.paye_total, report.hs_total), (1000, 20, 33))
        rows = [row.split(',') for row in report._csv().decode().splitlines()]
        self.assertEqual({row[-1] for row in rows}, {'Income', 'Pension', 'Severance'})
        self.assertTrue(all(len(row) == 27 for row in rows))
        self.assertEqual(sum(float(row[16]) for row in rows), 1000)
        self.assertEqual(self.profile.read()[0], before)
        report._validate_allocations()

    def test_original_templates_editable_printable_and_unique_filenames(self):
        report = self.finalized()
        for line in report.line_ids:
            editable = PdfReader(BytesIO(line._pdf(True)), strict=False)
            fixed = PdfReader(BytesIO(line._pdf(False)), strict=False)
            widgets = {_field_name(ref.get_object()): ref.get_object() for ref in editable.pages[0]['/Annots']}
            self.assertEqual(set(widgets), set(FIELD_MAP))
            self.assertEqual(widgets['9 GROSS EARNINGS 38 0 1']['/V'], f'{line.source_gross:.2f}')
            self.assertTrue(all(widget['/AP']['/N'].get_data() for widget in widgets.values()))
            self.assertTrue(all(not int(widget.get('/Ff', 0)) & 1 for widget in widgets.values()))
            self.assertFalse(fixed.pages[0].get('/Annots'))
            self.assertNotIn('/AcroForm', fixed.trailer['/Root'])
            if line.certificate_type == 'Pension':
                self.assertIn(line.certificate_type.upper(), editable.pages[0].extract_text())
                self.assertIn(line.certificate_type.upper(), fixed.pages[0].extract_text())
            template = 'td4_severance.pdf' if line.certificate_type == 'Severance' else 'td4.pdf'
            with file_open('spx_tt_payroll/reports/forms/' + template, 'rb') as stream:
                original = PdfReader(stream, strict=False)
                if line.certificate_type != 'Pension':
                    # The official SEVERANCE label uses an embedded encoding
                    # that older PyPDF2 cannot extract as Unicode. Preserve its
                    # original page content exactly instead of guessing glyphs.
                    self.assertEqual(editable.pages[0].get_contents().get_data(), original.pages[0].get_contents().get_data())
                images = [obj.get_object().get_data() for obj in original.pages[0]['/Resources']['/XObject'].values() if obj.get_object().get('/Subtype') == '/Image']
            actual = [obj.get_object().get_data() for obj in editable.pages[0]['/Resources']['/XObject'].values() if obj.get_object().get('/Subtype') == '/Image']
            self.assertEqual(images, actual)
        with patch.object(type(report), '_download', lambda self, content, filename: content):
            content = report.action_editable_pdfs()
        archive = ZipFile(BytesIO(content))
        self.assertEqual(len(set(archive.namelist())), 3)
        self.assertIn('TD4_2026_0001234567_Pension.pdf', archive.namelist())
        self.assertIn('TD4_2026_0001234567_Severance.pdf', archive.namelist())

    def test_evidence_required_and_retained_after_transient_cleanup(self):
        report = self.loaded()
        wizard = self.wizard(report, reason=' ')
        with self.assertRaises(UserError): wizard.action_apply()
        wizard.reason = 'QA records checked'
        wizard.evidence = False
        with self.assertRaises(UserError): wizard.action_apply()
        wizard.evidence = base64.b64encode(b'Permanent QA evidence')
        wizard.action_apply()
        audit = report.audit_ids[:1]
        wizard.unlink()
        self.assertEqual(base64.b64decode(audit.evidence), b'Permanent QA evidence')
        self.assertEqual(audit.details['before']['Income']['gross'], 1000)
        self.assertEqual(audit.details['after']['Pension']['gross'], 200)
        with self.assertRaises(UserError): audit.write({'evidence': False})
        with self.assertRaises(UserError): audit.unlink()

    def test_excess_gross_and_deductions_and_invalid_values_blocked(self):
        report = self.loaded()
        for values in ({'pension_gross': 1001}, {'pension_paye': 21}, {'pension_nis': 41},
                       {'pension_hs': 34}, {'pension_excluded': 101}, {'pension_other': 1},
                       {'pension_employer_other': 1}, {'pension_gross': -1},
                       {'pension_gross': float('nan')}, {'pension_gross': float('inf')}):
            with self.subTest(values=values), self.env.cr.savepoint():
                with self.assertRaises(UserError):
                    wizard = self.wizard(report, **values)
                    wizard.action_apply()
                self.assertEqual(len(report.line_ids), 1)

    def test_excluded_amount_cannot_exceed_type_gross(self):
        report = self.loaded()
        with self.assertRaises(UserError):
            self.wizard(report, severance_gross=50).action_apply()

    def test_pure_pension_or_severance_needs_no_employment_weeks(self):
        for kind in ('pension', 'severance'):
            report = self.loaded()
            wizard = self.wizard(report, pension_gross=0, pension_paye=0,
                                 severance_gross=0, severance_paye=0, severance_excluded=0)
            wizard.write({kind+'_'+key: report.line_ids['source_'+key] for key in SOURCE_KEYS})
            wizard.action_apply()
            self.verify(report.line_ids, weeks_employed=0)
            report.action_finalize()
            self.assertEqual(report.line_ids.certificate_type, kind.title())
            self.assertEqual(report.employee_count, 1)

    def test_income_still_requires_weeks_and_hs_still_reconciles(self):
        report = self.loaded()
        with self.assertRaises(UserError): self.verify(report.line_ids, weeks_employed=0)
        self.wizard(report, pension_hs=8.25).action_apply()
        pension = report.line_ids.filtered(lambda line: line.certificate_type == 'Pension')
        with self.assertRaises(UserError): self.verify(pension, weeks_employed=0, hs_high_weeks=0)
        self.verify(pension, weeks_employed=0, hs_high_weeks=1)

    def test_verified_and_ready_allocations_locked_revision_preserves_types(self):
        report = self.finalized()
        pdfs = {line.certificate_type: line._pdf(False) for line in report.line_ids}
        with self.assertRaises(UserError): report.line_ids[0].action_allocate_types()
        with self.assertRaises(UserError): report.line_ids[0].write({'certificate_type': 'Pension'})
        action = report.action_revision()
        revision = self.env[report._name].browse(action['res_id'])
        self.assertEqual(set(revision.line_ids.mapped('certificate_type')), {'Income', 'Pension', 'Severance'})
        self.assertFalse(any(revision.line_ids.mapped('verified_at')))
        revision._validate_allocations()
        self.wizard(revision, pension_gross=250).action_apply()
        self.assertEqual(report.state, 'ready')
        self.assertEqual({line.certificate_type: line.source_gross for line in report.line_ids}, {'Income': 500, 'Pension': 200, 'Severance': 300})
        # Compare values/artwork instead of generated PDF creation timestamps.
        for line in report.line_ids:
            self.assertEqual(PdfReader(BytesIO(pdfs[line.certificate_type])).pages[0].extract_text(),
                             PdfReader(BytesIO(line._pdf(False))).pages[0].extract_text())

    def test_changed_sources_block_allocation_and_revision_resets_types(self):
        report = self.loaded()
        wizard = self.wizard(report)
        self.profile.opening_gross = 1100
        with self.assertRaises(UserError): wizard.action_apply()
        report.action_load_payroll()
        self.wizard(report).action_apply()
        self.profile.opening_gross = 1200
        action = report.action_revision()
        revision = self.env[report._name].browse(action['res_id'])
        self.assertEqual(revision.line_ids.certificate_type, 'Income')
        self.assertEqual(revision.line_ids.source_gross, 1200)

    def test_defaults_cannot_inject_verified_certificates(self):
        report = self.loaded()
        wizard = self.wizard(report)
        wizard.with_context(default_verified_by=self.env.user.id, default_verified_at='2026-12-01 00:00:00',
                            default_certificate_type='Severance').action_apply()
        self.assertFalse(any(report.line_ids.mapped('verified_at')))
        self.assertFalse(any(report.line_ids.mapped('verified_by')))
        self.assertEqual(set(report.line_ids.mapped('certificate_type')), {'Income', 'Pension', 'Severance'})

    def test_reader_and_cross_company_cannot_allocate(self):
        report = self.loaded()
        reader = new_test_user(self.env, login='td4_types_reader', groups='spx_tt_payroll.group_tt_payroll_user',
                               company_id=self.env.company.id)
        with self.assertRaises(AccessError): report.line_ids.with_user(reader).action_allocate_types()
        company = self.env['res.company'].create({'name': 'Other TD4 QA', 'currency_id': self.env.ref('base.TTD').id})
        wizard = self.wizard(report)
        with self.assertRaises(AccessError): wizard.with_context(allowed_company_ids=[company.id]).action_apply()

    def test_native_form_and_duplicate_identity_guard(self):
        report = self.loaded()
        action = report.line_ids.action_allocate_types()
        wizard = self.env[action['res_model']].browse(action['res_id'])
        wizard.evidence_name = 'qa.txt'
        with Form(wizard) as form:
            form.pension_gross = 200
            form.reason = 'Native Odoo form QA'
            form.evidence = base64.b64encode(b'QA evidence')
        self.assertEqual(wizard.income_gross, 800)
        wizard.action_apply()
        pension = report.line_ids.filtered(lambda line: line.certificate_type == 'Pension')
        pension.employee_bir = '2345678'
        for line in report.line_ids:
            self.verify(line, weeks_employed=4 if line.certificate_type == 'Income' else 0,
                        hs_high_weeks=4 if line.certificate_type == 'Income' else 0)
        with self.assertRaises(UserError): report.action_finalize()
