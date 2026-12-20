from datetime import date, timedelta

from odoo import fields
from odoo.exceptions import RedirectWarning, UserError
from odoo.tests.common import TransactionCase


class TestGuidedRun(TransactionCase):
    def test_generate_once_for_each_frequency_and_department(self):
        team = self.env["hr.department"].create({"name": "Guided payroll tests"})
        for code, days, hours in (("weekly", 7, 40), ("fortnightly", 14, 80), ("monthly", 31, 160)):
            with self.subTest(code=code):
                frequency = self.env.ref("spx_tt_payroll.pay_frequency_" + code)
                employee = self.env["hr.employee"].create({
                    "name": "Guided " + code, "department_id": team.id, "company_id": self.env.company.id,
                    "tt_payroll_status": "active", "tt_pay_frequency_id": frequency.id,
                    "tt_normal_hours_per_week": 40, "tt_pay_type": "monthly", "tt_monthly_salary": 9500,
                    "tt_payment_method": "cash", "birthday": "1980-01-01", "tt_bir_number": "QA", "tt_nis_number": "QA",
                })
                start = date(2026, 1, 1)
                end = start + timedelta(days=days - 1)
                vals = {"company_id": self.env.company.id, "department_id": team.id, "pay_frequency_id": frequency.id,
                        "date_start": start, "date_end": end, "payment_date": end, "guided_run": True}
                runs = self.env["spx.tt.payroll.run"]
                first = runs.create(vals)
                self.assertFalse(first.employee_line_ids)
                self.assertEqual(first.preview_employee_ids, employee)
                first.action_generate_payroll()
                first.action_generate_payroll()
                self.assertEqual(first.employee_line_ids.employee_id, employee)
                self.assertEqual(first.employee_line_ids.scheduled_hours, hours)
                self.assertTrue(first.employee_line_ids.attendance_loaded_at)
                self.assertEqual(first.state, "attendance_review")
                with self.assertRaises(UserError):
                    first.action_calculate()
                preview = runs.new(vals)
                self.assertTrue(preview.existing_run_url.endswith("/%s" % first.id))
                with self.assertRaises(RedirectWarning), self.env.cr.savepoint():
                    runs.create(vals)
                broad = runs.new(dict(vals, department_id=False))
                self.assertEqual(broad.existing_run_url, "/odoo/spx.tt.payroll.run/%s" % first.id)
                self.assertEqual(runs.search_count(first._scope() + first._scope_filters()), 0)

    def test_web_save_without_menu_context_rejects_duplicate(self):
        runs = self.env["spx.tt.payroll.run"]
        vals = {"company_id": self.env.company.id, "pay_frequency_id": self.env.ref("spx_tt_payroll.pay_frequency_weekly").id,
                "date_start": "2026-02-02", "date_end": "2026-02-08", "payment_date": "2026-02-08"}
        result = runs.web_save(vals, {"name": {}})
        first = runs.browse(result[0]["id"])
        self.assertTrue(first.guided_run)
        self.assertFalse(first.employee_line_ids)
        with self.assertRaises(RedirectWarning), self.env.cr.savepoint():
            runs.web_save(vals, {"name": {}})
        self.assertFalse(runs.search(first._scope() + first._scope_filters()))

    def test_first_fortnight_follows_company_anchor(self):
        company = self.env.company
        company.tt_fortnight_start = date(2026, 1, 7)
        candidate = self.env["spx.tt.payroll.run"].new({
            "company_id": company.id, "pay_frequency_id": self.env.ref("spx_tt_payroll.pay_frequency_fortnightly").id,
        })
        candidate._suggest_scope_period()
        self.assertEqual((candidate.date_start - company.tt_fortnight_start).days % 14, 0)
        self.assertTrue(candidate.date_start <= fields.Date.context_today(candidate) <= candidate.date_end)
        self.assertEqual((candidate.date_end - candidate.date_start).days, 13)
