"""Tiny, dependency-free writers for the demo documents: text PDFs (invoices, contracts) and
Word .docx files (policies). Standard library only, so the generator runs anywhere Python 3.10+
does and gives byte-identical output for the same seed (no timestamps are written).
"""
import io
import re
import zipfile
from xml.sax.saxutils import escape

# ---------------------------------------------------------------- PDF

PAGE_W, PAGE_H = 612, 792  # US Letter in points


def _pdf_text(s):
    b = s.encode("cp1252", errors="replace")  # WinAnsiEncoding covers £, €, ¥
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


class Pdf:
    """Collects pages of positioned text and simple lines, then writes a PDF 1.4 file."""

    FONTS = {"R": "Helvetica", "B": "Helvetica-Bold", "M": "Courier"}

    def __init__(self, title):
        self.title = title
        self.pages = []
        self.new_page()

    def new_page(self):
        self.ops = []
        self.pages.append(self.ops)
        self.y = PAGE_H - 54

    def text(self, x, y, s, size=10, font="R"):
        self.ops.append(b"BT /F%s %d Tf %d %d Td (" % (font.encode(), size, x, y) + _pdf_text(s) + b") Tj ET")

    def line(self, x1, y1, x2, y2, width=0.6):
        self.ops.append(b"%.1f w %d %d m %d %d l S" % (width, x1, y1, x2, y2))

    def rect(self, x, y, w, h, gray=0.92):
        self.ops.append(b"%.2f g %d %d %d %d re f 0 g" % (gray, x, y, w, h))

    # flowing helpers (top-down cursor)
    def ensure(self, needed):
        if self.y - needed < 54:
            self.new_page()

    def para(self, s, size=10, font="R", x=54, width_chars=None, gap=4):
        width_chars = width_chars or int(504 / (size * 0.5))
        for ln in wrap(s, width_chars):
            self.ensure(size + 2)
            self.text(x, self.y, ln, size, font)
            self.y -= size + 3
        self.y -= gap

    def row(self, cols, size=9, font="R"):
        """cols: list of (x, text, align) with align 'l' or 'r' (right edge at x)."""
        self.ensure(size + 4)
        for x, s, align in cols:
            if align == "r":
                x = x - int(len(s) * size * 0.52)
            self.text(x, self.y, s, size, font)
        self.y -= size + 5

    def bytes(self):
        objs = []
        font_ids = {}
        objs.append(None)  # 1 catalog
        objs.append(None)  # 2 pages
        for key, name in self.FONTS.items():
            objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>" % name.encode())
            font_ids[key] = len(objs)
        fonts = b" ".join(b"/F%s %d 0 R" % (k.encode(), v) for k, v in font_ids.items())
        page_ids = []
        for ops in self.pages:
            stream = b"\n".join(ops)
            objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
            content_id = len(objs)
            objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Resources << /Font << %s >> >> /Contents %d 0 R >>"
                        % (PAGE_W, PAGE_H, fonts, content_id))
            page_ids.append(len(objs))
        objs[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
        objs[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % i for i in page_ids), len(page_ids))
        objs.append(b"<< /Title (" + _pdf_text(self.title) + b") /Producer (demo-data generator) >>")
        info_id = len(objs)
        out = io.BytesIO()
        out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, o in enumerate(objs, 1):
            offsets.append(out.tell())
            out.write(b"%d 0 obj\n" % i + o + b"\nendobj\n")
        xref = out.tell()
        out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1))
        for off in offsets:
            out.write(b"%010d 00000 n \n" % off)
        out.write(b"trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, info_id, xref))
        return out.getvalue()


def wrap(s, width):
    words, lines, cur = s.split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}" if cur else w
    if cur:
        lines.append(cur)
    return lines or [""]


# ---------------------------------------------------------------- DOCX

_CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
</Types>"""
_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
</Relationships>"""
_DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""
_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles {_W}>
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/><w:sz w:val="22"/></w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="120"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="240"/></w:pPr><w:rPr><w:b/><w:color w:val="0F5F78"/><w:sz w:val="40"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:color w:val="0F5F78"/><w:sz w:val="30"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="200" w:after="80"/><w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:b/><w:sz w:val="25"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="ListBullet"><w:name w:val="List Bullet"/><w:basedOn w:val="Normal"/><w:pPr><w:ind w:left="360" w:hanging="240"/><w:spacing w:after="60"/></w:pPr></w:style>
</w:styles>"""


def _runs(text):
    """**bold** segments become bold runs."""
    out = []
    for i, part in enumerate(re.split(r"\*\*", text)):
        if not part:
            continue
        rpr = "<w:rPr><w:b/></w:rPr>" if i % 2 else ""
        out.append(f'<w:r>{rpr}<w:t xml:space="preserve">{escape(part)}</w:t></w:r>')
    return "".join(out)


def _p(text, style=None):
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{ppr}{_runs(text)}</w:p>"


def _table(rows):
    border = "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
                     for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
    xml = [f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>{border}</w:tblBorders></w:tblPr>']
    for r, cells in enumerate(rows):
        xml.append("<w:tr>")
        for c in cells:
            shade = '<w:shd w:val="clear" w:color="auto" w:fill="E6EFF2"/>' if r == 0 else ""
            text = f"**{c}**" if r == 0 else c
            xml.append(f"<w:tc><w:tcPr>{shade}</w:tcPr>{_p(text)}</w:tc>")
        xml.append("</w:tr>")
    xml.append("</w:tbl>")
    return "".join(xml) + "<w:p/>"


def markdown_to_docx(md, title):
    """Converts the small Markdown subset used by content/policies (#, ##, ###, -, | tables,
    **bold**, paragraphs) into a .docx file and returns its bytes."""
    body, table = [], []
    for raw in md.splitlines():
        line = raw.rstrip()
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                table.append(cells)
            continue
        if table:
            body.append(_table(table))
            table = []
        if not line:
            continue
        if line.startswith("# "):
            body.append(_p(line[2:], "Title"))
        elif line.startswith("## "):
            body.append(_p(line[3:], "Heading1"))
        elif line.startswith("### "):
            body.append(_p(line[4:], "Heading2"))
        elif line.startswith("- "):
            body.append(_p("• " + line[2:], "ListBullet"))
        else:
            body.append(_p(line))
    if table:
        body.append(_table(table))
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:document {_W}><w:body>'
           + "".join(body)
           + '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1080" w:right="1080" w:bottom="1080" w:left="1080" w:header="720" w:footer="720" w:gutter="0"/></w:sectPr>'
           + "</w:body></w:document>")
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>' + escape(title) + "</dc:title>"
            "<dc:creator>Demo data generator</dc:creator></cp:coreProperties>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in (("[Content_Types].xml", _CT), ("_rels/.rels", _RELS),
                           ("word/_rels/document.xml.rels", _DOC_RELS), ("word/styles.xml", _STYLES),
                           ("word/document.xml", doc), ("docProps/core.xml", core)):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))  # fixed time = identical bytes per run
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    return buf.getvalue()
