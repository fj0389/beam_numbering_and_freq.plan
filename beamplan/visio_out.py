"""Write a Layout Page as a native Visio .vsdx (no Visio installation needed)."""
from __future__ import annotations

import datetime as _dt
import os
import zipfile
from xml.sax.saxutils import escape

from .layout import Line, Page, Picture, Rect, Text

_HERE = os.path.dirname(__file__)

CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/><Default Extension="jpeg" ContentType="image/jpeg"/><Override PartName="/visio/document.xml" ContentType="application/vnd.ms-visio.drawing.main+xml"/><Override PartName="/visio/pages/pages.xml" ContentType="application/vnd.ms-visio.pages+xml"/><Override PartName="/visio/pages/page1.xml" ContentType="application/vnd.ms-visio.page+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/><Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/></Types>"""

RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/document" Target="visio/document.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/><Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/></Relationships>"""

DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/pages" Target="pages/pages.xml"/></Relationships>"""

PAGES_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/page" Target="page1.xml"/></Relationships>"""

NS = "xmlns='http://schemas.microsoft.com/office/visio/2012/main' xmlns:r='http://schemas.openxmlformats.org/officeDocument/2006/relationships' xml:space='preserve'"


def _f(v: float) -> str:
    return f"{v:.5f}".rstrip("0").rstrip(".")


def _pt(p: float) -> str:
    return _f(p / 72.0)


class _Writer:
    """Builds <Shape> elements in the order Visio requires: Cell*, Section*, Text."""

    def __init__(self):
        self.next_id = 1
        self.out: list[str] = []
        self.media: list[str] = []      # image files used on this page (rId1, rId2, ...)

    def _shape(self, x, y, w, h, cells: list[str], sections: list[str], text: str | None,
               shape_type: str = "Shape", tail: str = ""):
        sid = self.next_id
        self.next_id += 1
        w, h = max(w, 1e-4), max(h, 1e-4)
        xform = [f"<Cell N='PinX' V='{_f(x + w / 2)}'/>", f"<Cell N='PinY' V='{_f(y + h / 2)}'/>",
                 f"<Cell N='Width' V='{_f(w)}'/>", f"<Cell N='Height' V='{_f(h)}'/>",
                 f"<Cell N='LocPinX' V='{_f(w / 2)}' F='Width*0.5'/>",
                 f"<Cell N='LocPinY' V='{_f(h / 2)}' F='Height*0.5'/>", "<Cell N='Angle' V='0'/>"]
        body = "".join(xform + cells + sections) + (f"<Text>{escape(text)}</Text>" if text else "") + tail
        self.out.append(f"<Shape ID='{sid}' Type='{shape_type}' LineStyle='3' FillStyle='3' TextStyle='3'>"
                        f"{body}</Shape>")

    def picture(self, pic: Picture):
        """Embedded bitmap: a Foreign shape whose ForeignData points at a media part."""
        self.media.append(pic.path)
        rid = f"rId{len(self.media)}"
        comp = "JPEG" if pic.path.lower().endswith((".jpg", ".jpeg")) else "PNG"
        cells = ["<Cell N='ImgOffsetX' V='0' F='ImgWidth*0'/>", "<Cell N='ImgOffsetY' V='0' F='ImgHeight*0'/>",
                 f"<Cell N='ImgWidth' V='{_f(pic.w)}' F='Width*1'/>",
                 f"<Cell N='ImgHeight' V='{_f(pic.h)}' F='Height*1'/>",
                 "<Cell N='LinePattern' V='0'/>", "<Cell N='FillPattern' V='0'/>"]
        sections = [
            "<Section N='Geometry' IX='0'><Cell N='NoFill' V='0'/><Cell N='NoLine' V='1'/>"
            "<Cell N='NoShow' V='0'/><Cell N='NoSnap' V='0'/><Cell N='NoQuickDrag' V='0'/>"
            "<Row T='RelMoveTo' IX='1'><Cell N='X' V='0'/><Cell N='Y' V='0'/></Row>"
            "<Row T='RelLineTo' IX='2'><Cell N='X' V='1'/><Cell N='Y' V='0'/></Row>"
            "<Row T='RelLineTo' IX='3'><Cell N='X' V='1'/><Cell N='Y' V='1'/></Row>"
            "<Row T='RelLineTo' IX='4'><Cell N='X' V='0'/><Cell N='Y' V='1'/></Row>"
            "<Row T='RelLineTo' IX='5'><Cell N='X' V='0'/><Cell N='Y' V='0'/></Row></Section>"]
        tail = (f"<ForeignData ForeignType='Bitmap' CompressionType='{comp}'>"
                f"<Rel r:id='{rid}'/></ForeignData>")
        self._shape(pic.x, pic.y, pic.w, pic.h, cells, sections, None, "Foreign", tail)

    @staticmethod
    def _text_parts(size_pt, color, align="center", bold=False):
        halign = {"left": 0, "center": 1, "right": 2}[align]
        cells = ["<Cell N='LeftMargin' V='0.02'/>", "<Cell N='RightMargin' V='0.02'/>",
                 "<Cell N='TopMargin' V='0'/>", "<Cell N='BottomMargin' V='0'/>",
                 "<Cell N='VerticalAlign' V='1'/>"]
        sections = [f"<Section N='Character'><Row IX='0'><Cell N='Color' V='{color}'/>"
                    f"<Cell N='Size' V='{_pt(size_pt)}' U='PT'/><Cell N='Style' V='{1 if bold else 0}'/>"
                    f"</Row></Section>",
                    f"<Section N='Paragraph'><Row IX='0'><Cell N='HorzAlign' V='{halign}'/></Row></Section>"]
        return cells, sections

    def rect(self, r: Rect):
        cells = [f"<Cell N='LineWeight' V='{_pt(0.5)}' U='PT'/>",
                 f"<Cell N='LineColor' V='{r.line or '#000000'}'/>",
                 f"<Cell N='LinePattern' V='{1 if r.line else 0}'/>",
                 f"<Cell N='FillForegnd' V='{r.fill or '#FFFFFF'}'/>",
                 f"<Cell N='FillPattern' V='{1 if r.fill else 0}'/>"]
        sections = []
        if r.text:
            tc, ts = self._text_parts(r.size_pt, r.text_color)
            cells += tc
            sections += ts
        sections.append(
            "<Section N='Geometry' IX='0'><Cell N='NoFill' V='0'/><Cell N='NoLine' V='0'/>"
            "<Cell N='NoShow' V='0'/><Cell N='NoSnap' V='0'/><Cell N='NoQuickDrag' V='0'/>"
            "<Row T='RelMoveTo' IX='1'><Cell N='X' V='0'/><Cell N='Y' V='0'/></Row>"
            "<Row T='RelLineTo' IX='2'><Cell N='X' V='1'/><Cell N='Y' V='0'/></Row>"
            "<Row T='RelLineTo' IX='3'><Cell N='X' V='1'/><Cell N='Y' V='1'/></Row>"
            "<Row T='RelLineTo' IX='4'><Cell N='X' V='0'/><Cell N='Y' V='1'/></Row>"
            "<Row T='RelLineTo' IX='5'><Cell N='X' V='0'/><Cell N='Y' V='0'/></Row></Section>")
        self._shape(r.x, r.y, r.w, r.h, cells, sections, r.text or None)

    def text(self, t: Text):
        cells = ["<Cell N='LinePattern' V='0'/>", "<Cell N='FillPattern' V='0'/>"]
        tc, ts = self._text_parts(t.size_pt, t.color, t.align, t.bold)
        self._shape(t.x, t.y, t.w, t.h, cells + tc, ts, t.text)

    def line(self, ln: Line):
        xs = [p[0] for p in ln.pts]
        ys = [p[1] for p in ln.pts]
        x0, y0 = min(xs), min(ys)
        w, h = max(xs) - x0, max(ys) - y0
        filled = bool(ln.fill and ln.closed)
        cells = [f"<Cell N='LineWeight' V='{_pt(ln.weight_pt)}' U='PT'/>",
                 f"<Cell N='LineColor' V='{ln.color}'/>", "<Cell N='LinePattern' V='1'/>"]
        cells += ([f"<Cell N='FillForegnd' V='{ln.fill}'/>", "<Cell N='FillPattern' V='1'/>"] if filled
                  else ["<Cell N='FillPattern' V='0'/>"])
        pts = list(ln.pts) + ([ln.pts[0]] if ln.closed else [])
        ww, hh = max(w, 1e-4), max(h, 1e-4)
        rows = "".join(
            f"<Row T='{'MoveTo' if i == 1 else 'LineTo'}' IX='{i}'>"
            f"<Cell N='X' V='{_f(x - x0)}' F='Width*{_f((x - x0) / ww)}'/>"
            f"<Cell N='Y' V='{_f(y - y0)}' F='Height*{_f((y - y0) / hh)}'/></Row>"
            for i, (x, y) in enumerate(pts, 1))
        sections = [f"<Section N='Geometry' IX='0'><Cell N='NoFill' V='{0 if filled else 1}'/><Cell N='NoLine' V='0'/>"
                    "<Cell N='NoShow' V='0'/><Cell N='NoSnap' V='0'/><Cell N='NoQuickDrag' V='0'/>"
                    f"{rows}</Section>"]
        self._shape(x0, y0, w, h, cells, sections, None)


def check_order(page_xml: str) -> None:
    """Raise if any shape breaks Visio's Cell* -> Section* -> Text order."""
    import xml.etree.ElementTree as ET
    ns = "{http://schemas.microsoft.com/office/visio/2012/main}"
    rank = {f"{ns}Cell": 0, f"{ns}Trigger": 1, f"{ns}Section": 2, f"{ns}Text": 3,
            f"{ns}Data1": 4, f"{ns}Data2": 5, f"{ns}Data3": 6, f"{ns}ForeignData": 7, f"{ns}Shapes": 8}
    for shp in ET.fromstring(page_xml.encode()).iter(f"{ns}Shape"):
        last = -1
        for child in shp:
            r = rank.get(child.tag, 9)
            if r < last:
                raise ValueError(f"Visio shape {shp.get('ID')}: {child.tag} out of order")
            last = r


def _page_xml(page: Page) -> tuple[str, list[str]]:
    w = _Writer()
    for it in page.items:
        if isinstance(it, Picture):
            w.picture(it)
        elif isinstance(it, Rect):
            w.rect(it)
        elif isinstance(it, Text):
            w.text(it)
        elif isinstance(it, Line):
            w.line(it)
    xml = (f"<?xml version='1.0' encoding='utf-8' ?><PageContents {NS}><Shapes>"
           + "".join(w.out) + "</Shapes></PageContents>")
    check_order(xml)
    return xml, w.media


def write_vsdx(path: str, page, page_name: str = "Frequency Plan", title: str = ""):
    """page: a Page, or a list of (name, Page) for a multi-page drawing."""
    pages = page if isinstance(page, list) else [(page_name, page)]
    built = [_page_xml(pg) for _, pg in pages]
    page_xmls = [x for x, _ in built]
    entries = []
    for k, (name, pg) in enumerate(pages):
        entries.append(
            f"<Page ID='{k}' NameU='{escape(name)}' Name='{escape(name)}' ViewScale='-1' ViewCenterX='0' ViewCenterY='0'>"
            f"<PageSheet LineStyle='0' FillStyle='0' TextStyle='0'>"
            f"<Cell N='PageWidth' V='{_f(pg.width)}'/><Cell N='PageHeight' V='{_f(pg.height)}'/>"
            f"<Cell N='PageScale' V='1' U='IN_F'/><Cell N='DrawingScale' V='1' U='IN_F'/>"
            f"<Cell N='DrawingSizeType' V='3'/><Cell N='DrawingScaleType' V='0'/><Cell N='PrintPageOrientation' V='2'/>"
            f"</PageSheet><Rel r:id='rId{k + 1}'/></Page>")
    pages_xml = f"<?xml version='1.0' encoding='utf-8' ?><Pages {NS}>" + "".join(entries) + "</Pages>"
    pages_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                  '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                  + "".join(f'<Relationship Id="rId{k + 1}" Type="http://schemas.microsoft.com/visio/2010/'
                            f'relationships/page" Target="page{k + 1}.xml"/>' for k in range(len(pages)))
                  + "</Relationships>")
    ct = CT.replace('<Override PartName="/visio/pages/page1.xml" ContentType="application/vnd.ms-visio.page+xml"/>',
                    "".join(f'<Override PartName="/visio/pages/page{k + 1}.xml" '
                            f'ContentType="application/vnd.ms-visio.page+xml"/>' for k in range(len(pages))))
    with open(os.path.join(_HERE, "resources", "document_base.xml"), encoding="utf-8") as fh:
        doc = fh.read().replace("TopPage='15'", "TopPage='0'")
    now = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    core = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
            "<cp:coreProperties xmlns:cp=\"http://schemas.openxmlformats.org/package/2006/metadata/core-properties\" "
            "xmlns:dc=\"http://purl.org/dc/elements/1.1/\" xmlns:dcterms=\"http://purl.org/dc/terms/\" "
            "xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\">"
            f"<dc:title>{escape(title)}</dc:title><dc:creator>beamplan</dc:creator>"
            f"<dcterms:created xsi:type=\"dcterms:W3CDTF\">{now}</dcterms:created>"
            f"<dcterms:modified xsi:type=\"dcterms:W3CDTF\">{now}</dcterms:modified></cp:coreProperties>")
    app = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
           "<Properties xmlns=\"http://schemas.openxmlformats.org/officeDocument/2006/extended-properties\">"
           "<Application>Microsoft Visio</Application><AppVersion>16.0000</AppVersion></Properties>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", RELS)
        z.writestr("docProps/core.xml", core)
        z.writestr("docProps/app.xml", app)
        z.writestr("visio/document.xml", doc)
        z.writestr("visio/_rels/document.xml.rels", DOC_RELS)
        z.writestr("visio/pages/pages.xml", pages_xml)
        z.writestr("visio/pages/_rels/pages.xml.rels", pages_rels)
        n_media = 0
        for k, (xml, media) in enumerate(built):
            z.writestr(f"visio/pages/page{k + 1}.xml", xml)
            if not media:
                continue
            rels = []
            for j, src in enumerate(media, 1):
                n_media += 1
                ext = "jpeg" if src.lower().endswith((".jpg", ".jpeg")) else "png"
                name = f"image{n_media}.{ext}"
                with open(src, "rb") as fh:
                    z.writestr(f"visio/media/{name}", fh.read())
                rels.append(f'<Relationship Id="rId{j}" Type="http://schemas.openxmlformats.org/'
                            f'officeDocument/2006/relationships/image" Target="../media/{name}"/>')
            z.writestr(f"visio/pages/_rels/page{k + 1}.xml.rels",
                       '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                       '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       + "".join(rels) + "</Relationships>")
