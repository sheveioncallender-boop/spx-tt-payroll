"""Read-only print layout; no payroll calculation or snapshot mutation."""
from reportlab.pdfbase.pdfmetrics import stringWidth
from odoo import models


SUMMARY_LABELS = (
    ('income', 'Wages'), ('additions', 'Additions'), ('gross', 'Gross pay'),
    ('paye', 'PAYE'), ('hsur', 'Health Surcharge'), ('nis', 'Employee NIS'),
    ('deductions', 'Other deductions'), ('loans', 'Loans'), ('net', 'Net pay'),
)


def wrap_print_text(value, width, size=11):
    """Bound displayed lines, including a single long word or reference."""
    result = []
    for paragraph in str(value or '').splitlines():
        line = ''
        for word in paragraph.split():
            candidate = (line + ' ' + word).strip()
            if stringWidth(candidate, 'Helvetica', size) <= width:
                line = candidate
                continue
            if line:
                result.append(line)
                line = ''
            for char in word:
                if line and stringWidth(line + char, 'Helvetica', size) > width:
                    result.append(line)
                    line = ''
                line += char
        if line:
            result.append(line)
    return result or ['']


def paginate_items(items, width, budget=10):
    """Each section has ten line/padding units per page. Never drop text.

    Long descriptions continue onto another page, with the monetary value
    printed once, on the final fragment. Section totals likewise appear once.
    """
    pages, rows, used = [], [], 0
    for item in items:
        lines = wrap_print_text(item.description or item.pay_item_id.name, width)
        if item.reference:
            lines += wrap_print_text('Ref: ' + item.reference, width)
        remaining = list(lines)
        while remaining:
            if budget - used < 2:
                pages.append(rows)
                rows, used = [], 0
            count = min(len(remaining), budget - used - 1)
            fragment, remaining = remaining[:count], remaining[count:]
            rows.append({'item': item, 'lines': fragment, 'show_amount': not remaining})
            used += count + 1
    if rows or not pages:
        pages.append(rows)
    return pages


class PayslipPrintLayout(models.Model):
    _inherit = 'spx.tt.payroll.run.employee'

    def _get_payslip_report_values(self):
        values = super()._get_payslip_report_values()
        detail_keys = ('additions', 'taxes', 'deductions', 'loans')
        # A large payment and a large outstanding loan balance need separate
        # numeric columns. Give these cases a half-page panel.
        wide = any(len('{:,.2f}'.format(rec.amount)) > 9
                   for key in detail_keys for rec in values[key])
        wide = wide or any(len('{:,.2f}'.format(rec.remaining_balance)) > 9 for rec in values['loans'])
        bands = (detail_keys[:2], detail_keys[2:]) if wide else (detail_keys,)
        widths = ({'wages': 110, 'additions': 157, 'taxes': 157, 'deductions': 157, 'loans': 110}
                  if wide else {'wages': 110, 'additions': 76, 'taxes': 106, 'deductions': 71, 'loans': 64})
        values['detail_bands'] = bands
        values['column_widths'] = (dict.fromkeys(detail_keys, 50) if wide else
                                   dict(zip(detail_keys, (23, 28, 21, 28))))
        values['detail_titles'] = dict(zip(detail_keys, ('Additions', 'Taxes', 'Deductions', 'Loans')))
        values['section_totals'] = dict(zip(detail_keys, (values['addition_total'], values['tax_total'],
                                                           values['deduction_total'], values['loan_total'])))
        pending = {key: [dict(row) for chunk in paginate_items(values[key], width, budget=100000)
                         for row in chunk] for key, width in widths.items()}
        groups = (('wages',),) + bands
        pages = []
        while not pages or any(pending.values()):
            demands = [max(sum(len(row['lines']) + 1 for row in pending[key])
                           for key in group) for group in groups]
            budgets = [min(2, demand) for demand in demands]
            remaining = (22 if not pages else 30) - sum(budgets)
            while remaining and any(b < d for b, d in zip(budgets, demands)):
                for i, demand in enumerate(demands):
                    if remaining and budgets[i] < demand:
                        budgets[i] += 1
                        remaining -= 1
            page = {}
            for group, budget in zip(groups, budgets):
                for key in group:
                    queue, rows, used = pending[key], [], 0
                    present = bool(queue) or not pages
                    while queue and budget - used >= 2:
                        row = queue[0]
                        count = min(len(row['lines']), budget - used - 1)
                        lines = row['lines'][:count]
                        row['lines'] = row['lines'][count:]
                        rows.append({'item': row['item'], 'lines': lines,
                                     'show_amount': not row['lines']})
                        used += count + 1
                        if not row['lines']:
                            queue.pop(0)
                    page[key] = {'rows': rows, 'finished': not queue, 'present': present}
            pages.append(page)
        values['print_pages'] = pages
        # Split the matrix before a long YTD amount could collide with its neighbour.
        wide_summary = any(len('{:,.2f}'.format(values['summary'][period][key])) > 10
                           for period in ('current', 'ytd') for key, _label in SUMMARY_LABELS)
        values['summary_labels'] = SUMMARY_LABELS
        values['summary_bands'] = (SUMMARY_LABELS[:5], SUMMARY_LABELS[5:]) if wide_summary else (SUMMARY_LABELS,)
        values['print_dates'] = {key: self.run_id[key].strftime('%d %b %Y') if self.run_id[key] else '-'
                                 for key in ('payment_date', 'date_start', 'date_end')}
        values['payment_state'] = 'Paid' if self.run_state == 'paid' else ('Approved - unpaid' if self.run_state == 'approved' else 'Draft - not final')
        return values
