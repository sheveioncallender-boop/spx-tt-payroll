"""Odoo shell checks. The runner only supplies two isolated CI database names."""
import json
import base64
from pathlib import Path
import os

from odoo import Command
from odoo.exceptions import UserError

stage = os.environ['TT_STAGE']
assert env.cr.dbname in ('tt_lifecycle_source', 'tt_lifecycle_clone', 'tt_lifecycle_empty')
key = 'qa.lifecycle.checkpoint'
params = env['ir.config_parameter'].sudo()
company = env.company
modules = env['ir.module.module']
admin = env.ref('base.user_admin')
core = 'spx_tt_payroll'
app = core + '_app'
bridge = core + '_account'
root = core + '.menu_tt_payroll_root'


def state(name):
    return modules.search([('name', '=', name)], limit=1).state


def blocked(action, reason):
    try:
        action()
    except UserError as error:
        assert reason.lower() in str(error).lower(), str(error)
    else:
        raise AssertionError('Expected validation for ' + reason)


def setup():
    dashboard = env['spx.tt.payroll.dashboard'].with_user(admin)
    action = dashboard.action_open_workspace()
    assert action['res_model'] == 'spx.tt.payroll.setup.guide'
    guide = env[action['res_model']].with_user(admin).browse(action['res_id'])
    assert guide.stage == 'company'
    assert guide.display_name == 'Payroll Setup'
    blocked(guide.action_next, 'BIR')
    ttd = env.ref('base.TTD')
    ttd.active = True
    company.write({'country_id': env.ref('base.tt').id, 'currency_id': ttd.id, 'street': 'QA Street',
                   'city': 'Chaguanas', 'phone': '8685550100'})
    guide.write({'employer_bir': '1234567', 'employer_paye': 'PYE-12345678', 'nis': '123456', 'centre': 'QA1'})
    guide.action_next()
    blocked(guide.action_next, 'pay date')
    monthly = env.ref(core + '.pay_frequency_monthly')
    guide.write({'frequency_id': monthly.id, 'first_pay_date': '2026-01-31'})
    guide.action_next()
    guide = env[guide._name].with_user(admin).browse(dashboard.action_open_workspace()['res_id'])
    assert guide.stage == company.tt_setup_step == 'people'
    blocked(guide.action_next, 'opening')
    env['hr.employee'].search([('company_id', '=', company.id)]).write({'tt_payroll_status': 'excluded'})
    employee = env['hr.employee'].create({
        'name': 'Lifecycle QA employee', 'company_id': company.id, 'birthday': '1980-01-01',
        'tt_payroll_status': 'active', 'tt_pay_type': 'monthly', 'tt_monthly_salary': 9500,
        'tt_pay_frequency_id': monthly.id, 'tt_payment_method': 'cash', 'tt_bir_number': '1234567',
        'tt_nis_number': '123456789'})
    guide.write({'opening_basis': 'opening', 'roster_checked': True})
    blocked(guide.action_next, 'prior payroll')
    guide.opening_basis = 'new'
    guide.action_next()
    blocked(guide.action_next, 'journal')
    expense = env['account.account'].create({'name': 'QA wages', 'code': 'QA701', 'account_type': 'expense'})
    payable = env['account.account'].create({'name': 'QA payable', 'code': 'QA201', 'account_type': 'liability_payable', 'reconcile': True})
    journal = env['account.journal'].create({'name': 'QA Payroll', 'code': 'QAEXT', 'type': 'general'})
    cfg = env['spx.tt.payroll.account.setup'].create({'company_id': company.id, 'journal_id': journal.id,
              'wage_account_id': expense.id, 'net_account_id': payable.id})
    blocked(guide.action_next, 'map accounts')
    partner = env['res.partner'].create({'name': 'QA Statutory Authority'})
    cfg.rule_ids = [Command.create({'pay_item_id': env.ref(core + '.pay_item_' + item).id,
        'credit_id': payable.id, 'partner_id': partner.id, 'debit_id': expense.id if item == 'employer_nis' else False})
        for item in ('paye', 'employee_nis', 'employer_nis', 'health_surcharge')]
    guide.action_next()
    assert guide.stage == 'review'
    guide.action_next()
    assert company.tt_setup_step == 'done' and dashboard.action_open_workspace()['res_model'] != guide._name
    return employee


if stage == 'seed':
    assert all(state(name) == 'installed' for name in (core, app, bridge))
    employee = setup()
    removal = env['spx.tt.payroll.removal'].with_user(admin)
    run = env['spx.tt.payroll.run'].with_context(skip_tt_payroll_auto_load=True).create({
        'company_id': company.id, 'pay_frequency_id': employee.tt_pay_frequency_id.id,
        'date_start': '2026-01-01', 'date_end': '2026-01-31', 'payment_date': '2026-01-31'})
    line = env['spx.tt.payroll.run.employee'].create({'run_id': run.id, 'employee_id': employee.id})
    env['spx.tt.payroll.hours.adjustment.wizard'].create({'run_employee_id': line.id,
        'adjustment_hours': line.scheduled_hours, 'reason': 'Isolated recovery drill'}).action_apply_adjustment()
    line.action_confirm_attendance()
    run.action_calculate()
    line.action_mark_reviewed()
    run.with_user(admin).action_approve()
    move = run.tt_entry_ids
    move.action_post()
    attachments = env['ir.attachment']
    def document(record, name):
        return attachments.create({'name': name, 'raw': name.encode(), 'res_model': record._name, 'res_id': record.id})
    doc = document(run, 'private-payroll-proof')
    native = document(employee, 'native-employee-document')
    favorite = env['ir.filters'].create({'name': 'QA payroll favorite', 'model_id': run._name, 'domain': '[]'})
    export = env['ir.exports'].create({'name': 'QA payroll export', 'resource': run._name})
    msg = run.message_post(body='Payroll lifecycle evidence')
    params.set_param(key, json.dumps({'employee': employee.id, 'run': run.id, 'line': line.id,
        'move': move.id, 'lines': move.line_ids.ids, 'debit': sum(move.line_ids.mapped('debit')),
        'net': line.net_pay, 'gross': line.gross_pay, 'summary': line._payslip_summary_values(),
        'doc': doc.id, 'native': native.id, 'message': msg.id, 'favorite': favorite.id, 'export': export.id}))
    env.cr.commit()
elif stage in ('archive', 'recover'):
    from odoo.addons.spx_tt_payroll.payroll_archive import PayrollArchive
    from odoo.addons.spx_tt_payroll import backup_file
    wizard = env['spx.tt.payroll.backup'].with_user(admin)
    location = Path('/var/lib/odoo/standalone.ttpay')
    phrase = 'Disposable fixture password'
    if stage == 'archive':
        output = wizard.create({'password': phrase})
        output.action_create_file()
        assert output.stage == 'download' and output.filename.endswith('.ttpay') and not output.password
        raw = base64.b64decode(output.with_context(bin_size=False).file)
        assert raw.startswith(backup_file.MAGIC) and b'private-payroll-proof' not in raw
        location.write_bytes(raw)
    raw = location.read_bytes()
    upload = wizard.create({'mode': 'restore', 'password': 'incorrect password', 'file': base64.b64encode(raw)})
    blocked(upload.action_check_file, 'password')
    archive = PayrollArchive(wizard.env)
    blocked(lambda: backup_file.unpack(raw, phrase, 'different-database-secret'), 'another Odoo database')
    portable, same = backup_file.open_file(raw, phrase, 'different-database-secret')
    assert not same
    import io, zipfile
    with zipfile.ZipFile(io.BytesIO(upload._recovery_copy(portable))) as copy:
        assert b'9500' in copy.read('payroll-register.csv')
        assert len(json.loads(copy.read('payroll-records.json'))['tables']['spx_tt_payroll_run']) == 1
    blocked(lambda: archive.inspect(raw[:-10], phrase), 'damaged')
    upload.password = phrase
    upload.action_check_file()
    expect = json.loads(params.get_param(key))
    if stage == 'archive':
        assert upload.stage == 'same'
        run = env['spx.tt.payroll.run'].browse(expect['run'])
        run.message_post(body='Temporary changed history')
        blocked(lambda: archive.status(archive.inspect(raw, phrase)), 'already contains payroll')
        env.cr.rollback()
    else:
        assert upload.stage == 'ready' and 'Payroll runs: 1' in upload.summary
        journal_count = env['account.move'].search_count([])
        env['hr.employee'].browse(expect['employee']).work_phone = 'keep-native-change'
        upload.action_restore()
        assert upload.stage == 'done' and not upload.file and not upload.password
        assert env['hr.employee'].browse(expect['employee']).work_phone == 'keep-native-change'
        assert env['account.move'].search_count([]) == journal_count
        assert archive.restore(raw, phrase) is False
        env.cr.commit()
elif stage == 'read_portable':
    import io, zipfile
    assert env.cr.dbname == 'tt_lifecycle_empty'
    assert env['spx.tt.payroll.run'].search_count([]) == 0
    wizard = env['spx.tt.payroll.backup'].with_user(admin).create({
        'mode': 'restore', 'password': 'Disposable fixture password',
        'file': base64.b64encode(Path('/var/lib/odoo/standalone.ttpay').read_bytes())})
    wizard.action_check_file()
    assert wizard.stage == 'portable' and not wizard.password
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(wizard.with_context(bin_size=False).file))) as copy:
        assert b'9500' in copy.read('payroll-register.csv')
        assert len(json.loads(copy.read('payroll-records.json'))['tables']['spx_tt_payroll_run']) == 1
    blocked(wizard.action_restore, 'Check the selected backup')
    assert env['spx.tt.payroll.run'].search_count([]) == 0
elif stage in ('keep', 'erase'):
    menu = modules.search([('name', '=', app)]).with_user(admin).button_uninstall_wizard()
    assert menu['res_model'] == 'spx.tt.payroll.removal'
    wizard = env[menu['res_model']].with_user(admin).create({'mode': stage})
    if stage == 'erase':
        assert env.cr.dbname == 'tt_lifecycle_clone'
        blocked(wizard.action_remove, 'ERASE PAYROLL')
        wizard.confirmation = 'ERASE PAYROLL'
    wizard.action_remove()
elif stage == 'clean_install':
    assert company.tt_setup_step == 'company'
    assert env['spx.tt.payroll.run'].search_count([]) == 0
    assert env['spx.tt.payroll.dashboard'].with_user(admin).action_open_workspace()['res_model'] == 'spx.tt.payroll.setup.guide'
else:
    data = json.loads(params.get_param(key))
    employee = env['hr.employee'].browse(data['employee']).exists()
    assert employee and env['ir.attachment'].browse(data['native']).raw == b'native-employee-document'
    move = env['account.move'].browse(data['move']).exists()
    assert move.state == 'posted' and set(move.line_ids.ids) == set(data['lines'])
    assert sum(move.line_ids.mapped('debit')) == sum(move.line_ids.mapped('credit')) == data['debit'] > 0
    if stage == 'erased':
        assert all(state(name) == 'uninstalled' for name in (core, app, bridge))
        assert not params.get_param(core + '.backup_portal_url')
        assert 'spx.tt.payroll.run' not in env and 'tt_payroll_run_id' not in move._fields
        env.cr.execute("SELECT to_regclass('spx_tt_payroll_run')")
        assert env.cr.fetchone() == (None,)
        assert 'tt_monthly_salary' not in employee._fields
        assert not env['ir.attachment'].browse(data['doc']).exists()
        assert not env['mail.message'].browse(data['message']).exists()
        assert not env['ir.filters'].browse(data['favorite']).exists()
        assert not env['ir.exports'].browse(data['export']).exists()
        assert not env['ir.model.data'].search_count([('module', 'in', [core, app, bridge])])
    else:
        archived = stage == 'hidden'
        assert state(app) == ('uninstalled' if archived else 'installed')
        assert env.ref(root).active != archived
        assert env.ref(bridge + '.finance_setup_menu').active != archived
        line = env['spx.tt.payroll.run.employee'].browse(data['line'])
        assert line.employee_id == employee and move.tt_payroll_run_id == line.run_id
        assert line.run_id.id == data['run'] and line.run_id.state == 'approved'
        assert line.net_pay == data['net'] and line.gross_pay == data['gross'] == 9500
        assert line._payslip_summary_values() == data['summary']
        assert env['ir.attachment'].browse(data['doc']).raw == b'private-payroll-proof'
        assert env['mail.message'].browse(data['message']).exists()
        assert env['ir.filters'].browse(data['favorite']).exists()
        assert env['ir.exports'].browse(data['export']).exists()
        assert company.tt_setup_step == 'done'
        if stage == 'hidden':
            employee.work_phone = 'changed-after-backup'
            env.cr.commit()
        elif stage == 'restored':
            assert employee.work_phone != 'changed-after-backup'
        elif stage == 'recovered':
            assert employee.work_phone == 'keep-native-change'
        elif stage == 'reopened':
            assert employee.work_phone == 'changed-after-backup'
        else:
            raise AssertionError(stage)
print('LIFECYCLE_PASS', stage)
