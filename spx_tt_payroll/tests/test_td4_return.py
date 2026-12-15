"""Annual source reconciliation, actual Ministry PDF, exports and history."""
import base64
import calendar
from datetime import date
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from odoo.tests import tagged
from odoo.tests.common import HttpCase, new_test_user
from odoo.exceptions import AccessError, UserError
from odoo.tools import file_open
from odoo.tools.pdf import PdfReader
from . import test_supplement as supplements
from ..models.td4_return import bir_number, csv_text, _INTERNAL
from ..reports.td4_pdf import FIELD_MAP, _field_name


@tagged('post_install', '-at_install')
class TestTD4Return(HttpCase):
    regular = supplements.TestPayrollSupplement.regular
    supplement = supplements.TestPayrollSupplement.supplement
    complete = supplements.TestPayrollSupplement.complete

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.env.company.currency_id = cls.env.ref('base.TTD')
        cls.employee = cls.env['hr.employee'].create({
            'name': 'TD4 QA TEST ONLY', 'birthday': '1980-01-01',
            'company_id': cls.env.company.id, 'tt_payroll_status': 'active',
            'tt_pay_type': 'monthly', 'tt_monthly_salary': 9500,
            'tt_pay_frequency_id': cls.env.ref('spx_tt_payroll.pay_frequency_monthly').id,
            'tt_payment_method': 'cash', 'tt_bir_number': '1234567', 'tt_nis_number': '012345678',
            'private_street': '1 Synthetic Test Street', 'private_city': 'Port of Spain',
            'private_country_id': cls.env.ref('base.tt').id})

    def annual(self, **values):
        return self.env['spx.tt.td4.return'].create(dict({
            'income_year': 2026, 'employer_name': 'QA PAYROLL TEST ONLY',
            'employer_address': '2 Synthetic Street\nPort of Spain',
            'employer_bir': '7654321', 'employer_paye': 'PYE-12345678'}, **values))

    def verify(self, certificate, **values):
        certificate.write(dict({
            'td1_deductions': 90000, 'weeks_employed': 4, 'hs_high_weeks': 4,
            'verification_note': 'Synthetic annual evidence: verified Income, identity, TD1, actual employment/HS weeks and classifications.',
            'evidence': base64.b64encode(b'SYNTHETIC QA ONLY - not a filing or tax determination'),
            'evidence_name': 'synthetic-annual-evidence.txt'}, **values))
        certificate.with_context(bin_size=True).action_verify()

    def ready(self):
        run, payroll = self.regular()
        run.action_mark_paid()
        report = self.annual(rounding_reference='Synthetic test of cents format; not IRD confirmation')
        report.action_load_payroll()
        self.verify(report.line_ids)
        report.action_finalize()
        return report, run, payroll

    def test_source_totals_supplement_and_frozen_native_address(self):
        run, original = self.regular()
        run.action_mark_paid()
        self.employee.private_street = 'Changed after approval'
        extra, line, _item = self.supplement(run, 500)
        self.complete(extra, line)
        report = self.annual()
        report.action_load_payroll()
        cert = report.line_ids
        self.assertEqual(cert.source_gross, 9500)
        self.assertIn('1 Synthetic Test Street', cert.employee_address)
        extra.action_mark_paid()
        with self.assertRaises(UserError): self.verify(cert)
        report.action_load_payroll()
        cert = report.line_ids
        self.assertEqual(cert.source_gross, 10000)
        self.assertAlmostEqual(cert.paye, original.paye_amount+line.paye_amount, places=2)
        self.assertEqual(cert.hs, 33)
        self.assertEqual(cert.employer_fund, 0)  # Never populate employer NIS here.
        self.assertEqual(cert.td1_deductions, 0)  # Never populate payroll deductions here.
        self.verify(cert)
        report.action_finalize()
        self.assertEqual(report.state, 'ready')

    def test_official_template_fields_editable_and_print_are_complete(self):
        report, run, payroll = self.ready()
        editable = report.line_ids._pdf(True)
        fixed = report.line_ids._pdf(False)
        with file_open('spx_tt_payroll/reports/forms/td4.pdf', 'rb') as stream:
            original = PdfReader(stream, strict=False)
            original_content = original.pages[0].get_contents().get_data()
            original_fields = {_field_name(a.get_object()) for a in original.pages[0]['/Annots']}
            original_image = next(iter(original.pages[0]['/Resources']['/XObject'].values())).get_object().get_data()
        reader = PdfReader(BytesIO(editable), strict=False)
        self.assertEqual(original_fields, set(FIELD_MAP))
        self.assertEqual(reader.pages[0].get_contents().get_data(), original_content)
        image = next(iter(reader.pages[0]['/Resources']['/XObject'].values())).get_object().get_data()
        self.assertEqual(image, original_image)  # Ministry form artwork is byte-for-byte preserved.
        widgets = {_field_name(a.get_object()): a.get_object() for a in reader.pages[0]['/Annots']}
        self.assertEqual(len(widgets), 27)
        self.assertEqual(widgets['Employees BIR File Number']['/V'], '0001234567')
        self.assertEqual(widgets['Employees NIS Number']['/V'], '012345678')
        self.assertEqual(widgets['Year']['/V'], '2026')
        self.assertEqual(widgets['year2']['/V'], '2026')
        for widget in widgets.values():
            self.assertFalse(int(widget.get('/Ff', 0)) & 1)
            self.assertTrue(widget['/AP']['/N'].get_data())
            font = widget['/AP']['/N']['/Resources']['/Font']['/F1']
            self.assertEqual(font['/BaseFont'], '/Helvetica')
        print_reader = PdfReader(BytesIO(fixed), strict=False)
        self.assertFalse(print_reader.pages[0].get('/Annots'))
        self.assertNotIn('/AcroForm', print_reader.trailer['/Root'])
        self.assertIn('9500.00', print_reader.pages[0].extract_text())
        self.assertEqual(tuple(print_reader.pages[0].mediabox), (0, 0, 576, 360))

    def test_csv_27_columns_identifiers_deductions_and_rounding(self):
        report, run, payroll = self.ready()
        row = report._csv().decode().strip().split(',')
        self.assertEqual(len(row), 27)
        self.assertEqual(row[:4], ['2026', '0007654321', 'PYE-12345678', '0001234567'])
        self.assertEqual(row[7], '90000.00')
        self.assertEqual(row[16], '9500.00')
        self.assertEqual(row[17], '0.00')
        self.assertEqual(row[20], '488.00')
        self.assertEqual(row[21], '407.48')
        self.assertEqual(row[22:], ['4', '4', '0', '33.00', 'Income'])
        revision = self.env['spx.tt.td4.return'].browse(report.action_revision()['res_id'])
        revision.write({'revision_reason': 'Synthetic format review', 'rounding': 'whole'})
        revision.line_ids.action_verify()
        revision.action_finalize()
        self.assertEqual(revision._csv().decode().strip().split(',')[21], '407')
        self.assertEqual(report._csv().decode().strip().split(',')[21], '407.48')

    def test_missing_identity_evidence_weeks_and_reconciliation_block_verification(self):
        run, _payroll = self.regular()
        run.action_mark_paid()
        report = self.annual()
        report.action_load_payroll()
        cert = report.line_ids
        for values in ({'employee_bir': '1111111'}, {'employee_address': ''},
                       {'employee_nis': '123'}, {'weeks_employed': 0}, {'weeks_employed': 53},
                       {'hs_high_weeks': 3}, {'commission': 10}, {'evidence': False},
                       {'verification_note': ''}, {'employer_fund': -1}):
            with self.assertRaises(UserError), self.cr.savepoint():
                self.verify(cert, **values)
        self.assertFalse(cert.verified_at)
        self.verify(cert)
        with self.assertRaises(UserError): cert.write({'remuneration': 8000})
        with self.assertRaises(UserError): cert.unlink()

    def test_unpaid_empty_and_unverified_cannot_export(self):
        run, payroll = self.regular()
        empty = self.annual()
        empty.action_load_payroll()
        self.assertFalse(empty.line_ids)
        with self.assertRaises(UserError): empty.action_finalize()
        report = self.annual(source_scope='completed')
        report.action_load_payroll()
        self.assertEqual(report.line_ids.source_gross, 9500)
        self.verify(report.line_ids)
        with self.assertRaises(UserError): report.action_finalize()
        for action in (report.action_csv, report.action_editable_pdfs, report.action_print_pdfs):
            with self.assertRaises(UserError): action()
        self.assertEqual(run.state, 'approved')

    def test_locked_certificates_revisions_and_changed_source_preserve_payroll(self):
        report, run, payroll = self.ready()
        before = payroll._payslip_summary_values()
        with self.assertRaises(UserError): report.write({'employer_bir': '3456789'})
        with self.assertRaises(UserError): report.line_ids.write({'source_gross': 1})
        with self.assertRaises(UserError): report.audit_ids[0].write({'description': 'tampered'})
        with self.assertRaises(UserError): report.unlink()
        revision = self.env['spx.tt.td4.return'].browse(report.action_revision()['res_id'])
        self.assertFalse(revision.line_ids.verified_at)
        revision.line_ids.write({'employee_address': 'Corrected synthetic address'})
        revision.line_ids.action_verify()
        with self.assertRaises(UserError): revision.action_finalize()  # reason mandatory
        revision.revision_reason = 'Corrected annual residential address from evidence'
        revision.action_finalize()
        self.assertNotEqual(revision.line_ids.employee_address, report.line_ids.employee_address)
        self.assertEqual(payroll._payslip_summary_values(), before)
        extra, line, item = self.supplement(run, 100)
        self.complete(extra, line)
        extra.action_mark_paid()
        for old in (report, revision):
            with self.assertRaises(UserError): old.action_print_pdfs()
            self.assertEqual(old.gross_total, 9500)

    def test_opening_only_employee_and_overlap_guard(self):
        employee = self.env['hr.employee'].create({'name': 'Opening Only QA', 'company_id': self.env.company.id})
        profile = self.env['spx.tt.employee.statutory.profile'].create({
            'employee_id': employee.id, 'opening_ytd_year': 2026, 'opening_ytd_date': '2026-01-31',
            'opening_period_count': 1, 'opening_gross': 1000, 'opening_taxable_earnings': 1000,
            'opening_paye': 20, 'opening_employee_nis': 40, 'opening_health_surcharge': 33})
        report = self.annual()
        report.action_load_payroll()
        cert = report.line_ids
        self.assertEqual(cert.employee_id, employee)
        self.assertEqual(cert.source_gross, 1000)
        self.assertEqual(cert.paye, 20)
        self.assertFalse(cert.employee_bir)
        cert.write({'employee_bir': '2345678', 'employee_address': '3 Test Street'})
        self.verify(cert)
        report.action_finalize()
        profile.opening_gross = 1200
        with self.assertRaises(UserError): report.action_print_pdfs()
        run, line = self.regular()
        run.action_mark_paid()
        self.env['spx.tt.employee.statutory.profile'].create({
            'employee_id': self.employee.id, 'opening_ytd_year': 2026,
            'opening_ytd_date': '2026-01-31', 'opening_gross': 9500})
        with self.assertRaises(UserError): self.annual().action_load_payroll()

    def test_multiple_certificates_zip_and_duplicate_bir(self):
        report, run, payroll = self.ready()
        action = report.action_editable_pdfs()
        record = self.env['spx.tt.td4.download'].search([], order='id desc', limit=1)
        with ZipFile(BytesIO(base64.b64decode(record.data))) as archive:
            self.assertEqual(archive.namelist(), ['TD4_2026_0001234567.pdf'])
            self.assertTrue(PdfReader(BytesIO(archive.read(archive.namelist()[0]))).get_fields())
        self.assertIn('/web/content?', action['url'])

        # Use genuine annual source records for the second employee. A copied
        # certificate without an annual source is now rejected during verification.
        second_employee = self.env['hr.employee'].create({'name': 'Second TD4 QA', 'company_id': self.env.company.id})
        self.env['spx.tt.employee.statutory.profile'].create({
            'employee_id': second_employee.id, 'opening_ytd_year': 2026,
            'opening_ytd_date': '2026-12-31', 'opening_gross': 1000, 'opening_taxable_earnings': 1000})
        revision = self.env['spx.tt.td4.return'].browse(report.action_revision()['res_id'])
        revision.revision_reason = 'Synthetic multi-employee export'
        cert = revision.line_ids.filtered(lambda line: line.employee_id == second_employee)
        cert.write({'employee_bir': '1234567', 'employee_address': '2 Synthetic Test Street'})
        self.verify(cert, hs_high_weeks=0)
        revision.line_ids.filtered(lambda line: line != cert).action_verify()
        with self.assertRaisesRegex(UserError, 'same BIR'): revision.action_finalize()
        corrected = self.env[revision._name].browse(revision.action_revision()['res_id'])
        corrected.revision_reason = 'Correct second synthetic BIR'
        corrected.line_ids.filtered(lambda line: line.employee_id == second_employee).employee_bir = '2345678'
        for line in corrected.line_ids:
            line.action_verify()
        corrected.action_finalize()
        corrected.action_editable_pdfs()
        record = self.env['spx.tt.td4.download'].search([], order='id desc', limit=1)
        with ZipFile(BytesIO(base64.b64decode(record.data))) as archive:
            self.assertEqual(set(archive.namelist()), {'TD4_2026_0001234567.pdf', 'TD4_2026_0002345678.pdf'})

    def test_access_rpc_spoofing_company_and_private_downloads(self):
        report, run, payroll = self.ready()
        reader = new_test_user(self.env, login='td4_reader', groups='spx_tt_payroll.group_tt_payroll_user',
            company_id=self.env.company.id, company_ids=[(6, 0, self.env.company.ids)])
        with self.assertRaises(AccessError): report.with_user(reader).action_revision()
        with self.assertRaises(AccessError): self.env['spx.tt.td4.line'].with_context(tt_td4=True).create({'return_id': report.id})
        with self.assertRaises(UserError): report.with_context(tt_td4=True).write({'state': 'draft'})
        with self.assertRaises(AccessError): self.env['spx.tt.td4.audit'].create({'return_id': report.id})
        report.action_editable_pdfs()
        download = self.env['spx.tt.td4.download'].search([], order='id desc', limit=1)
        with self.assertRaises(AccessError): download.with_user(reader).read(['data'])
        self.assertEqual(report.with_user(reader)._csv(), report._csv())
        other = self.env['res.company'].create({'name': 'Other TD4 Company', 'currency_id': self.env.ref('base.TTD').id})
        cross = self.env['spx.tt.td4.return'].with_company(other).create({
            'company_id': other.id, 'income_year': 2026, 'employer_name': 'Other QA', 'employer_address': 'Other test address'})
        with self.assertRaises(AccessError): cross.with_user(reader).read(['employer_bir'])

    def test_paye_excluded_income_is_not_automatically_approved_benefit(self):
        run, payroll = self.regular()
        run.action_mark_paid()
        extra, line, item = self.supplement(run, 100)
        item.exclude_from_paye = True
        self.complete(extra, line)
        extra.action_mark_paid()
        report = self.annual()
        report.action_load_payroll()
        cert = report.line_ids
        self.assertEqual(cert.source_excluded, 100)
        self.assertEqual(cert.travel_dispensation, 0)
        self.assertEqual(cert.remuneration, 9600)
        self.verify(cert, remuneration=9500, travel_dispensation=100)
        report.action_finalize()
        self.assertEqual(cert.gross_earnings+cert.travel_dispensation, cert.source_gross)

    def test_identity_sanitization_and_csv_confirmation(self):
        self.assertEqual(bir_number('1234567'), '0001234567')
        self.assertEqual(csv_text('Building 1,\n"Main Street"'), 'Building 1 Main Street')
        with self.assertRaises(UserError): csv_text('=SUM(1)')
        with self.assertRaises(UserError): bir_number('١٢٣٤٥٦٧')
        run, line = self.regular()
        run.action_mark_paid()
        report = self.annual()
        report.action_load_payroll()
        self.verify(report.line_ids)
        report.action_finalize()
        with self.assertRaises(UserError): report.action_csv()
        self.assertTrue(report.action_print_pdfs())

    def test_long_identity_blocks_print_instead_of_truncating(self):
        run, payroll = self.regular()
        run.action_mark_paid()
        report = self.annual()
        report.action_load_payroll()
        self.verify(report.line_ids, employee_address='Extremely long address ' * 100)
        with self.assertRaises(UserError): report.action_finalize()
        self.assertEqual(report.state, 'draft')


    def test_report_never_recalculates_and_legacy_identity_needs_review(self):
        run, payroll = self.regular()
        run.action_mark_paid()
        # Upgrade-era record: identity was never stored by that earlier version.
        payroll.flush_recordset(['locked_identity'])
        self.env.cr.execute('UPDATE spx_tt_payroll_run_employee SET locked_identity = NULL WHERE id = %s', [payroll.id])
        payroll.invalidate_recordset(['locked_identity'])
        self.assertFalse(payroll.locked_identity)
        report = self.annual()
        before = payroll.read(['write_date', 'locked_summary', 'gross_pay', 'total_deductions', 'net_pay'])
        with patch.object(type(payroll), '_calculate_statutory_items', side_effect=AssertionError('Recalculation')):
            report.action_load_payroll()
            certificate = report.line_ids
            self.assertEqual(certificate.employee_name, self.employee.name)
            self.assertFalse(certificate.employee_bir)
            self.assertIn('Historical statutory identity', certificate.source_checks)
        self.assertEqual(payroll.read(['write_date', 'locked_summary', 'gross_pay', 'total_deductions', 'net_pay']), before)

    def test_full_year_paid_payroll_reconciles_to_52_contribution_weeks(self):
        saved_paye = 0
        for month in range(1, 13):
            start = date(2026, month, 1)
            end = date(2026, month, calendar.monthrange(2026, month)[1])
            run, payroll = self.regular(start=str(start), end=str(end))
            run.action_mark_paid()
            saved_paye += payroll.paye_amount
        report = self.annual(rounding_reference='Synthetic cents-format test')
        report.action_load_payroll()
        certificate = report.line_ids
        self.assertEqual(certificate.source_gross, 114000)
        self.assertEqual(certificate.nis, 6344)
        self.assertEqual(certificate.hs, 429)
        self.assertAlmostEqual(certificate.paye, saved_paye, places=2)
        self.verify(certificate, weeks_employed=52, hs_high_weeks=52)
        report.action_finalize()
        row = report._csv().decode().strip().split(',')
        self.assertEqual(row[16], '114000.00')
        self.assertEqual(row[20], '6344.00')
        self.assertEqual(row[22:26], ['52', '52', '0', '429.00'])

    def test_mixed_health_rates_from_verified_annual_opening_records(self):
        profile = self.env['spx.tt.employee.statutory.profile'].create({
            'employee_id': self.employee.id, 'opening_ytd_year': 2026,
            'opening_ytd_date': '2026-12-31', 'opening_gross': 10000,
            'opening_taxable_earnings': 10000, 'opening_employee_nis': 400,
            'opening_health_surcharge': 213})
        report = self.annual(rounding_reference='Synthetic mixed-rate test')
        report.action_load_payroll()
        certificate = report.line_ids
        certificate.write({'employee_bir': '1234567', 'employee_address': '1 Test Street'})
        self.verify(certificate, weeks_employed=30, hs_high_weeks=20, hs_low_weeks=10)
        report.action_finalize()
        self.assertEqual(certificate.hs_weeks, 30)
        self.assertEqual(report._csv().decode().strip().split(',')[22:26], ['30', '20', '10', '213.00'])

    def test_legacy_opening_taxable_balance_cannot_be_reported_as_zero_gross(self):
        profile = self.env['spx.tt.employee.statutory.profile'].create({
            'employee_id': self.employee.id, 'opening_ytd_year': 2026,
            'opening_ytd_date': '2026-12-31', 'opening_taxable_earnings': 1000})
        report = self.annual()
        with self.assertRaises(UserError): report.action_load_payroll()
        self.assertFalse(report.line_ids)
        profile.opening_gross = 1000
        report.action_load_payroll()
        self.assertEqual(report.line_ids.source_gross, 1000)

    def test_historical_certificate_currency_is_not_relabelled(self):
        report, run, payroll = self.ready()
        self.env.company.currency_id = self.env.ref('base.USD')
        self.assertEqual(report.currency_id.name, 'TTD')
        self.assertEqual(report.line_ids.currency_id.name, 'TTD')
        with self.assertRaises(UserError): report.action_print_pdfs()

    def test_http_downloads_are_real_pdf_files(self):
        report, run, payroll = self.ready()
        reader = new_test_user(self.env, login='td4_download_reader', password='report-test',
            groups='spx_tt_payroll.group_tt_payroll_user', company_id=self.env.company.id,
            company_ids=[(6, 0, self.env.company.ids)])
        action = report.line_ids.with_user(reader).action_editable_pdf()
        self.authenticate('td4_download_reader', 'report-test')
        response = self.url_open(action['url'])
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'%PDF-'))
        self.assertEqual(len(PdfReader(BytesIO(response.content), strict=False).pages), 1)

    def test_context_defaults_cannot_forge_verification(self):
        for name,value in [('state','ready'),('source_hash','forged'),('finalized_by',self.env.user.id)]:
            with self.assertRaises(UserError):
                self.env['spx.tt.td4.return'].with_context(**{'default_'+name:value}).create({})
        run,line=self.regular()
        run.action_mark_paid()
        report=self.annual()
        report.with_context(default_verified_at='2026-01-31 12:00:00',default_verified_by=self.env.user.id,default_td1_deductions=999999).action_load_payroll()
        self.assertFalse(report.line_ids.verified_at)
        self.assertFalse(report.line_ids.verified_by)
        self.assertEqual(report.line_ids.td1_deductions,0)
        other=self.env['res.company'].create({'name':'Unauthorized TD4 scope','currency_id':self.env.ref('base.TTD').id})
        draft=self.annual()
        with self.assertRaises(AccessError),self.env.cr.savepoint():
            draft.with_context(allowed_company_ids=self.env.company.ids).company_id=other
