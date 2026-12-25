"""글꼴을 PDF에 심는다.

PyMuPDF의 insert_font는 글리프 하나에 글자 하나만 적을 수 있어, 모양이 바뀌거나 합쳐지는 글자(아랍어, 힌디어, 한국어 문장부호 등)를
복사하면 엉뚱한 글자가 나온다. 여기서는 (글리프, 원래 글자)마다 번호를 따로 주어 어떤 프로그램에서든 원래 글자로 읽히게 한다.
"""
from __future__ import annotations

import re
import zlib
from pathlib import Path

import pymupdf
import uharfbuzz as hb
from fontTools.pens.basePen import BasePen

from .typeset import Face


class Embedded:
    def __init__(self, doc: pymupdf.Document, face: Face, name: str):
        self.doc, self.face, self.name = doc, face, name
        self.codes: dict[tuple[int, str], int] = {}
        self.xref = doc.get_new_xref()

    def code(self, gid: int, text: str) -> int:
        return self.codes.setdefault((gid, text), len(self.codes) + 1)

    def finish(self) -> None:
        """쓰인 글리프만 담은 글꼴을 문서에 넣는다."""
        doc, face = self.doc, self.face
        want = hb.SubsetInput()
        want.glyph_set.update({0} | {gid for gid, _ in self.codes})
        want.flags = hb.SubsetFlags.RETAIN_GIDS | hb.SubsetFlags.NO_LAYOUT_CLOSURE | hb.SubsetFlags.NOTDEF_OUTLINE
        want.drop_table_tag_set.update(int.from_bytes(t, "big") for t in (b"GSUB", b"GPOS", b"GDEF", b"name", b"kern", b"DSIG"))
        data = hb.subset(face.face, want).blob.data
        unit = 1000 / face.upem
        extents = face.font.get_font_extents("ltr")
        tag = "".join(chr(65 + (zlib.crc32(f"{face.path}{sorted(self.codes)}".encode()) // 26 ** k) % 26) for k in range(6))
        name = f"{tag}+" + re.sub(r"[^A-Za-z0-9-]", "", Path(face.path).stem)
        file = self.stream(data, f"/Length1 {len(data)}")
        table = self.stream(b"\0\0" + b"".join(gid.to_bytes(2, "big") for gid, _ in self.codes))
        letters = self.stream(self.letters())
        up, down = extents.ascender * unit, extents.descender * unit
        descriptor = self.object(f"<</Type/FontDescriptor/FontName/{name}/Flags 4/FontBBox[0 {down:.0f} 1000 {up:.0f}]/ItalicAngle 0"
                                 f"/Ascent {up:.0f}/Descent {down:.0f}/CapHeight 700/StemV 80/FontFile2 {file} 0 R>>")
        widths = " ".join(f"{face.font.get_glyph_h_advance(gid) * unit:.0f}" for gid, _ in self.codes)
        inner = self.object(f"<</Type/Font/Subtype/CIDFontType2/BaseFont/{name}/CIDSystemInfo<</Registry(Adobe)/Ordering(Identity)/Supplement 0>>"
                            f"/FontDescriptor {descriptor} 0 R/CIDToGIDMap {table} 0 R/DW 1000/W[1[{widths}]]>>")
        doc.update_object(self.xref, f"<</Type/Font/Subtype/Type0/BaseFont/{name}/Encoding/Identity-H/DescendantFonts[{inner} 0 R]/ToUnicode {letters} 0 R>>")

    def letters(self) -> bytes:
        rows = [f"<{code:04x}> <{text.encode('utf-16-be').hex()}>" for (_, text), code in self.codes.items()]
        blocks = [f"{len(part)} beginbfchar\n" + "\n".join(part) + "\nendbfchar" for part in (rows[i:i + 100] for i in range(0, len(rows), 100))]
        return ("/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
                "/CIDSystemInfo <</Registry(Adobe)/Ordering(UCS)/Supplement 0>> def\n/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
                "1 begincodespacerange\n<0000> <ffff>\nendcodespacerange\n" + "\n".join(blocks) +
                "\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend").encode("ascii")

    def object(self, source: str) -> int:
        xref = self.doc.get_new_xref()
        self.doc.update_object(xref, source)
        return xref

    def stream(self, data: bytes, extra: str = "") -> int:
        xref = self.object(f"<<{extra}>>")
        self.doc.update_stream(xref, data)
        return xref


class Embedder:
    """문서 하나에 심는 글꼴들."""

    def __init__(self, doc: pymupdf.Document):
        self.doc = doc
        self.fonts: dict[str, Embedded] = {}

    def use(self, page: pymupdf.Page, face: Face) -> Embedded:
        font = self.fonts.get(face.path)
        if not font:
            font = self.fonts[face.path] = Embedded(self.doc, face, f"PTf{len(self.fonts)}")
        self.register(page, font)
        return font

    def register(self, page: pymupdf.Page, font: Embedded) -> None:
        """쪽의 자원 목록에 글꼴 이름을 올린다. 목록이 다른 객체에 따로 있으면 그 객체를 고친다."""
        owner, path = page.xref, ""
        for key in ("Resources", "Font"):
            path = f"{path}/{key}".strip("/")
            kind, value = self.doc.xref_get_key(owner, path)
            if kind == "xref":
                owner, path = int(value.split()[0]), ""
            elif kind != "dict":
                self.doc.xref_set_key(owner, path, "<<>>")
        self.doc.xref_set_key(owner, f"{path}/{font.name}".strip("/"), f"{font.xref} 0 R")

    def finish(self) -> None:
        for font in self.fonts.values():
            font.finish()


class Outline(BasePen):
    """글리프의 윤곽을 PDF 그리기 명령으로 바꾼다."""

    def __init__(self):
        super().__init__(None)
        self.out: list[str] = []

    def _moveTo(self, p):
        self.out.append(f"{p[0]:.0f} {p[1]:.0f} m")

    def _lineTo(self, p):
        self.out.append(f"{p[0]:.0f} {p[1]:.0f} l")

    def _curveToOne(self, a, b, c):
        self.out.append(" ".join(f"{v:.0f}" for p in (a, b, c) for v in p) + " c")

    def _closePath(self):
        self.out.append("h")


def outline(face: Face, gid: int) -> str:
    pen = Outline()
    face.font.draw_glyph_with_pen(gid, pen)
    return " ".join(pen.out)
