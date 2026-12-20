"""Run on an Odoo 19 test database; all records are transaction-isolated."""
from datetime import datetime
from unittest.mock import patch

from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user
from odoo.exceptions import AccessError, UserError


@tagged("post_install", "-at_install")
class TestCalculationFixes(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.monthly = cls.env.ref("spx_tt_payroll.pay_frequency_monthly")
        cls.manager = cls.env.ref("base.user_admin")
        cls.manager.group_ids |= cls.env.ref("spx_tt_payroll.group_tt_payroll_manager")
        cls.employee = cls.env["hr.employee"].create({
            "name": "TT Native Attendance Test", "company_id": cls.env.company.id,
            "birthday": "1980-01-01", "tt_payroll_status": "active", "tt_pay_type": "monthly", "tt_monthly_salary": 9500,
            "tt_pay_frequency_id": cls.monthly.id, "tt_payment_method": "cash",
            "tt_bir_number": "TEST-BIR", "tt_nis_number": "TEST-NIS",
        })

    def new_run(self):
        run = self.env["spx.tt.payroll.run"].with_context(skip_tt_payroll_auto_load=True).create({
            "company_id": self.env.company.id, "pay_frequency_id": self.monthly.id,
            "date_start": "2026-01-01", "date_end": "2026-01-31", "payment_date": "2026-01-31",
        })
        line = self.env["spx.tt.payroll.run.employee"].create({"run_id": run.id, "employee_id": self.employee.id})
        return run, line

    def full_pay(self):
        run, line = self.new_run()
        self.env["spx.tt.payroll.hours.adjustment.wizard"].create({
            "run_employee_id": line.id, "adjustment_hours": line.scheduled_hours,
            "reason": "Test department reconciliation",
        }).action_apply_adjustment()
        line.action_confirm_attendance()
        run.action_calculate()
        line.action_mark_reviewed()
        return run, line

    def test_monthly_row_confirmation_and_paid_workflow(self):
        run, line = self.new_run()
        self.assertFalse(line.attendance_row_can_confirm)
        self.assertEqual(line.attendance_row_message, "Add a note for 160.00 missing hours")
        self.env["spx.tt.payroll.hours.adjustment.wizard"].create({
            "run_employee_id": line.id, "adjustment_hours": line.scheduled_hours,
            "reason": "Monthly test reconciliation",
        }).action_apply_adjustment()
        self.assertTrue(line.attendance_row_can_confirm)
        self.assertEqual(line.attendance_row_message, "Adjusted hours need confirmation")
        line.action_confirm_attendance()
        self.assertEqual(line.attendance_row_message, "Confirmed")
        self.assertFalse(line.attendance_row_can_confirm)
        line.action_refresh_attendance()
        self.assertTrue(line.attendance_row_can_confirm)
        line.action_confirm_attendance()
        run.action_calculate()
        line.action_mark_reviewed()
        run.action_submit_for_review()
        run.with_user(self.manager).action_approve()
        net = run.net_pay
        run.with_user(self.manager).action_mark_paid()
        self.assertFalse(line.attendance_row_can_confirm)
        self.assertEqual(run.state, "paid")
        self.assertEqual(run.net_pay, net)

    def test_short_hours_note_unlocks_confirmation_only(self):
        run, line = self.new_run()
        run._set_state("attendance_review")
        self.assertTrue(line.attendance_row_can_add_note)
        self.assertFalse(line.attendance_row_can_confirm)
        action = line.action_open_attendance_note()
        wizard = self.env[action["res_model"]].with_context(action["context"]).create({"note": "   "})
        with self.assertRaises(UserError):
            wizard.action_save_note()
        self.assertFalse(line.attendance_review_note)
        hours = line.payable_hours
        wizard.note = "  Missed shifts verified by supervisor.  "
        wizard.action_save_note()
        self.assertEqual(line.attendance_review_note, "Missed shifts verified by supervisor.")
        self.assertEqual(line.payable_hours, hours)
        self.assertFalse(line.attendance_row_can_add_note)
        self.assertTrue(line.attendance_row_can_confirm)
        self.assertFalse(line.attendance_confirmed)
        self.assertEqual(run.pending_attendance, 1)
        with self.assertRaises(UserError):
            wizard.action_save_note()
        line.action_confirm_attendance()
        self.assertEqual(run.pending_attendance, 0)

    def test_monthly_row_explains_open_clocking(self):
        self.env["hr.attendance"].create({
            "employee_id": self.employee.id, "check_in": "2026-01-05 08:00:00",
        })
        _, line = self.new_run()
        self.assertEqual(line.attendance_row_message, "Fix missing check-out")
        self.assertFalse(line.attendance_row_can_confirm)
        with self.assertRaises(UserError):
            line.action_confirm_attendance()

    def test_native_clocking_loaded_without_changes(self):
        attendance = self.env["hr.attendance"].create({"employee_id": self.employee.id,
            "check_in": "2026-01-05 08:00:00", "check_out": "2026-01-05 17:00:00"})
        before = attendance.read(["check_in", "check_out", "worked_hours"])[0]
        run, line = self.new_run()
        start, end = line._period_bounds()[3:]
        self.assertAlmostEqual(line.actual_worked_hours, attendance._get_worked_hours_in_range(start, end))
        self.assertEqual(line.attendance_record_count, 1)
        self.assertEqual(attendance.read(["check_in", "check_out", "worked_hours"])[0], before)
        self.env["spx.tt.payroll.hours.adjustment.wizard"].create({"run_employee_id": line.id,
            "adjustment_hours": 2, "reason": "Payroll-only test adjustment"}).action_apply_adjustment()
        self.assertEqual(attendance.read(["check_in", "check_out", "worked_hours"])[0], before)

    def test_corrected_checkout_refreshed(self):
        attendance = self.env["hr.attendance"].create({"employee_id": self.employee.id,
            "check_in": "2026-01-05 08:00:00"})
        _, line = self.new_run()
        self.assertEqual(line.incomplete_attendance_count, 1)
        attendance.check_out = "2026-01-05 17:00:00"
        self.assertTrue(line.action_sync_sources())
        self.assertFalse(line.action_sync_sources())
        self.assertEqual(line.incomplete_attendance_count, 0)
        self.assertGreater(line.actual_worked_hours, 0)
        self.assertFalse(line.attendance_confirmed)

    def test_native_time_off_approval_and_refresh(self):
        leave_type = self.env["hr.leave.type"].create({
            "name": "TT paid leave test", "requires_allocation": False,
            "leave_validation_type": "hr",
        })
        leave = self.env["hr.leave"].create({
            "name": "Native approval test", "employee_id": self.employee.id,
            "holiday_status_id": leave_type.id,
            "request_date_from": "2026-01-06", "request_date_to": "2026-01-06",
        })
        _, line = self.new_run()
        self.assertEqual(line.pending_time_off_count, 1)
        self.assertEqual(line.paid_leave_hours, 0)
        self.assertEqual(line.gross_pay, 0)
        leave.action_approve()
        self.assertEqual(leave.state, "validate")
        native_values = leave.read(["state", "date_from", "date_to", "number_of_hours"])
        line.action_refresh_attendance()
        self.assertEqual(line.pending_time_off_count, 0)
        self.assertGreater(line.paid_leave_hours, 0)
        self.assertAlmostEqual(line.paid_leave_hours, leave.number_of_hours)
        self.assertAlmostEqual(line.gross_pay, round(9500 * leave.number_of_hours / 160, 2), places=2)
        self.assertEqual(leave.read(["state", "date_from", "date_to", "number_of_hours"]), native_values)

    def test_native_unpaid_time_off_is_not_paid(self):
        leave_type = self.env["hr.leave.type"].create({
            "name": "TT unpaid leave test", "requires_allocation": False,
            "leave_validation_type": "hr", "unpaid": True,
        })
        leave = self.env["hr.leave"].create({
            "name": "Unpaid approval test", "employee_id": self.employee.id,
            "holiday_status_id": leave_type.id,
            "request_date_from": "2026-01-06", "request_date_to": "2026-01-06",
        })
        leave.action_approve()
        _, line = self.new_run()
        self.assertGreater(line.unpaid_leave_hours, 0)
        self.assertAlmostEqual(line.unpaid_leave_hours, leave.number_of_hours)
        self.assertEqual(line.paid_leave_hours, 0)
        self.assertEqual(line.gross_pay, 0)
        self.assertEqual(line.time_off_snapshot_ids.payroll_treatment, "unpaid")

    def _january_clockings(self):
        self.employee.contract_date_start = "2026-01-01"
        self.employee.resource_calendar_id.tz = "UTC"
        self.employee.resource_id.tz = "UTC"
        return self.env["hr.attendance"].create([
            {"employee_id": self.employee.id, "check_in": f"2026-01-0{day} 08:00:00",
             "check_out": f"2026-01-0{day} 17:00:00"} for day in (5, 6)
        ])

    def test_unpaid_leave_overlap_not_deducted_twice_or_paid_as_overtime(self):
        clockings = self._january_clockings()
        leave_type = self.env["hr.leave.type"].create({
            "name": "QA overlap unpaid", "requires_allocation": False,
            "leave_validation_type": "hr", "unpaid": True,
        })
        leave = self.env["hr.leave"].create({
            "employee_id": self.employee.id, "holiday_status_id": leave_type.id,
            "request_date_from": "2026-01-06", "request_date_to": "2026-01-06",
        })
        leave.action_approve()
        before = clockings.read(["check_in", "check_out", "worked_hours", "overtime_hours"])
        _, line = self.new_run()
        self.assertAlmostEqual(line.actual_worked_hours, 16)
        self.assertAlmostEqual(line.regular_hours, 8)
        self.assertAlmostEqual(line.unpaid_leave_hours, 8)
        self.assertAlmostEqual(line.overtime_hours, 0)
        self.assertAlmostEqual(line.gross_pay, 475)
        self.assertAlmostEqual(line.time_off_attendance_overlap_hours, 8)
        self.assertEqual(clockings.read(["check_in", "check_out", "worked_hours", "overtime_hours"]), before)
        line.attendance_review_note = "Acknowledged conflict; source still requires correction"
        line.action_confirm_attendance()
        self.assertTrue(line.attendance_confirmed)
        self.assertEqual(line.attendance_status, "needs_attention")
        with self.assertRaises(UserError):
            line.action_mark_reviewed()

    def test_accepted_shortage_can_still_be_confirmed_and_reviewed(self):
        _, line = self.new_run()
        self.env["spx.tt.payroll.hours.adjustment.wizard"].create({
            "run_employee_id": line.id, "adjustment_hours": 140,
            "reason": "Test reconciled payable hours",
        }).action_apply_adjustment()
        line.attendance_review_note = "Test accepted twenty hours of unpaid absence"
        line.action_confirm_attendance()
        self.assertTrue(line.attendance_confirmed)
        self.assertEqual(line.attendance_status, "ready")
        self.assertAlmostEqual(line.gross_pay, 8312.50)
        line.action_mark_reviewed()
        self.assertEqual(line.review_state, "reviewed")

    def test_overtime_clipped_per_clocking_and_refused_is_not_pending(self):
        clockings = self._january_clockings()
        overtime = self.env["hr.attendance.overtime.line"].create({
            "employee_id": self.employee.id, "date": "2026-01-06",
            "time_start": clockings[1].check_in, "time_stop": clockings[1].check_out,
            "duration": 9, "status": "refused",
        })
        clockings.invalidate_recordset(["linked_overtime_ids", "overtime_hours", "validated_overtime_hours"])
        _, line = self.new_run()
        self.assertAlmostEqual(line.regular_hours, 8)
        self.assertAlmostEqual(line.overtime_hours, 0)
        self.assertAlmostEqual(line.pending_overtime_hours, 0)
        overtime.status = "to_approve"
        line.action_refresh_attendance()
        self.assertAlmostEqual(line.pending_overtime_hours, 8)
        overtime.action_approve()
        line.action_refresh_attendance()
        self.assertAlmostEqual(line.overtime_hours, 8)
        self.assertAlmostEqual(line.pending_overtime_hours, 0)
        overtime_item = line.item_line_ids.filtered(lambda item: item.source == "attendance")
        self.assertTrue(overtime_item.one_off)
        self.assertAlmostEqual(overtime_item.amount, 712.50, places=2)
        self.env["spx.tt.payroll.hours.adjustment.wizard"].create({
            "run_employee_id":line.id, "adjustment_hours":152,
            "reason":"Synthetic full ordinary pay plus native approved overtime",
        }).action_apply_adjustment()
        self.assertAlmostEqual(line.gross_pay, 10212.50, places=2)
        self.assertAlmostEqual(line.employee_nis_amount, 488, places=2)
        self.assertAlmostEqual(line.paye_amount, 585.61, places=2)

    def test_hours_adjustment_updates_shortage_message(self):
        _, line = self.new_run()
        self.env["spx.tt.payroll.hours.adjustment.wizard"].create({
            "run_employee_id": line.id, "adjustment_hours": 140,
            "reason": "QA reconciled hours",
        }).action_apply_adjustment()
        self.assertAlmostEqual(line.missing_hours, 20)
        self.assertIn("20.00 expected hour", line.attendance_issue_summary)
        self.assertNotIn("160.00 expected hour", line.attendance_issue_summary)

    def test_attendance_shortcut_opens_native_period_list(self):
        clockings = self._january_clockings()
        _, line = self.new_run()
        action = line.action_open_attendances()
        self.assertEqual(action["res_model"], "hr.attendance")
        self.assertEqual(action["views"][0][1], "list")
        self.assertEqual(set(self.env["hr.attendance"].search(action["domain"]).ids), set(clockings.ids))
        with self.assertRaises(UserError):
            line.pay_frequency_id = self.env.ref("spx_tt_payroll.pay_frequency_weekly")

    def test_payslip_keeps_utf8_and_batch_document_boundaries(self):
        self.employee.name = "QA — José"
        _, first = self.new_run()
        _, second = self.new_run()
        report = self.env.ref("spx_tt_payroll.action_report_tt_payroll_payslip_pdf")
        html, _ = report._render_qweb_html(report, (first | second).ids)
        bodies, ids, _, _, _ = report._prepare_html(html, report_model=first._name)
        self.assertEqual(ids, (first | second).ids)
        self.assertEqual(len(bodies), 2)
        for body in bodies:
            self.assertIn('charset="utf-8"', str(body).lower())
            self.assertIn("QA — José", str(body))

    def test_payslip_identifies_currency_and_uses_payroll_timezone(self):
        _, line = self.new_run()
        line.company_id.resource_calendar_id.tz = "America/Port_of_Spain"
        line.currency_id.symbol = "TTD$"
        # A UTC timestamp just after midnight belongs to the previous day in TT.
        with patch("odoo.fields.Datetime.now", return_value=datetime(2026, 1, 31, 2, 30)):
            payload = line.with_context(tz="UTC")._get_payslip_report_values()
            self.assertEqual(payload["generated_at"], "30 Jan 2026 10:30 PM AST")
            report = self.env.ref("spx_tt_payroll.action_report_tt_payroll_payslip_pdf")
            html, _ = report._render_qweb_html(report, line.ids)
        text = html.decode("utf-8")
        self.assertIn("All amounts in:", text)
        self.assertIn("TTD$", text)
        self.assertIn("30 Jan 2026 10:30 PM AST", text)

    def test_delayed_payment_preserves_period_nis_and_blocks_cross_year_approval(self):
        run, line = self.full_pay()
        run.payment_date = "2027-01-04"
        self.assertEqual(line.employee_nis_amount, 488)
        self.assertEqual(line.employer_nis_amount, 976)
        self.assertIn("cross_year_payroll", {item["code"] for item in line._get_attention_items()})
        with self.assertRaises(UserError):
            line.action_mark_reviewed()
        with self.assertRaises(UserError):
            run.action_approve()

    def test_payslip_date_search_follows_run(self):
        run, line = self.new_run()
        run.payment_date = "2026-02-02"
        self.assertEqual(line.payment_date, run.payment_date)
        self.assertEqual(line.period_start, run.date_start)
        self.assertEqual(line.period_end, run.date_end)
        self.assertEqual(self.env[line._name].search([
            ("run_id", "=", run.id), ("payment_date", "=", "2026-02-02"),
        ]), line)

    def test_payslip_cards_open_the_rows_they_count(self):
        run, line = self.new_run()
        dashboard = self.env["spx.tt.payroll.dashboard"].create({
            "company_id": run.company_id.id, "payroll_run_id": run.id,
        })

        def check_cards():
            # The dashboard is transient. Reload it as the web client does when
            # returning from a separate payslip review request.
            dashboard.action_refresh_dashboard()
            pending = self.env[line._name].search(dashboard.action_open_pending_payslips()["domain"])
            ready = self.env[line._name].search(dashboard.action_open_ready_payslips()["domain"])
            self.assertEqual(len(pending), dashboard.payslip_pending_count)
            self.assertEqual(len(ready), dashboard.payslip_ready_count)
            self.assertFalse(ready & pending)
            return ready | pending

        self.assertEqual(check_cards(), line)
        line.write({"review_state": "on_hold", "hold_reason": "QA decision"})
        self.assertFalse(check_cards())
        line.action_include()
        self.assertEqual(check_cards(), line)
        line.write({"review_state": "excluded", "hold_reason": "QA decision"})
        self.assertFalse(check_cards())

    def test_dashboard_compares_matching_payroll_scopes(self):
        run, _ = self.new_run()
        Run = self.env["spx.tt.payroll.run"].with_context(skip_tt_payroll_auto_load=True)
        Run.create({
            "company_id": run.company_id.id,
            "pay_frequency_id": self.env.ref("spx_tt_payroll.pay_frequency_weekly").id,
            "date_start": "2026-01-05", "date_end": "2026-01-11", "payment_date": "2026-01-11",
        })
        department = self.env["hr.department"].create({"name": "Different payroll scope"})
        Run.create({
            "company_id": run.company_id.id, "pay_frequency_id": self.monthly.id,
            "department_id": department.id,
            "date_start": "2026-02-01", "date_end": "2026-02-28", "payment_date": "2026-02-28",
        })
        dashboard = self.env["spx.tt.payroll.dashboard"].create({
            "company_id": run.company_id.id, "payroll_run_id": run.id,
        })
        html = str(dashboard.payroll_trend_html)
        self.assertIn("2026-01-31", html)
        self.assertNotIn("2026-01-11", html)
        self.assertNotIn("2026-02-28", html)
        self.assertEqual(len(dashboard.recent_run_ids), 3)

    def test_dashboard_counts_unsupported_tax_year_as_critical(self):
        run, line = self.full_pay()
        run.payment_date = "2028-01-04"
        dashboard = self.env["spx.tt.payroll.dashboard"].create({
            "company_id": run.company_id.id, "payroll_run_id": run.id,
        })
        codes = {item["code"] for item in line._get_attention_items()}
        self.assertIn("unsupported_statutory_year", codes)
        self.assertEqual(dashboard.critical_alert_count,
                         len(codes - {"pending_overtime", "payable_hours_short", "attendance_not_confirmed"}))

    def test_hourly_weekly_native_clockings_use_actual_pay_calendar(self):
        self._january_clockings()
        weekly = self.env.ref("spx_tt_payroll.pay_frequency_weekly")
        self.employee.write({"tt_pay_type": "hourly", "tt_hourly_rate": 50,
                             "tt_pay_frequency_id": weekly.id})
        self.env["hr.attendance"].create([
            {"employee_id": self.employee.id, "check_in": f"2026-01-0{day} 08:00:00",
             "check_out": f"2026-01-0{day} 17:00:00"} for day in (7, 8, 9)
        ])
        run = self.env["spx.tt.payroll.run"].create({
            "company_id": self.env.company.id, "pay_frequency_id": weekly.id,
            "date_start": "2026-01-05", "date_end": "2026-01-11", "payment_date": "2026-01-11",
        })
        line = run.employee_line_ids.filtered(lambda row: row.employee_id == self.employee)
        self.assertEqual(len(line), 1)
        self.assertAlmostEqual(line.payable_hours, 40)
        self.assertAlmostEqual(line.gross_pay, 2000)
        self.assertAlmostEqual(line.employee_nis_amount, 109.40, places=2)
        self.assertAlmostEqual(line.employer_nis_amount, 218.80, places=2)
        self.assertAlmostEqual(line.health_surcharge_amount, 8.25, places=2)
        self.assertAlmostEqual(line.paye_amount, 39.68, places=2)
        self.assertAlmostEqual(line.net_pay, 1842.67, places=2)

    def test_recurring_items_refresh_without_duplication(self):
        recurring = self.env["spx.tt.employee.pay.item"].create([
            {"employee_id": self.employee.id,
             "pay_item_id": self.env.ref("spx_tt_payroll.pay_item_phone_allowance").id,
             "amount": 250},
            {"employee_id": self.employee.id,
             "pay_item_id": self.env.ref("spx_tt_payroll.pay_item_other_deduction").id,
             "amount": 100},
        ])
        _, line = self.full_pay()
        self.assertAlmostEqual(line.gross_pay, 9750)
        self.assertAlmostEqual(line.net_pay, 8659.02, places=2)
        line.action_refresh_from_employee()
        self.assertEqual(len(line.item_line_ids.filtered(lambda item: item.source == "recurring")), 2)
        self.assertAlmostEqual(line.gross_pay, 9750)
        recurring[0].active = False
        line.action_refresh_from_employee()
        self.assertAlmostEqual(line.gross_pay, 9500)
        self.assertEqual(len(line.item_line_ids.filtered(lambda item: item.source == "recurring")), 1)

    def test_payroll_company_isolation(self):
        other_company = self.env["res.company"].create({"name": "QA separate payroll company"})
        other_run = self.env["spx.tt.payroll.run"].with_company(other_company).with_context(
            skip_tt_payroll_auto_load=True).create({
                "company_id": other_company.id, "pay_frequency_id": self.monthly.id,
                "date_start": "2026-01-01", "date_end": "2026-01-31", "payment_date": "2026-01-31",
            })
        officer = new_test_user(self.env, login="tt_company_isolation_ci",
            groups="spx_tt_payroll.group_tt_payroll_officer",
            company_id=self.env.company.id, company_ids=[(6, 0, self.env.company.ids)])
        Run = self.env["spx.tt.payroll.run"].with_user(officer).with_context(allowed_company_ids=self.env.company.ids)
        self.assertFalse(Run.search([("id", "=", other_run.id)]))
        with self.assertRaises(AccessError):
            Run.browse(other_run.id).read(["net_pay"])

    def test_first_pay_and_live_addition_recalculation(self):
        _, line = self.full_pay()
        self.assertAlmostEqual(line.paye_amount, 407.48, places=2)
        addition = self.env["spx.tt.payroll.run.item"].create({"run_employee_id": line.id,
            "pay_item_id": self.env.ref("spx_tt_payroll.pay_item_phone_allowance").id,
            "calculation_method": "manual", "manual_amount": 250})
        self.assertAlmostEqual(line.paye_amount, 469.98, places=2)
        self.assertEqual(line.review_state, "pending")
        addition.exclude_from_paye = True
        self.assertAlmostEqual(line.paye_amount, 407.48, places=2)
        self.assertAlmostEqual(line.gross_pay, 9750, places=2)

    def test_expired_td1_not_used(self):
        _, line = self.full_pay()
        self.env["spx.tt.employee.statutory.profile"].create({"employee_id": self.employee.id,
            "td1_approved": True, "td1_expiry_date": "2025-12-31", "approved_other_deductions_annual": 12000})
        self.assertAlmostEqual(line.paye_amount, 407.48, places=2)
        self.assertIn("td1_not_current", [issue["code"] for issue in line._get_attention_items()])

    def test_approved_values_and_paid_history_locked(self):
        run, line = self.full_pay()
        run.with_user(self.manager).action_approve()
        saved = line._payslip_summary_values()
        wage_item = line.item_line_ids.filtered(lambda item: item.source == "salary").pay_item_id
        wage_item.write({"code": wage_item.code})  # XML reload on module upgrade
        with self.assertRaises(UserError):
            wage_item.write({"code": "RENAMED_WAGE"})
        self.env["spx.tt.employee.statutory.profile"].create({"employee_id": self.employee.id,
            "opening_ytd_year": 2026, "opening_net": 50000})
        self.employee.name = "Changed after approval"
        self.assertEqual(line._payslip_summary_values(), saved)
        self.assertEqual(line._payslip_identity()["employee"], "TT Native Attendance Test")
        html, _ = self.env["ir.actions.report"]._render_qweb_html(
            "spx_tt_payroll.action_report_tt_payroll_payslip_pdf", line.ids)
        self.assertIn(b"TT Native Attendance Test", html)
        self.assertNotIn(b"Changed after approval", html)
        with self.assertRaises(UserError):
            line.with_context(tt_payroll_allow_locked_write=True).write({"salary_amount": 1})
        with self.assertRaises(UserError):
            run.write({"payment_date": "2026-02-01"})
        with self.assertRaises(UserError):
            self.env["spx.tt.payroll.run.item"].create({"run_employee_id": line.id,
                "pay_item_id": self.env.ref("spx_tt_payroll.pay_item_phone_allowance").id, "manual_amount": 100})
        run.with_user(self.manager).action_mark_paid()
        with self.assertRaises(UserError):
            run.with_user(self.manager).action_reset_to_draft()

    def test_direct_state_and_forged_hours_context_rejected(self):
        run, line = self.new_run()
        with self.assertRaises(UserError):
            run.write({"state": "approved"})
        with self.assertRaises(UserError):
            line.with_context(tt_payroll_internal_write=True).write({"attendance_adjustment_hours": 8})
        with self.assertRaises(UserError):
            line.write({"payable_hours": 160})

    def test_forged_creation_defaults_do_not_become_pay(self):
        run, line = self.new_run()
        other = self.env["hr.employee"].create({
            "name": "Default injection test", "company_id": self.env.company.id,
            "birthday": "1980-01-01", "tt_payroll_status": "active", "tt_pay_type": "monthly",
            "tt_monthly_salary": 9500, "tt_pay_frequency_id": self.monthly.id,
        })
        created = self.env["spx.tt.payroll.run.employee"].with_context(
            default_run_id=run.id, default_employee_id=other.id,
            default_payable_hours=999, default_salary_amount=999999,
            default_attendance_adjustment_hours=999,
        ).create({})
        self.assertEqual(created.employee_id, other)
        self.assertEqual(created.attendance_adjustment_hours, 0)
        self.assertEqual(created.payable_hours, 0)
        self.assertEqual(created.gross_pay, 0)

    def test_payroll_officer_prepares_but_cannot_approve(self):
        officer = new_test_user(self.env, login="tt_payroll_officer_ci",
            groups="spx_tt_payroll.group_tt_payroll_officer",
            company_id=self.env.company.id, company_ids=[(6, 0, self.env.company.ids)])
        run = self.env["spx.tt.payroll.run"].with_user(officer).create({
            "company_id": self.env.company.id, "pay_frequency_id": self.monthly.id,
            "date_start": "2026-01-01", "date_end": "2026-01-31", "payment_date": "2026-01-31",
        })
        line = run.employee_line_ids.filtered(lambda row: row.employee_id == self.employee)
        self.assertEqual(len(line), 1)
        self.env["spx.tt.payroll.hours.adjustment.wizard"].with_user(officer).create({
            "run_employee_id": line.id, "adjustment_hours": 160, "reason": "Officer reconciliation",
        }).action_apply_adjustment()
        line.action_confirm_attendance()
        run.action_calculate()
        self.assertAlmostEqual(line.paye_amount, 407.48, places=2)
        with self.assertRaises(UserError):
            run.action_approve()
        self.assertTrue(run.change_ids)
        with self.assertRaises(UserError):
            run.change_ids[:1].write({"description": "Changed history"})

    def test_native_hr_view_without_payroll_access(self):
        hr_user = new_test_user(self.env, login="tt_native_hr_ci", groups="hr.group_hr_user",
            company_id=self.env.company.id, company_ids=[(6, 0, self.env.company.ids)])
        view = self.env["hr.employee"].with_user(hr_user).get_view(
            view_id=self.env.ref("hr.view_employee_form").id, view_type="form")
        self.assertIn("employee", view["arch"].lower())
        self.assertFalse(hr_user.has_group("spx_tt_payroll.group_tt_payroll_user"))
        with self.assertRaises(AccessError):
            self.employee.with_user(hr_user).read(["tt_monthly_salary"])

    def test_audited_short_hours_can_be_reviewed(self):
        run, line = self.new_run()
        self.env["spx.tt.payroll.hours.adjustment.wizard"].create({"run_employee_id": line.id,
            "adjustment_hours": 140, "reason": "Confirmed short month"}).action_apply_adjustment()
        line.attendance_review_note = "Twenty hours were not worked; pay the confirmed 140 hours."
        line.action_confirm_attendance()
        run.action_calculate()
        line.action_mark_reviewed()
        self.assertAlmostEqual(line.gross_pay, 8312.50, places=2)
        self.assertEqual(line.review_state, "reviewed")

    def test_existing_employee_not_duplicated_when_generated_again(self):
        run, _ = self.new_run()
        run.action_load_employees()
        self.assertEqual(len(run.employee_line_ids.filtered(lambda row: row.employee_id == self.employee)), 1)

    def test_fortnightly_half_cent_lookup(self):
        run, line = self.new_run()
        # A real fortnightly run must be created with that frequency initially.
        other = self.env["spx.tt.pay.frequency"].search([("code", "=", "FORTNIGHTLY")], limit=1)
        second = self.env["spx.tt.payroll.run"].with_context(skip_tt_payroll_auto_load=True).create({
            "company_id": self.env.company.id, "pay_frequency_id": other.id,
            "date_start": "2026-01-05", "date_end": "2026-01-18", "payment_date": "2026-01-18"})
        entry = self.env["spx.tt.payroll.run.employee"].create({"run_id": second.id, "employee_id": self.employee.id})
        self.assertEqual(entry._find_nis_class(679.99)["name"], "II")

    def test_hold_and_exclusion_dialogs_require_a_fresh_reason(self):
        run, line = self.new_run()
        for method, decision in ((line.action_place_on_hold, "on_hold"), (line.action_exclude, "excluded")):
            action = method()
            self.assertNotEqual(line.review_state, decision)
            wizard = self.env[action["res_model"]].with_context(**action["context"]).create({"reason": "   "})
            with self.assertRaises(UserError):
                wizard.action_apply()
            with self.assertRaises(UserError):
                line.write({"review_state": decision})
            wizard.reason = "Waiting for signed timesheet"
            wizard.action_apply()
            self.assertEqual(line.review_state, decision)
            self.assertEqual(line.hold_reason, wizard.reason)
            self.assertTrue(run.change_ids.filtered(lambda row:
                row.employee_name == line.employee_id.name
                and (row.details or {}).get("review_state") == decision
                and row.details["hold_reason"] == wizard.reason
                and row.changed_by == self.env.user))
        line.action_include()
        self.assertFalse(line.hold_reason)

    def test_recurring_loan_missing_balance_and_pay_frequency(self):
        loan = self.env['spx.tt.employee.pay.item'].create({
            'employee_id': self.employee.id, 'pay_item_id': self.env.ref('spx_tt_payroll.pay_item_loan').id,
            'amount': 250, 'reference': 'QA missing balance'})
        run, employee = self.new_run()
        self.assertIn('loan_balance', [issue['code'] for issue in employee._get_attention_items()])
        self.assertEqual(next(i for i in employee._get_attention_items() if i['code'] == 'loan_balance')['action_kind'],
                         'employee_profile')
        loan.write({'remaining_balance': 25})
        employee.action_sync_sources()
        self.assertEqual(employee.loan_item_ids.amount, 25)
        self.assertEqual(employee.loan_item_ids.loan_payslip_balance, 0)
        self.assertEqual(loan.remaining_balance, 25)
        loan.pay_frequency_ids = self.env.ref('spx_tt_payroll.pay_frequency_weekly')
        employee.action_sync_sources()
        self.assertFalse(employee.loan_item_ids)
        self.assertEqual(loan.remaining_balance, 25)

    def test_manual_loan_entry_uses_entered_instalment(self):
        run, employee = self.new_run()
        loan = self.env['spx.tt.payroll.run.item'].create({
            'run_employee_id': employee.id, 'pay_item_id': self.env.ref('spx_tt_payroll.pay_item_loan').id,
            'source': 'manual', 'loan_instalment': 65, 'loan_payslip_balance': 35})
        self.assertEqual(loan.amount, 65)
        self.assertEqual(loan.loan_payslip_balance, 35)
        loan.loan_instalment = 25
        self.assertEqual(loan.amount, 25)
