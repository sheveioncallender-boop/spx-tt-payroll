import base64
import binascii
from datetime import datetime, timezone

from psycopg2 import IntegrityError, errors

from odoo import _, fields, models
from odoo.exceptions import UserError

from ..payroll_archive import PayrollArchive


class PayrollBackup(models.TransientModel):
    _name = 'spx.tt.payroll.backup'
    _description = 'TT Payroll Backup and Restore'
    _transient_max_hours = 0.25

    mode = fields.Selection([('backup', 'Back Up Payroll'), ('restore', 'Restore Payroll')],
                            default='backup', required=True)
    stage = fields.Selection([('start', 'Choose file'), ('download', 'Download'), ('ready', 'Ready to restore'),
                              ('same', 'Already restored'), ('done', 'Restored')], default='start', readonly=True)
    password = fields.Char(string='Backup password', copy=False)
    file = fields.Binary(string='Payroll file', attachment=False)
    filename = fields.Char()
    summary = fields.Text(readonly=True)

    def _window(self):
        return dict(type='ir.actions.act_window', name=_('Payroll Backup and Restore'), res_model=self._name,
                    res_id=self.id, view_mode='form', target='new')

    def _bytes(self):
        try:
            return base64.b64decode(self.with_context(bin_size=False).file or b'', validate=True)
        except (ValueError, binascii.Error):
            raise UserError(_('Upload the original .ttpay file.')) from None

    def action_create_file(self):
        self.ensure_one()
        archive = PayrollArchive(self.env)
        raw = archive.export(self.password)
        stamp = datetime.now(timezone.utc).strftime('%Y-%m-%d_%H%M%S_UTC')
        self.write(dict(file=base64.b64encode(raw), filename='TT-Payroll_' + stamp + '.ttpay',
                        password=False, stage='download'))
        return self._window()

    def action_check_file(self):
        self.ensure_one()
        archive = PayrollArchive(self.env)
        data = archive.inspect(self._bytes(), self.password)
        status = archive.status(data)
        tables = data['tables']
        self.write({'summary': _('Saved %(date)s\nCompanies: %(companies)s\nPayroll runs: %(runs)s\nEmployee payslips / run rows: %(lines)s',
                        date=data['created'], companies=', '.join(data['companies']),
                        runs=len(tables['spx_tt_payroll_run']), lines=len(tables['spx_tt_payroll_run_employee'])),
                    'stage': status, **({'password': False} if status == 'same' else {})})
        return self._window()

    def action_restore(self):
        self.ensure_one()
        archive = PayrollArchive(self.env)
        if self.stage != 'ready' or self.mode != 'restore':
            raise UserError(_('Check the selected backup first.'))
        try:
            changed = archive.restore(self._bytes(), self.password)
        except errors.LockNotAvailable:
            raise UserError(_('Payroll or Accounting is busy. Try restoring again after the current operation finishes.')) from None
        except IntegrityError:
            raise UserError(_('An existing Odoo record conflicts with this backup. No payroll records were restored.')) from None
        self.write(dict(file=False, password=False, stage='done' if changed else 'same'))
        return self._window()
