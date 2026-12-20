def migrate(cr, version):
    cr.execute("ALTER TABLE spx_tt_payroll_run DROP CONSTRAINT IF EXISTS spx_tt_payroll_run_unique_refund")
