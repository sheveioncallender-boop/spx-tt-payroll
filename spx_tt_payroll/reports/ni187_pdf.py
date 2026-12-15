"""Overlay the unmodified two-page NIB NI187; no payment or signature inferred."""
from io import BytesIO
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas


def render_ni187(template, values):
    from odoo.tools.pdf import PdfReader, PdfWriter
    if not 1 <= len(values['months']) <= 24:
        raise ValueError('Use up to 24 contribution months per NI187.')
    writer = PdfWriter()
    source = PdfReader(BytesIO(template), strict=False)
    if len(source.pages) != 2:
        raise ValueError('Expected the original two-page NI187.')
    for index, page in enumerate(source.pages):
        out = BytesIO()
        c = Canvas(out, pagesize=(612,792))
        def text(value, x, top, width, size=9, right=False):
            value = str(value)
            value.encode('cp1252')
            measured = stringWidth(value, 'Helvetica', size)
            if measured > width: size *= width/measured
            if size < 6: raise ValueError('Text does not fit the official field.')
            c.setFont('Helvetica',size)
            if right: c.drawRightString(x+width,792-top,value)
            else: c.drawString(x,792-top,value)
        def money(value, left, cents, top, end, size=9):
            whole, fraction = ('%.2f' % value).split('.')
            text(format(int(whole),','),left,top,cents-left-4,size,True)
            text(fraction,cents+3,top,end-cents-6,size)
        def datebox(value, left, top):
            parts = str(value).replace('-','')
            for char, dx in zip(parts,[6,20,34,48,66,80,96,110]):
                text(char,left+dx-3,top,7,9)
        if index == 0:
            text(values['name'],173,145,288)
            # The form has two address lines. Wrap words without truncation.
            words=' '.join(values['address'].split()).split(); lines=['']
            for word in words:
                trial=(lines[-1]+' '+word).strip()
                if stringWidth(trial,'Helvetica',9)>370 and lines[-1]: lines.append(word)
                else: lines[-1]=trial
            if len(lines)>2: raise ValueError('Address needs more than two official lines.')
            for n,line in enumerate(lines):text(line,92,176+31.4*n,370)
            for char,x in zip(values['phone'],[135,154,173,211,230,249,268]):text(char,x-3,228,8)
            for char,x in zip(values['number'],[480,497,514,530,547,563]):text(char,x-3,224,8)
            datebox(values['start'],301.5,257)
            datebox(values['end'],454.5,257)
            text(values['count'],541,291,32,9,True)
            for key,top in [('balance',347),('contributions',367),('penalty',388),('interest',409),('total',430)]:
                money(values[key],205,261,top,306)
            text(values['declarant'],74,575,185)
            text(values['position'],92,631,167)
            # Signature/date/stamp, payment details, balance C/F and official-use areas stay blank.
        else:
            if len(values['months'])>1:
                for row,m in enumerate(values['months']):
                    top=111.5+17.3*row
                    text(m['start'].replace('-','/'),34,top,58,7)
                    text(m['end'].replace('-','/'),98,top,56,7)
                    for key,left,cents,end in [('contributions',159,207,229),('penalty',232,274,296),
                                               ('interest',299,337,359),('total',362,400.44,427)]:
                        money(m[key],left,cents,top,end,7)
                    text(m['count'],430,top,62,7,True)
                for key,left,cents,end in [('contributions',159,207,229),('penalty',232,274,296),
                                           ('interest',299,337,359),('total',362,400.44,427)]:
                    money(sum(m[key] for m in values['months']),left,cents,577,end,7)
                # Counts are month-specific; do not sum the same employee across months.
        c.showPage(); c.save()
        page.merge_page(PdfReader(BytesIO(out.getvalue()),strict=False).pages[0])
        writer.add_page(page)
    writer.add_metadata({'/Title':'NI187 Contribution Summary','/Creator':'TT Payroll - Spxcorp Limited'})
    result=BytesIO();writer.write(result);return result.getvalue()
