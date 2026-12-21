"""Recover payroll-owned rows without invoking posting, payment or payroll computations."""
import hashlib
import json
import re
from datetime import datetime, timezone

from odoo import _
from odoo.exceptions import AccessError, UserError

from . import backup_file
from .lifecycle import CORE, BRIDGE

MODULES = (CORE, BRIDGE)
SHARED = ('res.company', 'hr.employee', 'account.move', 'account.move.line', 'account.payment')
SEQUENCES = ('sequence_tt_payroll_employee', 'seq_tt_payroll_run')
FRESH = CORE + '.fresh_payroll_setup'


def ident(name):
    if not re.fullmatch(r'[a-z_][a-z_0-9]*', name):
        raise ValueError('Invalid catalogue identifier')
    return '"' + name + '"'


def setup_fingerprint(env):
    """Distinguish an untouched reinstall from a partially configured payroll."""
    env.flush_all()
    digest = hashlib.sha256()
    for name in ('res.company', 'hr.employee', 'spx.tt.pay.item', 'spx.tt.pay.frequency'):
        model = env[name]
        env.cr.execute("""SELECT attname FROM pg_attribute WHERE attrelid=%s::regclass
            AND attnum>0 AND NOT attisdropped ORDER BY attname""", [model._table])
        cols = [r[0] for r in env.cr.fetchall() if name.startswith('spx.tt.') or r[0] == 'id'
                or (r[0].startswith('tt_') and r[0] in model._fields)]
        env.cr.execute('SELECT ' + ','.join(ident(c) + '::text' for c in cols)
                       + ' FROM ' + ident(model._table) + ' ORDER BY id')
        for row in env.cr.fetchall():
            digest.update(json.dumps(row, separators=(',', ':')).encode())
    return digest.hexdigest()


class PayrollArchive:
    def __init__(self, env):
        if not env.user.has_group('base.group_system'):
            raise AccessError(_('Only a Settings administrator can back up or restore payroll.'))
        self.env = env(user=1)
        self.cr = env.cr
        companies = self.env['res.company'].with_context(active_test=False).search([])
        if set(companies.ids) - set(env.user.company_ids.ids) and not env.su:
            raise AccessError(_('This database-wide payroll file requires access to every company.'))
        env.flush_all()
        self.origin = self.env['ir.config_parameter'].get_param('database.secret')
        if not self.origin:
            raise UserError(_('The original Odoo database identity is unavailable.'))
        self.companies = companies
        self.owned = {}
        self.shared = {}
        self.shared_fields = {}
        self.links = {}
        self.column_cache = {}
        self.metadata = self.env['ir.model.data']
        declared = self.metadata.search([('module', 'in', MODULES), ('model', '=', 'ir.model')])
        names = self.env['ir.model'].browse(declared.mapped('res_id')).exists().mapped('model')
        for name in sorted(names):
            model = self.env[name]
            if name.startswith('spx.tt.') and model._auto and not model._transient:
                self.owned[model._table] = name
        decl = self.metadata.search([('module', 'in', MODULES), ('model', '=', 'ir.model.fields')])
        for fielddef in self.env['ir.model.fields'].browse(decl.mapped('res_id')).exists():
            name, fname = fielddef.model, fielddef.name
            if name not in names and name not in SHARED:
                continue
            model = self.env[name]
            if model._table not in self.owned and (name not in SHARED or not fname.startswith('tt_')):
                continue
            if name in SHARED:
                self.shared_fields[fielddef.id] = (name, fname)
            field = model._fields.get(fname)
            if not field or not field.store:
                continue
            if field.type == 'many2many' and field.relation:
                self.links[field.relation] = sorted((field.column1, field.column2))
            elif name in SHARED and fname in self._columns(model._table):
                self.shared.setdefault(model._table, []).append(fname)
        self.side = {
            'ir_attachment': ('res_model', None), 'mail_message': ('model', None),
            'mail_followers': ('res_model', None), 'mail_activity': ('res_model', None),
            'ir_filters': ('model_id', None), 'ir_exports': ('resource', None),
            'mail_tracking_value': ('mail_message_id', 'mail_message'),
            'ir_exports_line': ('export_id', 'ir_exports'),
        }
        self.side_links = {}
        for model, field, parent in [('mail.message', 'attachment_ids', 'mail_message'),
                                     ('mail.followers', 'subtype_ids', 'mail_followers'),
                                     ('mail.message', 'partner_ids', 'mail_message'),
                                     ('mail.activity', 'attachment_ids', 'mail_activity')]:
            rel = self.env[model]._fields[field]
            self.side_links[rel.relation] = (rel.column1, rel.column2, parent)
        self.versions = {m.name: m.latest_version for m in self.env['ir.module.module'].search([
            ('name', 'in', MODULES), ('state', '=', 'installed')])}

    def _columns(self, table):
        if table not in self.column_cache:
            self.cr.execute("""SELECT a.attname, a.attnotnull, target.relname
                FROM pg_attribute a
                LEFT JOIN pg_constraint fk ON fk.conrelid=a.attrelid AND fk.contype='f'
                    AND fk.conkey=ARRAY[a.attnum]
                LEFT JOIN pg_class target ON target.oid=fk.confrelid
                WHERE a.attrelid=%s::regclass AND a.attnum>0 AND NOT a.attisdropped
                    AND a.attgenerated='' ORDER BY a.attname""", [table])
            self.column_cache[table] = {name: (required, target) for name, required, target in self.cr.fetchall()}
        return self.column_cache[table]

    def _rows(self, table, cols=None, where='TRUE', args=()):
        cols = sorted(cols or self._columns(table))
        projection = ','.join(ident(c) + '::text' for c in cols)
        order = 'id' if 'id' in cols else ','.join(ident(c) for c in cols)
        self.cr.execute(f'SELECT {projection} FROM {ident(table)} WHERE {where} ORDER BY {order}', args)
        return [dict(zip(cols, row)) for row in self.cr.fetchall()]

    def _seed_ids(self):
        seeds = self.metadata.search([('module', 'in', MODULES), ('model', 'in', list(self.owned.values()))])
        return {r.module + '.' + r.name: [self.env[r.model]._table, str(r.res_id)] for r in seeds}

    def _sequences(self):
        result = {}
        for name in SEQUENCES:
            seq = self.env.ref(CORE + '.' + name, raise_if_not_found=False)
            if not seq:
                continue
            if seq.use_date_range:
                raise UserError(_('Year-specific payroll sequence ranges are not supported by this backup version.'))
            result[name] = {k: seq[k] for k in ('number_next_actual', 'number_increment', 'padding', 'prefix', 'suffix')}
        return result

    def _read_tables(self):
        result = {t: self._rows(t) for t in self.owned}
        for table, cols in self.shared.items():
            where = 'TRUE'
            if table.startswith('account_'):
                where = ' OR '.join(ident(c) + ' IS NOT NULL' for c in cols)
            result[table] = self._rows(table, ['id', *cols], where)
        for table, cols in self.links.items():
            result[table] = self._rows(table, cols)
        names = list(self.owned.values())
        for table, (col, parent) in self.side.items():
            if parent:
                where, args = ident(col) + '=ANY(%s)', [[int(r['id']) for r in result[parent]]]
            else:
                where, args = ident(col) + '=ANY(%s)', [names]
            if table == 'mail_tracking_value':
                where += ' OR field_id=ANY(%s)'
                args.append(list(self.shared_fields))
            elif table == 'ir_attachment':
                where += ' OR (res_model,res_field) IN (SELECT model,name FROM ir_model_fields WHERE id=ANY(%s))'
                args.append(list(self.shared_fields))
            if table == 'mail_activity':
                # res_model is related; the stored reference is res_model_id.
                where = 'res_model_id IN (SELECT id FROM ir_model WHERE model=ANY(%s))'
            result[table] = self._rows(table, where=where, args=args)
        for table, (src, dst, parent) in self.side_links.items():
            result[table] = self._rows(table, [src, dst], ident(src) + '=ANY(%s)',
                                       [[int(r['id']) for r in result[parent]]])
        for row in result['ir_attachment']:
            att = self.env['ir.attachment'].browse(int(row['id']))
            if att.type == 'binary':
                raw = att.raw or b''
                if att.file_size and len(raw) != att.file_size:
                    raise UserError(_('Payroll document %s cannot be read in full.', att.name))
                row.update(store_fname=None, db_datas='\\x' + raw.hex())
        return result

    def _ledger(self, tables):
        if BRIDGE not in self.versions:
            return ''
        run_moves = [int(r['id']) for r in tables.get('account_move', [])]
        line_ids = [int(r['id']) for r in tables.get('account_move_line', [])]
        payments = [int(r['payment_id']) for r in tables.get('spx_tt_payment_source_line_rel', [])]
        bills = set()
        for table in (*self.owned, *self.links):
            for col, (_, target) in self._columns(table).items():
                if target == 'account_bank_statement_line':
                    bills.update(int(r[col]) for r in tables[table] if r.get(col))
        self.cr.execute("""SELECT move_id FROM account_payment WHERE id=ANY(%s)
            UNION SELECT move_id FROM account_bank_statement_line WHERE id=ANY(%s)
            UNION SELECT move_id FROM account_move_line WHERE id=ANY(%s)""", [payments, list(bills), line_ids])
        run_moves.extend(r[0] for r in self.cr.fetchall() if r[0])
        # Follow both ends of bank and liability matches, including reversals.
        pending = set(run_moves)
        connected = set()
        while pending:
            batch = sorted(pending)
            connected.update(pending)
            self.cr.execute("""SELECT id FROM account_move WHERE reversed_entry_id=ANY(%s)
                UNION SELECT reversed_entry_id FROM account_move WHERE id=ANY(%s)
                UNION SELECT other.move_id FROM account_move_line src
                    JOIN account_partial_reconcile p ON p.debit_move_id=src.id OR p.credit_move_id=src.id
                    JOIN account_move_line other ON other.id=CASE WHEN p.debit_move_id=src.id
                        THEN p.credit_move_id ELSE p.debit_move_id END
                    WHERE src.move_id=ANY(%s)""", [batch, batch, batch])
            pending = {r[0] for r in self.cr.fetchall() if r[0]} - connected
        run_moves = sorted(connected)
        moves = self._rows('account_move', ['id', 'name', 'company_id', 'date', 'state', 'journal_id'],
                           'id=ANY(%s)', [run_moves])
        lines = self._rows('account_move_line', ['id', 'move_id', 'account_id', 'partner_id', 'debit', 'credit',
            'amount_currency', 'currency_id', 'amount_residual', 'amount_residual_currency'], 'move_id=ANY(%s)', [run_moves])
        ids = [int(r['id']) for r in lines]
        matches = self._rows('account_partial_reconcile', ['id', 'debit_move_id', 'credit_move_id', 'amount',
            'debit_amount_currency', 'credit_amount_currency'], 'debit_move_id=ANY(%s) OR credit_move_id=ANY(%s)', [ids, ids])
        pay = self._rows('account_payment', ['id', 'state', 'move_id', 'amount', 'partner_id'], 'id=ANY(%s) OR move_id=ANY(%s)', [payments, run_moves])
        bank = self._rows('account_bank_statement_line', ['id', 'move_id', 'amount', 'payment_ref'],
                          'move_id=ANY(%s)', [run_moves])
        # A more recent payroll could otherwise lose its source link during an
        # erase and be paid again from an older snapshot. Shared journals are
        # deliberately conservative when someone posts there after the backup.
        journals = {int(row['journal_id']) for row in tables['spx_tt_payroll_account_setup'] if row.get('journal_id')}
        origins = {entry['id'] for entry in tables.get('account_move', [])}
        journals.update(int(row['journal_id']) for row in moves if row['id'] in origins)
        self.cr.execute("""SELECT id FROM account_move WHERE move_type='entry'
            AND (journal_id=ANY(%s) OR ref LIKE 'TT/PR/%%') ORDER BY id""", [sorted(journals)])
        journal_ids = [r[0] for r in self.cr.fetchall()]
        return hashlib.sha256(json.dumps([moves, lines, matches, pay, bank, journal_ids], sort_keys=True).encode()).hexdigest()

    def _metadata_refs(self, tables):
        # Module field, model and action IDs can change during erase/reinstall.
        found = {}
        for table, rows in tables.items():
            for col, (_, target) in self._columns(table).items():
                if target not in ('ir_model', 'ir_model_fields', 'ir_act_window', 'ir_actions'):
                    continue
                ids = {int(r[col]) for r in rows if r.get(col)}
                if not ids:
                    continue
                model = {'ir_model': 'ir.model', 'ir_model_fields': 'ir.model.fields',
                         'ir_act_window': 'ir.actions.act_window', 'ir_actions': 'ir.actions.actions'}[target]
                refs = self.env[model].browse(ids).get_external_id()
                found[table + '.' + col] = {str(i): ref for i, ref in refs.items() if ref}
        return found

    def _native_refs(self, tables):
        refs = {}
        for table, rows in tables.items():
            if table in self.shared:
                refs.setdefault(table, set()).update(int(r['id']) for r in rows)
            for col, (_, dest) in self._columns(table).items():
                if (not dest or dest in self.owned or dest in self.side or dest.startswith('ir_')
                        or dest == 'mail_message'):
                    continue
                refs.setdefault(dest, set()).update(int(r[col]) for r in rows if r.get(col))
        result = {}
        for table, ids in refs.items():
            if ids:
                cols = ['id'] + [c for c in ['create_date', 'company_id'] if c in self._columns(table)]
                result[table] = self._rows(table, cols, 'id=ANY(%s)', [sorted(ids)])
        return result

    def export(self, password):
        tables = self._read_tables()
        data = dict(format=1, created=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'),
                    companies=self.companies.mapped('name'), versions=self.versions, tables=tables,
                    people={str(e.id): e.name for e in self.env['hr.employee'].with_context(active_test=False).search([])},
                    seeds=self._seed_ids(), sequences=self._sequences(), ledger=self._ledger(tables),
                    refs=self._metadata_refs(tables), native=self._native_refs(tables))
        return backup_file.pack(data, password, self.origin)

    def inspect(self, file, password):
        data = backup_file.unpack(file, password, self.origin)
        return self.check(data)

    def check(self, data):
        if data.get('versions') != self.versions:
            raise UserError(_('Install the matching payroll release shown in the file before restoring.'))
        tables = data['tables']
        if (set(tables) != set(self.owned) | set(self.shared) | set(self.links) | set(self.side) | set(self.side_links)
                or data['seeds'] != self._seed_ids()):
            raise UserError(_('The installed payroll schema or standard payroll records differ from this backup.'))
        for key, mapping in data['refs'].items():
            table, col = key.split('.')
            translated = {}
            for original, xid in mapping.items():
                record = self.env.ref(xid, raise_if_not_found=False)
                if not record:
                    raise UserError(_('A required Odoo reference is missing: %s', xid))
                translated[original] = str(record.id)
            for row in tables[table]:
                if row[col] in translated:
                    row[col] = translated[row[col]]
        for table, expected in data['native'].items():
            ids = [int(row['id']) for row in expected]
            if self._rows(table, list(expected[0]), 'id=ANY(%s)', [ids]) != expected:
                raise UserError(_('Required shared Odoo records have changed or are missing (%s).', table))
        if self._ledger(tables) != data['ledger']:
            raise UserError(_('Payroll journal activity, linked payments or reconciliations have changed. Restore stopped to protect Accounting.'))
        return data

    def _fresh(self, data):
        seeds = set((table, rid) for table, rid in data['seeds'].values())
        for table in self.owned:
            if any((table, row['id']) not in seeds for row in self._rows(table, ['id'])):
                return False
        baseline = self.env['ir.config_parameter'].get_param(FRESH)
        return bool(baseline and baseline == setup_fingerprint(self.env))

    def _same(self, current, data):
        expected = data['tables']
        # Native employee messages survive erasure. Reinstallation can add
        # tracking rows to them while applying fresh employee defaults.
        own_messages = {r['id'] for r in current['mail_message']}
        saved_tracking = {r['id'] for r in expected['mail_tracking_value']}
        current['mail_tracking_value'] = [r for r in current['mail_tracking_value']
            if r['id'] in saved_tracking or r['mail_message_id'] in own_messages]
        return current == expected and self._sequences() == data['sequences']

    def status(self, data):
        current = self._read_tables()
        if self._same(current, data):
            return 'same'
        if not self._fresh(data):
            raise UserError(_('This installation already contains payroll. Restore into a freshly reinstalled payroll workspace to protect existing history.'))
        for table in self.shared:
            if table.startswith('account_') and current[table]:
                raise UserError(_('Existing payroll links in Accounting prevent a restore.'))
        return 'ready'

    def _insert(self, table, values, seeded):
        cols = sorted(values)
        names = ','.join(map(ident, cols))
        params = ','.join(['%s'] * len(cols))
        stmt = f'INSERT INTO {ident(table)} ({names}) VALUES ({params})'
        if seeded:
            stmt += ' ON CONFLICT (id) DO UPDATE SET ' + ','.join(
                f'{ident(c)}=EXCLUDED.{ident(c)}' for c in cols if c != 'id')
        self.cr.execute(stmt, [values[c] for c in cols])

    def _update(self, table, rowid, values):
        self.cr.execute(f'UPDATE {ident(table)} SET ' + ','.join(ident(c) + '=%s' for c in values) +
                        ' WHERE id=%s', [*values.values(), rowid])
        if self.cr.rowcount != 1:
            raise UserError(_('A required record is missing from %s.', table))

    def restore(self, file, password):
        self.env.flush_all()
        with self.cr.savepoint():
            # Serialize restores with business writes and reconciliation changes.
            lock = set(self.owned) | set(self.shared) | set(self.links) | set(self.side) | set(self.side_links)
            if BRIDGE in self.versions:
                lock.update(('account_move', 'account_move_line', 'account_payment', 'account_partial_reconcile'))
            self.cr.execute('LOCK TABLE ' + ','.join(map(ident, sorted(lock))) + ' IN SHARE ROW EXCLUSIVE MODE NOWAIT')
            data = self.inspect(file, password)
            if self.status(data) == 'same':
                return False
            tables = data['tables']
            pending = set(self.owned) | set(self.side)
            seeded = {tuple(pair) for pair in data['seeds'].values()}
            patches = []
            while pending:
                progressed = False
                for table in sorted(pending):
                    columns = self._columns(table)
                    required = {dest for col, (mandatory, dest) in columns.items()
                                if mandatory and dest != table and any(r.get(col) for r in tables[table])}
                    if required & pending:
                        continue
                    for row in tables[table]:
                        changes = {c: row[c] for c, (mandatory, target) in columns.items()
                                   if not mandatory and target in pending and row.get(c) is not None}
                        values = dict(row, **dict.fromkeys(changes))
                        self._insert(table, values, (table, row['id']) in seeded)
                        if changes:
                            patches.append((table, row['id'], changes))
                    pending.remove(table)
                    progressed = True
                if not progressed:
                    raise UserError(_('Payroll recovery found a required circular reference.'))
            for table, rid, changes in patches:
                self._update(table, rid, changes)
            for table in self.shared:
                for row in tables[table]:
                    self._update(table, row['id'], {k: v for k, v in row.items() if k != 'id'})
            for table in sorted(set(self.links) | set(self.side_links)):
                for row in tables[table]:
                    self._insert(table, row, False)
            for table in self.owned:
                self.cr.execute("SELECT pg_get_serial_sequence(%s,'id')", [table])
                seq = self.cr.fetchone()[0]
                if seq and tables[table]:
                    self.cr.execute(f'SELECT max(id) FROM {ident(table)}')
                    maximum = self.cr.fetchone()[0]
                    self.cr.execute('SELECT pg_sequence_last_value(%s::regclass)', [seq])
                    last = self.cr.fetchone()[0] or 0
                    if maximum > last:
                        self.cr.execute('SELECT setval(%s::regclass,%s,true)', [seq, maximum])
            self.env.invalidate_all(flush=False)
            for name, values in data['sequences'].items():
                self.env.ref(CORE + '.' + name).write(values)
            if not self._same(self._read_tables(), data) or self._ledger(tables) != data['ledger']:
                raise UserError(_('The restored payroll differs from the saved records. Recovery was cancelled.'))
            self.env['ir.config_parameter'].set_param(FRESH, False)
            return True
