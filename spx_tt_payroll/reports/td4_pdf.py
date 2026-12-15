"""Fill the original IRD AcroForm; never redraw or replace the Ministry form.

Only existing field values and their appearance streams are changed. The
print-only variant places those same appearances on the original page and
removes the widgets. Only the IRD-permitted PENSION label may be added;
no employer signature, initials or certification stamp is fabricated.
"""
from io import BytesIO
from reportlab.pdfgen.canvas import Canvas
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.lib.utils import simpleSplit

FIELD_MAP = {
    'Year': 'year', 'year2': 'year',
    'EMPLOYEES NAME AND RESIDENTIAL ADDRESS': 'employee_block',
    'EMPLOYERS NAME AND ADDRESS': 'employer_block',
    'Employees BIR File Number': 'employee_bir',
    'Employees NIS Number': 'employee_nis',
    'Employers PAYE File Number': 'employer_paye',
    'Employers BIR File Number': 'employer_bir',
    '1 Total Deductions as perTD1 0 1': 'td1_deductions',
    '2 Weeks Employed 0 1': 'weeks_employed',
    '3 Remuneration before Deductions 0 1': 'remuneration',
    '4 Commissions 0 1': 'commission',
    '5 Taxable Allowances IT76 0 1': 'allowance_it76',
    'Travelling 0 1': 'travel_allowance', 'Other 0 1': 'other_allowance',
    '7 Income relating to previous years paid in current year 0 1': 'previous_income',
    '8 Saving Plan Withdrawals of Contributions made by Company 0 1': 'savings_plan',
    '9 GROSS EARNINGS 38 0 1': 'gross_earnings',
    'Employers Contribution to Approved Fund ContractSect 1346 0 1': 'employer_fund',
    'Travelling Dispensation only 0 1': 'travel_dispensation',
    '11 Employees Contribution to Companys Approved Pension Fund PlanScheme 0 1': 'employee_pension',
    '12 National Insurance Deducted 0 1': 'nis',
    '13 Income Tax Deducted PAYE 0 1': 'paye',
    'Health Surcharge Number of Weeks': 'hs_weeks',
    'Health Surcharge Weeks at 8.25': 'hs_high_weeks',
    'Health Surcharge Weeks at 4.80': 'hs_low_weeks',
    'Health Surcharge Deducted': 'hs',
}
MONEY = {'td1_deductions', 'remuneration', 'commission', 'allowance_it76',
         'travel_allowance', 'other_allowance', 'previous_income', 'savings_plan',
         'gross_earnings', 'employer_fund', 'travel_dispensation', 'employee_pension',
         'nis', 'paye', 'hs'}


def _field_name(widget):
    parts = [str(widget.get('/T', ''))]
    while widget.get('/Parent'):
        widget = widget['/Parent'].get_object()
        parts.insert(0, str(widget.get('/T', '')))
    return '.'.join(parts)


def render_td4(template, values, editable=True, pension=False):
    from odoo.tools.pdf import PdfReader, PdfWriter, generic
    N, D = generic.NameObject, generic.DictionaryObject
    writer = PdfWriter()
    reader = PdfReader(BytesIO(template), strict=False)
    writer.clone_document_from_reader(reader)
    # PyPDF2 2.x clones the catalog but leaves /Pages pointing to the
    # reader's original tree. Use the writer's imported pages so added
    # content (the permitted pension label) survives editable exports too.
    writer._root_object[N('/Pages')] = writer._pages
    page = writer.pages[0]
    if pension:
        # Apply to the writer's page: pypdf 4.0 can discard a reader-page
        # merge while cloning the original document's indirect page tree.
        label = BytesIO()
        stamp = Canvas(label, pagesize=(576, 360))
        stamp.setFont('Helvetica-Bold', 10)
        stamp.drawCentredString(477, 295, 'PENSION')
        stamp.save()
        page.merge_page(PdfReader(BytesIO(label.getvalue()), strict=False).pages[0])
    form = writer._root_object['/AcroForm']
    form[N('/NeedAppearances')] = generic.BooleanObject(False)
    flat = BytesIO()
    canvas = Canvas(flat, pagesize=(576, 360))
    font_ref = writer._add_object(D({N('/Type'): N('/Font'), N('/Subtype'): N('/Type1'),
        N('/BaseFont'): N('/Helvetica'), N('/Encoding'): N('/WinAnsiEncoding')}))
    seen = set()
    for reference in page['/Annots']:
        widget = reference.get_object()
        key = FIELD_MAP.get(_field_name(widget))
        if not key:
            raise ValueError('The official TD4 template contains an unrecognised field.')
        seen.add(_field_name(widget))
        value = values[key]
        text = f'{value:.2f}' if key in MONEY else str(value if value is not None else '')
        text.encode('cp1252')  # Do not silently substitute missing name glyphs.
        left, bottom, right, top = map(float, widget['/Rect'])
        rotation = int(widget.get('/MK', {}).get('/R', 0))
        width, height = right-left, top-bottom
        if rotation == 90:
            width, height = height, width
        multiline = key in ('employee_block', 'employer_block')
        size = 14 if key == 'year' and not rotation else 9
        while size >= 5:
            lines = []
            for paragraph in text.splitlines() or ['']:
                lines.extend(simpleSplit(paragraph, 'Helvetica', size, width-4) if multiline else [paragraph])
            if (all(stringWidth(line, 'Helvetica', size) <= width-4 for line in lines)
                    and len(lines)*size*1.15 <= height-3):
                break
            size -= .25
        if size < 5:
            raise ValueError('A TD4 name, address or amount does not fit the official field. Check its length before printing.')
        # Build a local appearance stream, keeping the original widget, name,
        # rectangle and parent. A correct AP also displays in browser viewers
        # that do not regenerate AcroForm appearances.
        appearance = BytesIO()
        ap_canvas = Canvas(appearance, pagesize=(width, height))
        def draw(c):
            # The published HS amount field has its own white background and
            # black border in its original appearance. Retain these in both
            # outputs; otherwise the smaller box in the underlying scan shows
            # through and makes a correctly fitted amount appear clipped.
            appearance_style = widget.get('/MK', {})
            if appearance_style.get('/BG') is not None:
                c.setFillColorRGB(*map(float, appearance_style['/BG']))
                c.rect(0, 0, width, height, fill=1, stroke=0)
            if appearance_style.get('/BC') is not None:
                c.setStrokeColorRGB(*map(float, appearance_style['/BC']))
                c.setLineWidth(1)
                c.rect(.5, .5, width-1, height-1, fill=0, stroke=1)
            c.setFillColorRGB(0, 0, 0)
            c.setFont('Helvetica', size)
            y = height-size-2 if multiline else (height-size)/2+1
            for line in lines:
                if multiline:
                    c.drawString(2, y, line)
                else:
                    c.drawCentredString(width/2, y, line)
                y -= size*1.15
        draw(ap_canvas)
        ap_canvas.showPage()
        ap_canvas.save()
        ap_page = PdfReader(BytesIO(appearance.getvalue()), strict=False).pages[0]
        stream = generic.DecodedStreamObject()
        stream.set_data(ap_page.get_contents().get_data())
        stream.update({N('/Type'): N('/XObject'), N('/Subtype'): N('/Form'),
            # Decimal strings avoid PyPDF2 expanding binary floats into very
            # long literals that stricter PDF editors reject when reopening.
            N('/BBox'): generic.ArrayObject([generic.FloatObject(str(round(x, 6))) for x in (0, 0, width, height)]),
            N('/Resources'): D({N('/Font'): D({N('/F1'): font_ref})})})
        if rotation == 90:
            stream[N('/Matrix')] = generic.ArrayObject([generic.FloatObject(str(round(x, 6))) for x in (0, 1, -1, 0, height, 0)])
        widget[N('/AP')] = D({N('/N'): writer._add_object(stream)})
        widget[N('/V')] = generic.TextStringObject(text)
        widget[N('/DV')] = generic.TextStringObject(text)
        # Default appearance is used when the user edits a downloaded field.
        widget[N('/DA')] = generic.TextStringObject(f'/Helv {size} Tf 0 g')
        widget[N('/Ff')] = generic.NumberObject(4096 if multiline else 0)
        widget[N('/F')] = generic.NumberObject(4)
        for name in ('/AA', '/MaxLen'):
            widget.pop(name, None)
        canvas.saveState()
        canvas.translate(left, bottom)
        if rotation == 90:
            canvas.translate(height, 0)
            canvas.rotate(90)
        draw(canvas)
        canvas.restoreState()
    if seen != set(FIELD_MAP):
        raise ValueError('The official TD4 template does not match the verified field mapping.')
    # Ensure /Helv is available for subsequent edits in PDF readers.
    resources = form.get('/DR', D())
    fonts = resources.get('/Font', D())
    fonts[N('/Helv')] = font_ref
    resources[N('/Font')] = fonts
    form[N('/DR')] = resources
    form.pop('/CO', None)
    canvas.showPage()
    canvas.save()
    if not editable:
        page.pop('/Annots', None)
        page.merge_page(PdfReader(BytesIO(flat.getvalue()), strict=False).pages[0])
        # PyPDF2 2.x can retain the reader's page tree after clone_document.
        # A clean writer guarantees that the modified, annotation-free page
        # is the only output page on all Odoo-supported PDF backends.
        clean_writer = PdfWriter()
        clean_writer.add_page(page)
        clean_writer._root_object.pop('/AcroForm', None)
        writer = clean_writer
    writer.add_metadata({'/Title': f'TD4 {values["year"]}', '/Creator': 'TT Payroll — Spxcorp Limited'})
    output = BytesIO()
    writer.write(output)
    return output.getvalue()
