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


def paginate_items(items, width, budget=8):
    """Each section has eight line/padding units per page. Never drop text.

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
        chunks = {key: paginate_items(values[key], width) for key, width in widths.items()}
        count = max(map(len, chunks.values()))
        values['print_pages'] = [{key: {'rows': chunks[key][index] if index < len(chunks[key]) else [],
            'finished': index == len(chunks[key]) - 1,
            'present': index < len(chunks[key])} for key in chunks} for index in range(count)]
        values['summary_labels'] = SUMMARY_LABELS
        values['print_dates'] = {key: self.run_id[key].strftime('%d %b %Y') if self.run_id[key] else '-'
                                 for key in ('payment_date', 'date_start', 'date_end')}
        values['payment_state'] = 'Paid' if self.run_state == 'paid' else ('Approved - unpaid' if self.run_state == 'approved' else 'Draft - not final')
        return values
