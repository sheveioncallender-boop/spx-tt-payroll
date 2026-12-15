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
        widths = {'wages': 92, 'additions': 190, 'taxes': 190, 'deductions': 190, 'loans': 115}
        # Share the vertical space across paired sections. Continuation pages
        # omit the overview and can carry more detail, without shrinking type.
        pending = {key: [dict(row) for chunk in paginate_items(values[key], width, budget=100000)
                         for row in chunk] for key, width in widths.items()}
        groups = (('wages',), ('additions', 'taxes'), ('deductions', 'loans'))
        pages = []
        while not pages or any(pending.values()):
            demands = [max(sum(len(row['lines']) + 1 for row in pending[key])
                           for key in group) for group in groups]
            budgets = [min(2, demand) for demand in demands]
            remaining = (12 if not pages else 22) - sum(budgets)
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
        values['summary_labels'] = SUMMARY_LABELS
        values['print_dates'] = {key: self.run_id[key].strftime('%d %b %Y') if self.run_id[key] else '-'
                                 for key in ('payment_date', 'date_start', 'date_end')}
        values['payment_state'] = 'Paid' if self.run_state == 'paid' else ('Approved - unpaid' if self.run_state == 'approved' else 'Draft - not final')
        return values
