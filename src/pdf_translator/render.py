"""배치 결과를 원본 PDF 위에 그린다."""
from __future__ import annotations

import re

import pymupdf

from .embed import Embedder, outline
from .extract import BIG_SYMBOL, bar_images, font_name
from .languages import Language
from .layout import PageLayout
from .model import Box, Document, Para, contains, mark


def char_strips(paras: list[Para]) -> list[Box]:
    """지울 글자들의 가운데를 지나는 좁은 띠. 옆줄 글자를 건드리지 않는다."""
    out = []
    for p in paras:
        for line in p.lines:
            strip = None
            for c in line.chars:
                if not c.c.strip():
                    continue
                x0, y0, x1, y1 = c.box
                mid, h = (y0 + y1) / 2, max(0.4, (y1 - y0) * 0.12)
                box = (x0 + (x1 - x0) * 0.2, mid - h, max(x0 + (x1 - x0) * 0.8, x0 + 0.3), mid + h)
                if strip and abs(strip[1] - box[1]) < 0.3 and abs(strip[3] - box[3]) < 0.3 and box[0] >= strip[0] and box[0] - strip[2] < 12:
                    strip = (strip[0], strip[1], max(strip[2], box[2]), strip[3])
                else:
                    if strip:
                        out.append(strip)
                    strip = box
            if strip:
                out.append(strip)
    return out


def mark_out(page: pymupdf.Page, boxes: list[Box]) -> None:
    """지울 자리를 주석 하나에 모두 담는다. 자리마다 주석을 만들면 개수의 제곱으로 느려진다."""
    if not boxes:
        return
    annot = page.add_redact_annot(pymupdf.Rect(boxes[0]), fill=False)
    m, quads = page.transformation_matrix, []
    x0, y0, x1, y1 = min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)
    for b in boxes:
        r = pymupdf.Rect(b) * m
        quads.append(f"{r.x0:.2f} {r.y1:.2f} {r.x1:.2f} {r.y1:.2f} {r.x0:.2f} {r.y0:.2f} {r.x1:.2f} {r.y0:.2f}")
    r = pymupdf.Rect(x0, y0, x1, y1) * m
    page.parent.xref_set_key(annot.xref, "Rect", f"[{r.x0:.2f} {r.y0:.2f} {r.x1:.2f} {r.y1:.2f}]")
    page.parent.xref_set_key(annot.xref, "QuadPoints", "[" + " ".join(quads) + "]")


def wipe(page: pymupdf.Page, strips: list[Box], art: list[Box]) -> None:
    if art:
        bars = [b for b in bar_images(page) if any(contains(a, b, 0.5) for a in art)]
        if bars:
            mark_out(page, bars)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                  text=pymupdf.PDF_REDACT_TEXT_NONE)
        mark_out(page, art)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)
    if strips:
        mark_out(page, strips)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)


def widen(doc: pymupdf.Document) -> pymupdf.Document:
    """폭이 0인 글자(≠의 사선, ↦의 꼬리)는 지우기에 걸리지 않으므로 눈에 띄지 않을 만큼만 폭을 준다."""
    for xref in {f[0] for n in range(len(doc)) for f in doc.get_page_fonts(n) if f[0]}:
        kind, value = doc.xref_get_key(xref, "Widths")
        owner, key = xref, "Widths"
        if kind == "xref":
            owner, key = int(value.split()[0]), ""
            value = doc.xref_object(owner, compressed=True)
        if kind not in ("array", "xref") or not re.search(r"(?<![\d.])0(\.0*)?(?![\d.])", value):
            continue
        value = re.sub(r"(?<![\d.])0(\.0*)?(?![\d.])", "4", value)
        doc.update_object(owner, value) if not key else doc.xref_set_key(owner, key, value)
    return doc


class Snippets:
    """원본에서 수식 하나만 남긴 조각. 다른 글자가 숨은 채 따라오지 않도록 나머지는 지운다."""

    def __init__(self, source: pymupdf.Document):
        self.source = source
        self.cache: dict = {}
        self.slim: dict = {}

    def copy(self, source: pymupdf.Document, index: int, keep, pictures: bool, without=frozenset()) -> pymupdf.Document:
        doc = pymupdf.open()
        doc.insert_pdf(source, from_page=index, to_page=index, links=False, annots=False)
        page, others, shield = doc[0], [], []
        for s, c in ((s, c) for b in page.get_text("rawdict", flags=0)["blocks"] for l in b["lines"] for s in l["spans"] for c in s["chars"]):
            if not c["c"].strip() and not BIG_SYMBOL.match(font_name(s["font"])):          # 빈칸을 지우다가 바로 아래의 첨자까지 지우지 않게 한다
                continue
            if isinstance(keep, tuple):          # 표와 그림은 영역으로 가른다
                inside = keep[0] - 0.5 <= (c["bbox"][0] + c["bbox"][2]) / 2 <= keep[2] + 0.5 and keep[1] - 0.5 <= (c["bbox"][1] + c["bbox"][3]) / 2 <= keep[3] + 0.5
            else:
                x, y = mark(*c["origin"])
                inside = any((x + dx, y + dy) in keep for dx in (0, 1, -1) for dy in (0, 1, -1))
            inside = inside and mark(*c["origin"]) not in without
            if inside:
                # 지우기는 글꼴 전체의 상자를 기준으로 하므로, 기호 글꼴은 실제 상자(CMSY 0.96, CMEX 2.96)까지 넉넉히 본다.
                (x0, y0, x1, y1), oy, size = c["bbox"], c["origin"][1], s["size"]
                deep = 3.0 if BIG_SYMBOL.match(font_name(s["font"])) else 1.0 if "SY" in s["font"].upper() else 0
                if deep:
                    shield.append((x0, min(y0, oy - 0.8 * size), x1, max(y1, oy + deep * size)))
                else:       # t̄의 막대처럼 겹쳐 찍은 글자를 지울 때 아래 글자가 함께 지워지지 않게 한다
                    trim = 0.3 if x1 - x0 > 1 else -0.5
                    shield.append((x0 + trim, y0, x1 - trim, y1))
            others.append(None if inside else c["bbox"])       # 남길 글자를 지나쳐 띠가 이어지지 않게 끊는다
        # 큰 괄호·루트는 글꼴 상자가 위아래 줄까지 뻗어 있어, 그 상자에 닿지 않는 곳만 골라 지운다.
        clear = [None if b is None else dodge(b, shield) for b in others] if shield else others
        mark_out(page, outside(clear))
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE if pictures else pymupdf.PDF_REDACT_IMAGE_REMOVE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE, text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        return doc

    def prepare(self, number: int, marks: set) -> None:
        """수식만 남긴 가벼운 쪽을 먼저 만들어 두고, 하나씩은 거기서 잘라 낸다."""
        if number not in self.slim and marks:
            self.slim[number] = lighten(self.copy(self.source, number - 1, marks, False))

    def get(self, number: int, box: Box, marks=None, without=frozenset()) -> pymupdf.Document:
        key = (number, box)
        if key not in self.cache:
            if marks:
                self.cache[key] = self.copy(self.slim[number], 0, marks, False)
            else:
                self.cache[key] = self.copy(self.source, number - 1, box, True, without)
        return self.cache[key]


def lighten(doc: pymupdf.Document) -> pymupdf.Document:
    """수식이 들어 있지 않은 큰 그림을 비운다. 점이 수만 개인 그래프가 수식 조각마다 따라다니면 한 쪽에 수십 초가 걸린다."""
    page = doc[0]
    letters = lambda: len(page.get_text("text", flags=0).split())
    before = letters()
    for xref, *_ in page.get_xobjects():
        data = doc.xref_stream(xref) or b""
        if len(data) > 100_000:
            doc.update_stream(xref, b" ")
            if letters() != before:
                doc.update_stream(xref, data)
    return doc


def dodge(box: Box, shield: list[Box]) -> Box | None:
    """남길 글자의 상자와 겹치지 않는 부분만 돌려준다. 그런 곳이 없으면 지우지 않는다(보이는 영역 밖이라 가려진다)."""
    x0, y0, x1, y1 = box
    near = [s for s in shield if s[0] < x1 and s[2] > x0 and s[1] < y1 and s[3] > y0]
    if not near:
        return box
    w, h = x1 - x0, y1 - y0
    for fy in (0.5, 0.2, 0.8, 0.06, 0.94):
        for fx, half in ((0.5, 0.5), (0.2, 0.2), (0.8, 0.2)):
            mx, my = x0 + w * fx, y0 + h * fy
            b = (mx - w * half, my - h * 0.04, mx + w * half, my + h * 0.04)
            if not any(s[0] < b[2] and s[2] > b[0] and s[1] < b[3] and s[3] > b[1] for s in near):
                return b
    return None


def outside(boxes: list[Box | None]) -> list[Box]:
    """이웃한 글자를 묶어 지울 띠의 수를 줄인다."""
    out: list[Box] = []
    joined = False
    for box in boxes:
        if box is None:
            joined = False
            continue
        x0, y0, x1, y1 = box
        mid, h = (y0 + y1) / 2, max(0.4, (y1 - y0) * 0.12)
        b = (x0 + (x1 - x0) * 0.2, mid - h, max(x0 + 0.3, x1 - (x1 - x0) * 0.2), mid + h)
        if joined and abs(out[-1][1] - b[1]) < 0.3 and abs(out[-1][3] - b[3]) < 0.3 and -1 < b[0] - out[-1][2] < 8:
            out[-1] = (out[-1][0], b[1], b[2], b[3])
        else:
            out.append(b)
        joined = True
    return out


def draw(doc: Document, layouts: list[PageLayout], lang: Language, out_path: str) -> None:
    source, target = widen(pymupdf.open(doc.path)), widen(pymupdf.open(doc.path))
    snippets, embedder = Snippets(source), Embedder(target)
    needed: dict[int, set[Box]] = {}
    for layout in layouts:
        for m in layout.moved:
            if m.item.marks:
                needed.setdefault(layout.page.number, set()).update(m.item.marks)
        for t in layout.texts:
            if t.piece.atom:
                needed.setdefault(t.piece.atom.page, set()).update(t.piece.atom.marks)
    for number, marks in needed.items():
        snippets.prepare(number, marks)
    templates = {p.number * 10000 + i: target.xref_object(l["xref"], compressed=True)
                 for p in doc.pages for i, l in enumerate(p.links) if l["xref"]}
    for layout in layouts:
        if not layout.replaced and not layout.moved:
            continue
        page = target[layout.page.number - 1]
        links = page.get_links()
        gone = [l.box for p in layout.replaced for l in p.lines]
        art = [m.item.box for m in layout.moved] + [(a.box[0] - 1, a.box[1] - 1.2, a.box[2] + 1, a.box[3] + 1.2) for p in layout.replaced for a in p.atoms.values()]
        art += [(r[0] - 1, r[1] - 0.8, r[2] + 1, r[3] + 0.8) for p in layout.replaced for r in p.rules]
        dropped = [l for l in links if any(contains(b, tuple(l["from"]), 1) for b in gone)]
        for m in layout.moved:
            if m.item.kind == "figure":          # 옮긴 그림의 원래 자리는 비운다
                page.add_redact_annot(pymupdf.Rect(m.item.box), fill=False)
                page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                                      text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        wipe(page, char_strips(layout.replaced), art)
        page.wrap_contents()
        translated = frozenset(c.origin for p in layout.replaced if p.kind == "cell" for l in p.lines for c in l.chars)
        for m in layout.moved:
            b = m.item.box
            w, h = (b[2] - b[0]) * m.scale, (b[3] - b[1]) * m.scale
            stamp(page, snippets.get(layout.page.number, b, m.item.marks, translated), (m.x, m.y, m.x + w, m.y + h), b)
        for t in layout.texts:
            a = t.piece.atom
            if a:
                k = t.piece.atom_scale * t.size
                x = t.x + 0.3 * k
                stamp(page, snippets.get(a.page, a.box, a.marks),
                      (x, t.y - (a.y - a.box[1]) * k, x + (a.box[2] - a.box[0]) * k, t.y + (a.box[3] - a.y) * k), a.box)
        areas = write_text(target, page, layout, lang, embedder)
        for m in layout.moved:
            if m.item.kind == "text":
                for i, l in enumerate(layout.page.links):
                    if contains(m.item.box, tuple(l["from"]), 1):
                        dx, dy = m.x - m.item.box[0], m.y - m.item.box[1]
                        x0, y0, x1, y1 = l["from"]
                        areas.setdefault(layout.page.number * 10000 + i, []).append((x0 + dx, y0 + dy, x1 + dx, y1 + dy))
        relink(target, page, layout.page.links, dropped, areas, templates)
    embedder.finish()
    target.save(out_path, garbage=4, deflate=True, use_objstms=1)


def stamp(page, snippet, rect, clip) -> None:
    if clip[2] - clip[0] < 0.01 or rect[2] - rect[0] < 0.01:       # 폭이 없는 기호는 찍을 것이 없다
        return
    pad = 1.0      # 획이 상자 밖으로 조금 나간 부분까지 담는다
    k = (rect[2] - rect[0]) / max(0.1, clip[2] - clip[0])
    r = pymupdf.Rect(rect[0] - pad * k, rect[1] - pad * k, rect[2] + pad * k, rect[3] + pad * k)
    c = pymupdf.Rect(clip[0] - pad, clip[1] - pad, clip[2] + pad, clip[3] + pad)
    page.show_pdf_page(r, snippet, 0, clip=c)


def write_text(doc, page, layout: PageLayout, lang: Language, embedder: Embedder) -> dict[int, list[Box]]:
    """글리프 번호로 직접 그려 아랍어·힌디어 같은 문자의 모양을 지킨다."""
    m, ops, shapes, areas = page.transformation_matrix, [], [], {}
    for t in layout.texts:
        p = t.piece
        if p.style.link is not None:
            spot = areas.setdefault(p.style.link, [])
            box = (t.x, t.y - t.size * 0.82, t.x + p.width / p.shrink * t.size, t.y + t.size * 0.22)
            if spot and abs(spot[-1][3] - box[3]) < 0.5 and -1 < box[0] - spot[-1][2] < t.size:
                spot[-1] = (spot[-1][0], spot[-1][1], box[2], spot[-1][3])
            else:
                spot.append(box)
        if p.atom or not p.face:
            continue
        glyphs = p.glyphs or p.face.shape(p.text, False, lang.code)[0]
        font = embedder.use(page, p.face)
        r, g, b = ((p.style.color >> s & 255) / 255 for s in (16, 8, 0))
        paint = f"{r:.3g} {g:.3g} {b:.3g} rg "
        paint += f"2 Tr {t.size * 0.028:.3f} w {r:.3g} {g:.3g} {b:.3g} RG " if p.face.fake_bold else "0 Tr "
        slant = 0.21 if p.face.fake_italic else 0
        x, moves = t.x, []
        for gid, advance, dx, dy, spelled in glyphs:
            at = pymupdf.Point(x + dx * t.size, t.y - dy * t.size) * m
            x += advance * t.size
            if spelled:
                moves.append(f"1 0 {slant} 1 {at.x:.2f} {at.y:.2f} Tm <{font.code(gid, spelled):04x}> Tj")
            else:                   # 다른 글리프에 딸린 점이나 부호는 글자로 세지 않도록 그림으로 그린다
                k = t.size / p.face.upem
                bold = f"{0.028 * p.face.upem:.0f} w B" if p.face.fake_bold else "f"
                shapes.append(f"q {paint} {k:.5f} 0 {slant * k:.5f} {k:.5f} {at.x:.2f} {at.y:.2f} cm {outline(p.face, gid)} {bold} Q")
        body = f"/{font.name} {t.size:.2f} Tf {paint}" + " ".join(moves)
        ops.append(body)
    if ops:
        xref = doc.get_new_xref()
        doc.update_object(xref, "<<>>")
        doc.update_stream(xref, ("q BT " + "\n".join(ops) + " ET " + "\n".join(shapes) + " Q").encode("ascii"))
        doc.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{c} 0 R" for c in page.get_contents() + [xref]) + "]")
    return areas


def relink(doc, page, links: list[dict], dropped: list[dict], areas: dict[int, list[Box]], templates: dict[int, str]) -> None:
    """원래 링크 객체를 그대로 복사하고 자리만 번역문 위치로 바꾼다."""
    gone = {l["xref"] for l in dropped}
    kept = [l["xref"] for l in links if l["xref"] and l["xref"] not in gone]
    fresh = []
    for index, boxes in areas.items():
        template = templates.get(index)
        if not template:
            continue
        for b in boxes:
            r = pymupdf.Rect(b) * page.transformation_matrix
            rect = f"/Rect[{r.x0:.2f} {r.y0:.2f} {r.x1:.2f} {r.y1:.2f}]"
            xref = doc.get_new_xref()
            doc.update_object(xref, re.sub(r"/Rect\s*\[[^\]]*\]", rect, template))
            fresh.append(xref)
    others = [x for x in annotation_xrefs(doc, page) if x not in {l["xref"] for l in links}]
    if links:
        doc.xref_set_key(page.xref, "Annots", "[" + " ".join(f"{x} 0 R" for x in others + kept + fresh) + "]")


def annotation_xrefs(doc, page) -> list[int]:
    kind, value = doc.xref_get_key(page.xref, "Annots")
    if kind == "xref":
        value = doc.xref_object(int(value.split()[0]), compressed=True)
    return [int(x) for x in re.findall(r"(\d+) 0 R", value or "")]
