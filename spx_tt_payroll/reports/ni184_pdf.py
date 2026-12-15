"""Fill the published NI184, preserving its Legal landscape form and notices."""
from io import BytesIO
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas


def render_ni184(template, data, employer, prepared_by, prepared_on):
    from odoo.tools.pdf import PdfReader, PdfWriter

    writer = PdfWriter()
    rows = data['rows']
    pages = (len(rows) + 10) // 11
    carried = 0.0
    for page_index in range(pages):
        group = rows[page_index*11:(page_index+1)*11]
        overlay = BytesIO()
        canvas = Canvas(overlay, pagesize=(1008, 612))

        def text(value, left, top, width, size=8, align='left'):
            value = str(value or '')
            # Never silently replace a registered name with missing glyphs.
            value.encode('cp1252')
            measured = stringWidth(value, 'Helvetica', size)
            if measured > width:
                size *= width / measured
            if size < 5:
                raise ValueError('A name or amount is too long for the NI184 field.')
            canvas.setFont('Helvetica', size)
            if align == 'right':
                canvas.drawRightString(left+width, 612-top, value)
            elif align == 'center':
                canvas.drawCentredString(left+width/2, 612-top, value)
            else:
                canvas.drawString(left, 612-top, value)

        def boxes(value, centres, top):
            for char, centre in zip(str(value), centres):
                text(char, centre-4, top, 8, align='center')

        def header_date(value, start, top):
            boxes(str(value).replace('-', ''),
                  [start+x for x in (7,21,35,49,65,80,97,111)], top)

        def row_date(value, centres, top):
            if value:
                for part, centre in zip(str(value).split('-'), centres):
                    text(part, centre-14, top, 28, 6.5, 'center')

        def amount(value, left, top, width, size=7):
            text(f'{value:,.2f}', left, top, width, size, 'right')

        text(employer['name'], 128, 78, 302, 9)
        text(employer['address1'], 105, 101, 325, 9)
        text(employer['address2'], 105, 123, 325, 9)
        boxes(employer['registration'], [604,616,628,640,652,664], 79)
        boxes(employer['centre'], [815,834,853,873,892,911], 79)
        boxes(employer['phone'], [814,831,847,880,897,914,930], 111)
        header_date(data['date_from'], 130, 146)
        header_date(data['date_to'], 283, 146)
        text(len(data['dates']), 598, 147, 12, 9, 'center')
        text(f'Page {page_index+1} of {pages}', 894, 52, 86, 7, 'right')
        if page_index:
            # The source places "$" in the middle of this narrow field.
            # Retain the brought-forward label, shifting it left for the value.
            canvas.setFillColorRGB(1, 1, 1)
            canvas.rect(907, 612-224, 72, 8, fill=1, stroke=0)
            canvas.setFillColorRGB(0, 0, 0)
            text('b/f $', 908, 222, 20, 6)
            amount(carried, 930, 222, 48, 6)
        for index, row in enumerate(group):
            top = 237+18*index
            identity = row['identity']
            text(identity['nis'], 31, top, 152, 8)
            text(identity['name'], 192, top, 230, 8)
            row_date(identity['birth'], (443,476,506), top)
            # Two lines keep both employment and separation dates in column 4.
            row_date(identity['employed'], (535,566,596), top-4)
            row_date(identity.get('last_worked'), (535,566,596), top+4)
            amount(row['salary'], 612, top, 61)
            boundaries = (677,721,766,815,860,905)
            for week, value in enumerate(row['weeks']):
                amount(value, boundaries[week]+2, top, boundaries[week+1]-boundaries[week]-5)
            amount(row['total'], 908, top, 70)
        carried = round(carried+sum(row['total'] for row in group), 2)
        text(len(group), 190, 443, 57, 9, 'center')
        amount(carried, 878, 444, 98, 10)
        text(prepared_by, 334, 572, 164, 8)
        header_date(prepared_on, 868, 584)
        # No signature, payment declaration or remittance date is fabricated.
        canvas.save()
        page = PdfReader(BytesIO(template), strict=False).pages[0]
        page.merge_page(PdfReader(BytesIO(overlay.getvalue()), strict=False).pages[0])
        writer.add_page(page)
    writer.add_metadata({'/Title': 'NI184 Statement of Contribution Paid / Due',
                         '/Creator': 'TT Payroll — Spxcorp Limited'})
    output = BytesIO()
    writer.write(output)
    return output.getvalue()
