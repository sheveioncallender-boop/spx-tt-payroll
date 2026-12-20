"""Reconcile stored hours and payroll earnings through the normal report actions."""
import base64
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from lxml import etree
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tests.common import HttpCase
from odoo.tools.pdf import PdfReader

from .test_calculation_fixes import TestCalculationFixes
from .test_earnings_history import TestEarningsHistory
from .test_supplement import TestPayrollSupplement


@tagged('post_install', '-at_install')
class TestAttendanceReconciliation(HttpCase):
    new_run = TestCalculationFixes.new_run
    clockings = TestCalculationFixes._january_clockings
    regular = TestPayrollSupplement.regular
    supplement = TestPayrollSupplement.supplement
    complete = TestPayrollSupplement.complete
    second_employee = TestEarningsHistory.second_employee

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('spx_tt_payroll.group_tt_payroll_manager')
        cls.monthly = cls.env.ref('spx_tt_payroll.pay_frequency_monthly')

    def setUp(self):
        super().setUp()
        self.second_employee('Hours QA')

    def report(self, **values):
        return self.env['spx.tt.payroll.reporting'].create(dict({
            'report_kind': 'attendance_pay', 'date_from': '2026-01-01', 'date_to': '2026-01-31'}, **values))

    def test_paid_salary_adjustments_and_supplement(self):
        run, line = self.regular(hours=165)
        run.action_mark_paid()
        extra, employee, _item = self.supplement(run, 500)
        self.complete(extra, employee)
        data = self.report()._report_data()
        salary, supplement = data['rows']
        self.assertEqual(salary['adjustment_hours'], 165)
        self.assertEqual(salary['payable_hours'], 160)
        self.assertEqual(salary['base_pay'], 9500)
        self.assertEqual(salary['base_difference'], 0)
        self.assertEqual(supplement['regular_run'], run.name)
        self.assertEqual(supplement['result'], 'Supplementary payment')
        self.assertEqual(supplement['other_earnings'], 500)
        self.assertEqual(data['attendance_totals']['payable_hours'], 160)
        self.assertEqual(data['attendance_totals']['gross'], 10000)
        self.assertEqual(data['adjustments'][0]['reason'], 'Synthetic regular payroll fixture')
        self.assertEqual(self.report(payroll_status='paid')._report_data()['totals']['gross'], 9500)

    def test_hourly_clockings_and_approved_leave(self):
        self.employee.write({'tt_pay_type': 'hourly', 'tt_hourly_rate': 50})
        self.clockings()
        leave_type = self.env['hr.leave.type'].create({'name': 'Reconciliation leave',
                   'requires_allocation': False, 'leave_validation_type': 'hr'})
        leave = self.env['hr.leave'].create({'employee_id': self.employee.id, 'holiday_status_id': leave_type.id,
                    'request_date_from': '2026-01-07', 'request_date_to': '2026-01-07'})
        leave.action_approve()
        _run, line = self.new_run()
        row = self.report(payroll_status='draft')._report_data()['rows'][0]
        self.assertEqual(row['worked_hours'], 16)
        self.assertEqual(row['paid_leave_hours'], 8)
        self.assertEqual(row['payable_hours'], 24)
        self.assertEqual(row['rate'], 50)
        self.assertEqual(row['base_pay'], 1200)
        self.assertEqual(row['hours_difference'], 0)
        self.assertIn('awaits confirmation', row['result'])
        self.assertEqual(line.actual_worked_hours, 16)

    def test_overtime_is_separate_and_uses_exact_salary_rate(self):
        clocks = self.clockings()
        ot = self.env['hr.attendance.overtime.line'].create({
            'employee_id': self.employee.id, 'date': '2026-01-06', 'time_start': clocks[1].check_in,
            'time_stop': clocks[1].check_out, 'duration': 9, 'status': 'to_approve'})
        clocks.invalidate_recordset(['linked_overtime_ids', 'overtime_hours', 'validated_overtime_hours'])
        _run, line = self.new_run()
        report = self.report(payroll_status='all')
        row = report._report_data()['rows'][0]
        self.assertEqual(row['pending_overtime_hours'], 8)
        self.assertEqual(row['overtime_pay'], 0)
        ot.action_approve()
        line.action_refresh_attendance()
        row = report._report_data()['rows'][0]
        self.assertEqual((row['worked_hours'], row['regular_hours'], row['overtime_hours']), (16, 8, 8))
        self.assertEqual((row['base_pay'], row['overtime_pay'], row['ot_difference']), (475, 712.5, 0))

    def test_no_data_omissions_and_access(self):
        run, line = self.new_run()
        line.write({"review_state": "on_hold", "hold_reason": "QA decision"})
        wizard = self.report(payroll_status='all')
        data = wizard._report_data()
        self.assertEqual(data['rows'], [])
        self.assertEqual(data['attendance_totals']['net'], 0)
        self.assertEqual(data['omitted'][0]['line_id'], line.id)
        wizard.action_export_xlsx()
        with self.assertRaises(AccessError):
            wizard.with_user(self.env.ref('base.public_user'))._report_data()
        run.action_cancel()
        with self.assertRaises(UserError):
            wizard._report_data()

    def test_mismatch_and_incomplete_snapshot_are_visible(self):
        _run, line = self.regular()
        wizard = self.report()
        with patch.object(type(line), '_snapshot_payable_hours', return_value=158), \
             patch.object(type(line), '_primary_earning_amount', return_value=9475):
            data = wizard._report_data()
            self.assertEqual(data['review_count'], 1)
            self.assertEqual(data['rows'][0]['hours_difference'], 2)
            self.assertEqual(data['rows'][0]['base_difference'], 25)
            self.assertIn('Wage amount differs', data['rows'][0]['issues'])
        row = wizard._report_data()['rows'][0].copy()
        incomplete = self.env['spx.tt.payroll.run.employee'].new({'pay_basis': False})
        wizard._attendance_row(incomplete, row, self.env.ref('spx_tt_payroll.pay_item_overtime_150'))
        self.assertIsNone(row['hours_difference'])
        self.assertIn('Incomplete historical snapshot', row['issues'])

    def test_exports_and_preview_leave_history_intact(self):
        self.employee.name = '=QA export'
        run, line = self.regular()
        self.employee.tt_monthly_salary = 12000
        before = line.read(['write_date','payable_hours','gross_pay','net_pay','locked_identity','locked_summary'])
        wizard = self.report()
        wizard.action_preview()
        self.assertIn('9,500.00', wizard.preview_html)
        wizard.action_export_xlsx()
        with ZipFile(BytesIO(base64.b64decode(wizard.export_file))) as book:
            ns = {'x': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
            sheet = etree.fromstring(book.read('xl/worksheets/sheet2.xml'))
            self.assertEqual(sheet.xpath('//x:c[@r="O8"]/x:v/text()', namespaces=ns), ['9500'])
            self.assertFalse(sheet.xpath('//x:f', namespaces=ns))
            self.assertIn(b'=QA export', book.read('xl/sharedStrings.xml'))
        action = wizard.with_context(discard_logo_check=True).action_print_pdf()
        self.assertEqual(action['report_name'], 'spx_tt_payroll.report_payroll_register')
        pdf, _kind = self.env['ir.actions.report'].with_context(force_report_rendering=True)._render_qweb_pdf(
            'spx_tt_payroll.action_report_payroll_register', wizard.ids)
        pages = PdfReader(BytesIO(pdf), strict=False).pages
        contents = ' '.join(' '.join(page.extract_text().split()) for page in pages)
        for label in ('Attendance-to-Pay Reconciliation', '9,500.00', 'Synthetic regular payroll fixture'):
            self.assertIn(label, contents)
        self.assertEqual(before, line.read(['write_date','payable_hours','gross_pay','net_pay','locked_identity','locked_summary']))
