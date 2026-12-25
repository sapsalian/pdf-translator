"""번역문을 줄로 나눈다. 글자 모양 결정(HarfBuzz), 양방향 배치, 언어별 줄바꿈을 맡는다."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from functools import lru_cache

import uharfbuzz as hb
from bidi import algorithm as bidi

from . import languages as L
from .model import Atom, Style

TAG = re.compile(r"\{\{(/?)(m?)(\d+)\}\}")
OBJ = "\ufffc"
NO_START = set("、。，．・：；？！゛゜ヽヾゝゞ々ー’”）〕］｝〉》」』】°′″℃¢％‰,.:;?!)]}»…·–％、ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶ")
NO_END = set("‘“（〔［｛〈《「『【£¥$([{«")


# ---------------------------------------------------------------- 폰트

class Face:
    def __init__(self, path: str, fake_bold: bool = False, fake_italic: bool = False):
        self.path, self.fake_bold, self.fake_italic = path, fake_bold, fake_italic
        blob = hb.Blob.from_file_path(path)
        self.face = hb.Face(blob, 0)
        self.font = hb.Font(self.face)
        self.upem = self.face.upem
        self.cache: dict = {}

    def has(self, c: str) -> bool:
        return bool(self.font.get_nominal_glyph(ord(c)))

    def shape(self, text: str, rtl: bool, lang: str):
        """(글리프, 폭, 위치, 원문)들과 전체 폭. 원문은 그 글리프가 나타내는 글자다.
        글자 하나가 여러 글리프로 나뉘면(아랍 문자의 몸통과 점) 가장 넓은 글리프에만 적고 나머지는 비워 둔다."""
        key = (text, rtl)
        if key not in self.cache:
            buf = hb.Buffer()
            buf.add_str(text)
            buf.guess_segment_properties()
            buf.direction = "rtl" if rtl else "ltr"
            buf.language = lang
            buf.cluster_level = hb.BufferClusterLevel.MONOTONE_CHARACTERS
            hb.shape(self.font, buf, {})
            infos = buf.glyph_infos
            starts = sorted({i.cluster for i in infos}) + [len(text)]
            words = {a: text[a:b] for a, b in zip(starts, starts[1:])}
            widest: dict[int, int] = {}
            for k, (i, p) in enumerate(zip(infos, buf.glyph_positions)):
                if i.cluster not in widest or p.x_advance > buf.glyph_positions[widest[i.cluster]].x_advance:
                    widest[i.cluster] = k
            glyphs = [(i.codepoint, p.x_advance / self.upem, p.x_offset / self.upem, p.y_offset / self.upem,
                       words[i.cluster] if widest[i.cluster] == k else "") for k, (i, p) in enumerate(zip(infos, buf.glyph_positions))]
            self.cache[key] = (glyphs, sum(g[1] for g in glyphs))
        return self.cache[key]


@lru_cache(None)
def face(path: str, fake_bold: bool = False, fake_italic: bool = False) -> Face:
    return Face(path, fake_bold, fake_italic)


class Fonts:
    """문자마다 그 글자를 실제로 가진 폰트를 고른다."""

    def __init__(self, lang: L.Language, serif: bool):
        self.lang, self.serif = lang, serif
        self.memo: dict = {}

    def chain(self, bold: bool, italic: bool, mono: bool):
        lang = self.lang
        latin = (L.LATIN_SERIF if self.serif else L.LATIN_SANS)
        main = L.first_font(lang.serif if self.serif else lang.sans) or L.first_font(lang.sans)
        heavy = L.first_font(lang.serif_bold if self.serif else lang.sans_bold)
        out = []
        if mono:
            out.append((L.first_font(L.MONO), bold, False, "latin"))
        exact = L.first_font(latin[(int(bold), int(italic))])
        out.append((exact or L.first_font(latin[(0, 0)]), bold and not exact, italic and not exact, "latin"))
        slant = italic and lang.italic
        if bold and heavy:
            out.append((heavy, False, slant, "any"))
        out.append((main, bold and not heavy, slant, "any"))
        spare = L.first_font(lang.sans)             # 명조에 없는 글자는 같은 언어의 고딕에서 먼저 찾는다
        if spare != main:
            out.append((spare, bold, slant, "any"))
        out += [(L.first_font([s]), bold, False, "any") for s in L.SYMBOLS]
        return [o for o in out if o[0]]

    def pick(self, c: str, style: Style) -> Face:
        key = (c, style.bold, style.italic, style.mono)
        if key not in self.memo:
            wide = unicodedata.east_asian_width(c) in "WF"
            chosen = None
            for path, fb, fi, scope in self.chain(*key[1:]):
                f = face(path, fb, fi)
                if scope == "latin" and (wide or not (ord(c) < 0x250 or 0x2010 <= ord(c) <= 0x2044 or self.lang.italic)):
                    continue
                if scope == "latin" and self.lang.breaks == "char" and c in "“”‘’…—":
                    continue
                if f.has(c):
                    chosen = f
                    break
            self.memo[key] = chosen or face(self.chain(False, False, False)[-1][0])
        return self.memo[key]

    def missing(self, text: str) -> list[str]:
        return sorted({c for c in text if c.strip() and c != OBJ and unicodedata.category(c) not in ("Cf", "Cc")
                       and not self.pick(c, Style()).has(c)})


# ---------------------------------------------------------------- 태그 해석

@dataclass
class Rich:
    text: str                      # 수식 자리는 U+FFFC
    styles: list[Style]
    atoms: dict[int, Atom]         # text 안의 위치 → 수식


def parse(markup: str, base: Style, styles: dict[int, Style], atoms: dict[int, Atom]) -> Rich:
    text, out, placed, current, pos = [], [], {}, base, 0

    def add(piece):
        text.append(piece)
        out.extend([current] * len(piece))

    for m in TAG.finditer(markup):
        add(markup[pos:m.start()])
        pos = m.end()
        closing, atom, number = m[1], m[2], int(m[3])
        if atom:
            if number in atoms:
                placed[sum(map(len, text))] = atoms[number]
                add(OBJ)
        else:
            current = base if closing else styles.get(number, base)
    add(markup[pos:])
    return Rich("".join(text), out, placed)


# ---------------------------------------------------------------- 줄바꿈 자리

@lru_cache(None)
def thai_words():
    try:
        from pythainlp.tokenize import word_tokenize
        return word_tokenize
    except ImportError:
        return None


def break_points(text: str, mode: str) -> list[int]:
    """text[i] 앞에서 줄을 바꿀 수 있는 i의 목록."""
    points = set()
    for i in range(1, len(text)):
        a, b = text[i - 1], text[i]
        if a.isspace() and not b.isspace():
            points.add(i)
        elif a in "-–—/" and i > 1 and text[i - 2].isalpha() and b.isalpha() and not (a == "/" and "://" in text[max(0, i - 40):i]):
            points.add(i)
        elif mode == "char" and a != " " and b != " ":
            wa, wb = (unicodedata.east_asian_width(c) in "WF" for c in (a, b))
            if (wa or wb) and b not in NO_START and a not in NO_END:
                points.add(i)
        elif a in "/._" and "://" in text[max(0, i - 80):i] and b.isalnum():
            points.add(i)
    if mode == "thai" and thai_words():
        for m in re.finditer(r"[\u0e00-\u0e7f]+", text):
            at = m.start()
            for w in thai_words()(m.group()):
                if at > m.start() and w not in ("ๆ", "ฯ"):
                    points.add(at)
                at += len(w)
    return sorted(points)


# ---------------------------------------------------------------- 줄

@dataclass
class Piece:
    """한 폰트·한 방향으로 그리는 글자 묶음이나 수식 하나."""
    text: str
    style: Style
    width: float                   # 크기 1일 때
    face: Face | None = None
    glyphs: list = field(default_factory=list)
    level: int = 0
    atom: Atom | None = None
    atom_scale: float = 1.0
    space: bool = False
    shrink: float = 1.0            # 첨자 크기
    rise: float = 0.0


@dataclass
class Row:
    pieces: list[Piece]            # 화면에 놓이는 차례
    width: float
    last: bool = False
    hard: bool = False


class Shaped:
    """한 문단을 낱말 단위로 재어 둔 것. 너비가 달라져도 다시 재지 않는다."""

    def __init__(self, rich: Rich, fonts: Fonts, source_size: float):
        self.rich, self.fonts = rich, fonts
        self.lang = fonts.lang
        text = rich.text
        self.levels = levels(text, self.lang.rtl)
        cuts = [0] + break_points(text, self.lang.breaks) + [len(text)]
        self.units: list[list[Piece]] = []
        for a, b in zip(cuts, cuts[1:]):
            if b > a:
                self.units.append(self.measure(a, b, source_size))

    def measure(self, a: int, b: int, source_size: float) -> list[Piece]:
        text, out, i = self.rich.text, [], a
        while i < b:
            style, level = self.rich.styles[i], self.levels[i]
            if i in self.rich.atoms:
                atom = self.rich.atoms[i]
                out.append(Piece("", style, (atom.box[2] - atom.box[0] + 0.6) / source_size, level=level, atom=atom, atom_scale=1 / source_size))
                i += 1
                continue
            if text[i].isspace():
                f = self.fonts.pick(" ", replace(style, mono=False))
                out.append(Piece(" ", style, f.shape(" ", False, self.lang.code)[1], f, level=level, space=True))
                i += 1
                continue
            f, j = self.fonts.pick(text[i], style), i + 1
            while j < b and j not in self.rich.atoms and not text[j].isspace() and self.rich.styles[j] == style and self.levels[j] == level:
                g = self.fonts.pick(text[j], style)
                if g is not f and not unicodedata.combining(text[j]) and unicodedata.category(text[j]) != "Cf":
                    break
                j += 1
            glyphs, width = f.shape(text[i:j], bool(level % 2), self.lang.code)
            shrink = 0.68 if style.script else 1.0
            rise = 0.36 if style.script > 0 else (-0.14 if style.script < 0 else 0.0)
            out.append(Piece(text[i:j], style, width * shrink, f, glyphs, level, shrink=shrink, rise=rise))
            i = j
        return out

    def rows(self, widths, size: float, indent: float = 0.0) -> list[Row]:
        """widths(i)는 i번째 줄의 너비(pt)."""
        rows: list[Row] = []
        line: list[Piece] = []
        used = 0.0

        def limit():
            return (widths(len(rows)) - (indent if not rows else 0)) / size

        def flush(last=False):
            nonlocal line, used
            while line and line[-1].space:
                line.pop()
            while line and line[0].space:
                line.pop(0)
            rows.append(Row(reorder(line), sum(p.width for p in line), last))
            line, used = [], 0.0

        for unit in self.units:
            solid = sum(p.width for p in unit)
            if unit and unit[-1].space:
                solid -= unit[-1].width
            if line and used + solid > limit() + 0.01:
                cut = hyphenate(unit, limit() - used, self.lang.code) if self.lang.italic else None
                if cut:
                    line += cut[0]
                    used += sum(p.width for p in cut[0])
                    unit = cut[1]
                    solid = sum(p.width for p in unit if not p.space)
                flush()
            if solid > limit() and len(unit) >= 1:
                for piece in split_long(unit, limit(), self):      # 줄보다 긴 주소 따위
                    w = sum(p.width for p in piece)
                    if line and used + w > limit() + 0.01:
                        flush()
                    line += piece
                    used += w
                continue
            line += unit
            used += sum(p.width for p in unit)
        flush(last=True)
        return rows


@lru_cache(None)
def hyphenator(code: str):
    try:
        import pyphen
        return pyphen.Pyphen(lang=pyphen.language_fallback(code)) if pyphen.language_fallback(code) else None
    except ImportError:
        return None


def hyphenate(unit: list[Piece], room: float, code: str) -> tuple[list[Piece], list[Piece]] | None:
    """낱말을 사전에 따라 나눠 앞부분을 남은 자리에 넣는다. 고유명사와 약어는 나누지 않는다."""
    words = [k for k, p in enumerate(unit) if p.text and not p.space]
    if len(words) != 1 or not hyphenator(code):
        return None
    k = words[0]
    p = unit[k]
    m = re.fullmatch(r"(\W*)([^\W\d_]{6,})(\W*)", p.text)
    if not m or p.level % 2 or p.style.link is not None or any(c.isupper() for c in m[2][1:]) or (m[2][0].isupper() and code != "de"):
        return None
    for at in reversed(hyphenator(code).positions(m[2])):
        if at < 3 or len(m[2]) - at < 3:
            continue
        head, tail = m[1] + m[2][:at] + "-", m[2][at:] + m[3]
        g, w = p.face.shape(head, False, code)
        if w * p.shrink <= room:
            g2, w2 = p.face.shape(tail, False, code)
            return unit[:k] + [replace(p, text=head, glyphs=g, width=w * p.shrink)], \
                [replace(p, text=tail, glyphs=g2, width=w2 * p.shrink)] + unit[k + 1:]
    return None


def split_long(unit: list[Piece], limit: float, shaped: Shaped) -> list[list[Piece]]:
    out = []
    for p in unit:
        if p.atom or p.space or p.width <= limit or len(p.text) < 2:
            out.append([p])
            continue
        n = max(1, int(len(p.text) * limit / p.width * 0.95))
        for k in range(0, len(p.text), n):
            t = p.text[k:k + n]
            g, w = p.face.shape(t, bool(p.level % 2), shaped.lang.code)
            out.append([replace(p, text=t, glyphs=g, width=w * p.shrink)])
    return out


def pair_brackets(chars: list[dict], base: int) -> None:
    """괄호 짝의 방향을 맞춘다(유니코드 양방향 알고리즘 N0). python-bidi에는 이 단계가 없어 vLLM [17]의 괄호가 갈라진다."""
    side = {"L": "L", "R": "R", "AL": "R", "EN": "R", "AN": "R"}
    along, stack, pairs = "R" if base else "L", [], []
    for i, c in enumerate(chars):
        if c["type"] != "ON":
            continue
        if c["ch"] in "([{":
            stack.append(i)
        elif c["ch"] in ")]}":
            opener = "([{"[")]}".index(c["ch"])]
            at = next((k for k in reversed(range(len(stack))) if chars[stack[k]]["ch"] == opener), None)
            if at is not None:
                pairs.append((stack[at], i))
                del stack[at:]
    for a, b in sorted(pairs):
        inside = {side.get(c["type"]) for c in chars[a + 1:b]} - {None}
        if not inside:
            continue
        before = next((side[c["type"]] for c in reversed(chars[:a]) if c["type"] in side), along)
        chars[a]["type"] = chars[b]["type"] = along if along in inside else before


def levels(text: str, rtl: bool) -> list[int]:
    """유니코드 양방향 알고리즘으로 구한 글자별 깊이. 홀수면 오른쪽에서 왼쪽으로 쓴다."""
    base = int(rtl)
    if not rtl and not any(unicodedata.bidirectional(c) in ("R", "AL") for c in text):
        return [0] * len(text)
    storage = bidi.get_empty_storage()
    storage["base_level"], storage["base_dir"] = base, "R" if rtl else "L"
    sample = text.replace(OBJ, "x")
    bidi.get_embedding_levels(sample, storage)
    bidi.explicit_embed_and_overrides(storage)
    bidi.resolve_weak_types(storage)
    pair_brackets(storage["chars"], base)
    bidi.resolve_neutral_types(storage, False)
    bidi.resolve_implicit_levels(storage, False)
    found = [c["level"] for c in storage["chars"]]
    if len(found) != len(text):       # 방향 제어 문자가 빠진 경우
        it = iter(found)
        found = [base if unicodedata.bidirectional(c) in ("RLE", "LRE", "RLO", "LRO", "PDF", "BN") else next(it, base) for c in text]
    return found


def reorder(line: list[Piece]) -> list[Piece]:
    if not line:
        return line
    out = list(line)
    high = max(p.level for p in out)
    low = min((p.level for p in out if p.level % 2), default=high + 1)
    for level in range(high, low - 1, -1):
        i = 0
        while i < len(out):
            if out[i].level >= level:
                j = i
                while j < len(out) and out[j].level >= level:
                    j += 1
                out[i:j] = reversed(out[i:j])
                i = j
            i += 1
    return out
