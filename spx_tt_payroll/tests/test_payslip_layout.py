"""Exercise real wkhtmltopdf output, page boundaries and unchanged payroll."""
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch
from lxml import html as lxml_html
from odoo.tests import tagged
from odoo.tests.common import HttpCase
from odoo.tools.pdf import PdfReader
from . import test_calculation_fixes as calculations
from ..models.calculation_security import INTERNAL
from ..models.payslip_layout import paginate_items, wrap_print_text


@tagged('post_install', '-at_install')
class TestPayslipLayout(HttpCase):
    new_run = calculations.TestCalculationFixes.new_run
    full_pay = calculations.TestCalculationFixes.full_pay

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.monthly = cls.env.ref('spx_tt_payroll.pay_frequency_monthly')
        cls.manager = cls.env.user
        cls.manager.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.employee = cls.env['hr.employee'].create({'name': 'Payslip QA Jose',
            'company_id': cls.env.company.id, 'birthday': '1980-01-01',
            'tt_payroll_status': 'active', 'tt_pay_type': 'monthly', 'tt_monthly_salary': 9500,
            'tt_pay_frequency_id': cls.monthly.id, 'tt_payment_method': 'cash',
            'tt_bir_number': 'TEST-BIR', 'tt_nis_number': 'TEST-NIS'})

    def pdf(self, lines):
        report = self.env.ref('spx_tt_payroll.action_report_tt_payroll_payslip_pdf')
        data, kind = report.with_context(force_report_rendering=True)._render_qweb_pdf(report, lines.ids)
        self.assertEqual(kind, 'pdf')
        pdf = PdfReader(BytesIO(data), strict=False)
        for page in pdf.pages:
            self.assertEqual(tuple(map(float, page.mediabox)), (0, 0, 612, 792))
        return pdf

    def test_salary_one_letter_page_and_no_internal_rate(self):
        run, line = self.full_pay()
        run.action_approve()
        before = line.read(['write_date', 'gross_pay', 'net_pay', 'locked_summary', 'locked_identity'])
        with patch.object(type(line), '_calculate_statutory_items', side_effect=AssertionError('Printing recalculated payroll')):
            pdf = self.pdf(line)
        self.assertEqual(len(pdf.pages), 1)
        text = ' '.join(pdf.pages[0].extract_text().split())
        self.assertIn('Approved - unpaid', text)
        self.assertIn('9,500.00', text)
        self.assertIn('31 Jan 2026', text)
        self.assertIn('Page 1 of 1', text)
        report = self.env.ref('spx_tt_payroll.action_report_tt_payroll_payslip_pdf')
        content, _ = report._render_qweb_html(report, line.ids)
        bodies, *_ = report._prepare_html(content, report_model=line._name)
        self.assertIn('.tt-document-title', bodies[0])
        tree = lxml_html.fromstring(content)
        wage_row = tree.xpath('//div[contains(@class,"tt-card")][1]//tbody/tr')[0]
        cells = wage_row.xpath('./td')
        self.assertFalse(cells[1].text_content().strip())
        self.assertFalse(cells[2].text_content().strip())
        self.assertEqual([node.text_content().strip() for node in tree.xpath(
            '//table[contains(@class,"tt-matrix")]/tbody/tr/th')], ['Current', 'YTD'])
        panel_titles = tree.xpath('//table[contains(@class,"tt-band")]//div[@class="tt-section-title"]/span[1]/text()')
        self.assertEqual(panel_titles, ['Hours / Wages', 'Additions', 'Taxes', 'Deductions', 'Loans'])
        self.assertEqual(before, line.read(['write_date', 'gross_pay', 'net_pay', 'locked_summary', 'locked_identity']))

    def test_batch_keeps_each_employee_on_separate_page(self):
        _, first = self.full_pay()
        self.employee = self.env['hr.employee'].create({
            'name': 'Second Payslip QA', 'company_id': self.env.company.id,
            'birthday': '1980-01-01', 'tt_payroll_status': 'active',
            'tt_pay_type': 'monthly', 'tt_monthly_salary': 9500,
            'tt_pay_frequency_id': self.monthly.id, 'tt_payment_method': 'cash',
            'tt_bir_number': 'TEST-BIR-SECOND', 'tt_nis_number': 'TEST-NIS-SECOND',
        })
        _, second = self.new_run()
        pdf = self.pdf(first | second)
        self.assertEqual(len(pdf.pages), 2)
        self.assertIn('Payslip QA Jose', pdf.pages[0].extract_text())
        self.assertNotIn('Second Payslip QA', pdf.pages[0].extract_text())
        self.assertIn('Second Payslip QA', pdf.pages[1].extract_text())
        self.assertNotIn('Payslip QA Jose', pdf.pages[1].extract_text())
        for page in pdf.pages:
            self.assertIn('Page 1 of 1', ' '.join(page.extract_text().split()))
            self.assertIn('DRAFT', ' '.join(page.extract_text().split()))

    def test_many_lines_continue_without_omission(self):
        _, line = self.full_pay()
        item = self.env.ref('spx_tt_payroll.pay_item_phone_allowance')
        self.env['spx.tt.payroll.run.item'].create([{'run_employee_id': line.id, 'pay_item_id': item.id,
            'description': 'QAITEM%03d Additional allowance with a long explanatory description' % n,
            'calculation_method': 'manual', 'manual_amount': 1, 'source': 'manual'} for n in range(23)])
        payload = line._get_payslip_report_values()
        pdf = self.pdf(line)
        self.assertEqual(len(pdf.pages), len(payload['print_pages']))
        text = '\n'.join(page.extract_text() for page in pdf.pages)
        for n in range(23):
            self.assertEqual(text.count('QAITEM%03d' % n), 1)
        self.assertEqual(text.count('Current / Year-to-date Summary'), 1)
        for index, page in enumerate(pdf.pages, 1):
            self.assertIn('Page %s of %s' % (index, len(pdf.pages)), ' '.join(page.extract_text().split()))

    def test_long_description_is_complete_and_amount_prints_once(self):
        description = 'Long reference ' + 'W' * 450
        item = SimpleNamespace(description=description, reference='REF' * 40, pay_item_id=SimpleNamespace(name='Fallback'))
        pages = paginate_items([item], 92)
        self.assertGreater(len(pages), 1)
        self.assertEqual(sum(row['show_amount'] for page in pages for row in page), 1)
        printed = ''.join(text for page in pages for row in page for text in row['lines'])
        self.assertEqual(printed.replace(' ', ''), (description + 'Ref: ' + item.reference).replace(' ', ''))
        self.assertTrue(all(sum(len(row['lines'])+1 for row in page) <= 10 for page in pages))
        self.assertTrue(wrap_print_text('', 92))

    def test_filled_sections_and_long_identity_fit_numbered_pages(self):
        self.employee.name = 'Payslip QA Alexandra Gabrielle Joseph-Campbell Long Name'
        self.employee.job_title = 'Senior Operations and Customer Service Coordinator'
        _, line = self.full_pay()
        for group_index, ref in enumerate(('regular_hours', 'phone_allowance', 'other_deduction', 'loan')):
            item = self.env.ref('spx_tt_payroll.pay_item_' + ref)
            # Synthetic generated wages exercise the layout without exposing
            # an edit path for automatic wages in the actual application.
            self.env['spx.tt.payroll.run.item'].with_context(tt_payroll_internal_write=INTERNAL).create([{
                'run_employee_id': line.id, 'pay_item_id': item.id,
                'description': 'QA%d%02d Detailed payroll item with explanation' % (group_index, n),
                'reference': 'TEST REFERENCE %02d' % n,
                'calculation_method': 'manual', 'manual_amount': 1, 'source': 'manual',
            } for n in range(7)])
        payload = line._get_payslip_report_values()
        pdf = self.pdf(line)
        self.assertEqual(len(pdf.pages), len(payload['print_pages']))
        text = '\n'.join(page.extract_text() for page in pdf.pages)
        for group_index, ref in enumerate(('regular_hours', 'phone_allowance', 'other_deduction', 'loan')):
            for n in range(7):
                self.assertEqual(text.count('QA%d%02d' % (group_index, n)), 1)
        for index, page in enumerate(pdf.pages, 1):
            self.assertIn('Page %s of %s' % (index, len(pdf.pages)), ' '.join(page.extract_text().split()))

    def test_hourly_rate_and_hours_remain_visible(self):
        self.employee.write({'tt_pay_type': 'hourly', 'tt_hourly_rate': 50})
        _, line = self.full_pay()
        pdf = self.pdf(line)
        self.assertEqual(len(pdf.pages), 1)
        self.assertIn('50.00', pdf.pages[0].extract_text())
        self.assertIn('{:,.2f}'.format(line.scheduled_hours), pdf.pages[0].extract_text())
