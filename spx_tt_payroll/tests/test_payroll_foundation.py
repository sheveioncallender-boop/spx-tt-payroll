from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import TransactionCase


class TestTTPayrollFoundation(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.employee = cls.env["hr.employee"].create(
            {
                "name": "Payroll Test Employee",
                "tt_pay_type": "monthly",
                "tt_monthly_salary": 6000.0,
            }
        )

    def test_employee_uses_standard_odoo_record(self):
        self.assertEqual(self.employee._name, "hr.employee")

    def test_company_hours_and_nib_settings(self):
        company = self.env.company
        for field, value in [
            ("tt_payroll_default_hours_per_day", -1), ("tt_payroll_default_hours_per_day", 25),
            ("tt_payroll_default_hours_per_week", 0), ("tt_payroll_default_hours_per_week", 169),
            ("tt_nis_employer_number", "AB1234"), ("tt_nis_service_centre", "Port of Spain"),
        ]:
            with self.subTest(field=field, value=value), self.assertRaises(ValidationError), self.env.cr.savepoint():
                company.write({field: value})
        company.write({"tt_payroll_default_hours_per_day": 8, "tt_payroll_default_hours_per_week": 40,
                       "tt_nis_employer_number": "000004", "tt_nis_service_centre": "QA04"})
        company.write({"tt_nis_employer_number": False, "tt_nis_service_centre": False})

    def test_company_can_suspend_new_payrolls_and_keep_history(self):
        runs = self.env["spx.tt.payroll.run"].with_context(skip_tt_payroll_auto_load=True)
        values = {"company_id": self.env.company.id,
                  "pay_frequency_id": self.env.ref("spx_tt_payroll.pay_frequency_monthly").id,
                  "date_start": "2026-04-01", "date_end": "2026-04-30", "payment_date": "2026-04-30"}
        draft = runs.create(values)
        self.env.company.tt_payroll_enabled = False
        with self.assertRaisesRegex(UserError, "disabled"), self.env.cr.savepoint():
            runs.create(dict(values, date_start="2026-05-01", date_end="2026-05-31", payment_date="2026-05-31"))
        with self.assertRaisesRegex(UserError, "disabled"):
            draft._load_eligible_employees()
        self.assertEqual(draft.state, "draft")
        self.env.company.tt_payroll_enabled = True
        draft._check_company_payroll_enabled()

    def test_salary_alias_uses_existing_monthly_salary_column(self):
        self.assertEqual(self.employee.tt_pay_basis, "salary")
        self.assertEqual(self.employee.tt_salary, 6000.0)
        self.employee.tt_salary = 6250.0
        self.assertEqual(self.employee.tt_monthly_salary, 6250.0)
        self.assertFalse(self.employee._fields["tt_salary"].store)

    def test_current_pay_is_nonstored_helper(self):
        self.assertEqual(self.employee.tt_current_pay_amount, 6000.0)
        self.assertEqual(self.employee.tt_current_pay_unit, "monthly salary")
        self.assertFalse(self.employee._fields["tt_current_pay_amount"].store)

    def test_employee_number_alias_uses_attendance_barcode(self):
        self.employee.tt_employee_number = "CLOCK-001"
        self.assertEqual(self.employee.barcode, "CLOCK-001")

    def test_setup_status_is_live_and_searchable(self):
        self.employee.tt_payroll_status = "active"
        self.employee.tt_pay_frequency_id = False
        self.employee.tt_bir_number = False
        self.employee.tt_nis_number = False
        self.employee.tt_nis_exempt = False
        self.employee.tt_payment_method = "cash"
        self.employee.invalidate_recordset(
            ["tt_payroll_readiness_state", "tt_payroll_issue_count"]
        )
        self.assertEqual(
            self.employee.tt_payroll_readiness_state, "incomplete"
        )
        found = self.env["hr.employee"].search(
            [("tt_payroll_readiness_state", "=", "incomplete")]
        )
        self.assertIn(self.employee, found)
        excluded = self.env["hr.employee"].search([("tt_payroll_readiness_state", "not in", ["incomplete"])])
        self.assertNotIn(self.employee, excluded)
        self.employee.tt_pay_type = "monthly"
        salaried = self.env["hr.employee"].search([("tt_pay_basis", "in", ["salary"])])
        self.assertIn(self.employee, salaried)
        hourly = self.env["hr.employee"].search([("tt_pay_basis", "=", "hourly")])
        self.assertNotIn(self.employee, hourly)

    def test_excluded_status_is_only_used_when_employee_is_excluded(self):
        self.employee.tt_payroll_status = "excluded"
        self.employee.invalidate_recordset(["tt_payroll_readiness_state"])
        self.assertEqual(
            self.employee.tt_payroll_readiness_state, "not_enrolled"
        )
