"""PDF에서 읽는 순서대로 문단을 복원한다. 레이아웃 모델 없이 좌표와 글꼴 정보만 쓴다."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from statistics import median

import pymupdf

from .model import (Atom, Box, Char, Document, Fixed, Line, Page, Para, Style,
                    contains, mark, overlap, union)

MATH_FONT = re.compile(
    r"^(CM(MI|SY|EX|BSY|MIB)|MSAM|MSBM|EUFM|EUSM|RSFS|LASY|TX(SY|MI|EX)|NEWTXMI|NTX(MI|SY)|PX(SY|MI|EX)|"
    r"ZPLMMI|RTXMI|TXMIA|TXSY[AB]|TXSYS|TXEXS|LIBERTINEMATH|BBM|DSROM|LMMATH|STIX\w*MATH|\w*MATH)", re.I)
BIG_SYMBOL = re.compile(r"^(CMEX|TXEX|LMMATHEXT|PXEX|NTXEXX)", re.I)
ROMAN_CM = re.compile(r"^(CMR|CMBX|LMROMAN|SFRM)\d*", re.I)
MONO_FONT = re.compile(r"(MONO|TT\d|CMTT|SFTT|LMMONO|COURIER|INCONSOLATA|CONSOL|NIMBUSMON)", re.I)
CAPTION = re.compile(r"^(Table|Figure|Fig\.|Algorithm|Listing)\s*[A-Z]?\.?\d+[a-z]?\s*[:.|]\s*\S.{8}", re.I)
BULLET = re.compile(r"^([•◦▪●○■–∙·*]|\(?[0-9ivx]{1,3}[.)]|\([a-z]\))\s")
HEADING_NO = re.compile(r"^(\d+(\.\d+)*\.?|[A-Z](\.\d+)*\.?)\s+[A-Z]")
SENTENCE_END = re.compile(r"[.!?:;][\"”’)\]]*$")
ACCENTS = {"´": "\u0301", "`": "\u0300", "¨": "\u0308", "˜": "\u0303", "ˆ": "\u0302"}
LIGATURES = str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"})


def font_name(raw: str) -> str:
    return raw.split("+")[-1]


# ---------------------------------------------------------------- 글자와 줄

def read_chars(page: pymupdf.Page, links: list[dict], text_is_cm: bool):
    """가로로 쓴 글자 조각들과, 돌려 쓴 글자의 영역을 돌려준다."""
    flags = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    runs, rotated = [], []
    inks = {(round(o[0], 1), round(o[1], 1), c["c"]): tuple(c["bbox"])
            for b in page.get_text("rawdict", flags=flags | pymupdf.TEXT_ACCURATE_BBOXES)["blocks"] for l in b.get("lines", [])
            for s in l["spans"] for c in s["chars"] for o in [c["origin"]]}
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in block.get("lines", []):
            if abs(line["dir"][0] - 1) > 0.01:
                rotated.append(tuple(line["bbox"]))
                continue
            run: list[Char] = []
            for span in line["spans"]:
                name = font_name(span["font"])
                math = bool(MATH_FONT.match(name)) or (not text_is_cm and bool(ROMAN_CM.match(name)))
                style = Style(
                    bold=bool(span["flags"] & 16) or bool(re.search(r"bold|medi(?!um)|-bx", name, re.I)),
                    italic=bool(span["flags"] & 2) or bool(re.search(r"ital|obli", name, re.I)),
                    mono=bool(MONO_FONT.search(name)), color=span["color"])
                for ch in span["chars"]:
                    c = ch["c"].translate(LIGATURES)
                    if math and c == " ":
                        continue
                    if len(c) == 1 and ord(c) < 32:      # 큰 괄호 조각은 줄바꿈 같은 제어 문자 번호로 들어 있기도 하다
                        c = "\ufffd"
                    x, y = ch["origin"]
                    box, ink = tuple(ch["bbox"]), None
                    if math:
                        ink = inks.get((round(x, 1), round(y, 1), ch["c"]))
                    if BIG_SYMBOL.match(name) or (math and c == "√"):      # 큰 괄호·합 기호는 기준점이 글자 위쪽에 있고 글꼴 상자가 지나치게 높다
                        if name.upper().startswith("CMEX") and (not ink or abs(ink[3] - ink[1] - span["size"]) < 0.1):
                            ink = (box[0], y, box[2], y + cmex_depth(ord(ch["c"])) * span["size"])
                        if ink:
                            box = (box[0], ink[1], box[2], ink[3])
                        y = (box[1] + box[3]) / 2 + span["size"] * 0.25
                    run.append(Char(c, box, x, y, span["size"], name, style, math, ink, mark(*ch["origin"])))
            if any(ch.c.strip() for ch in run):
                runs.append(run)
    targets: dict[str, int] = {}
    spans = [(run, run_box(run)) for run in runs] if links else []
    for i, link in enumerate(links):
        r = tuple(link["from"])
        target = str((link["kind"], link.get("uri"), link.get("page"), link.get("nameddest"), link.get("to")))
        i = targets.setdefault(target, i)      # 같은 곳을 가리키는 링크는 하나로 다룬다
        for run, b in spans:
            if b[0] >= r[2] + 1 or b[2] <= r[0] - 1 or b[1] >= r[3] + 1 or b[3] <= r[1] - 1:
                continue
            for ch in run:
                if contains(r, ch.box, 0):
                    ch.style = Style(**{**ch.style.__dict__, "link": (page.number + 1) * 10000 + i})      # 쪽을 넘는 문단에서도 겹치지 않는 번호
    return runs, rotated


def cmex_depth(code: int) -> float:
    """TeX 큰 기호 글꼴(CMEX10)의 글자 높이(em). PDF에서 윤곽을 읽지 못할 때 쓴다."""
    for limit, depth in ((0x0C, 1.2), (0x10, 0.6), (0x12, 1.8), (0x20, 2.4), (0x30, 3.0), (0x44, 0.9), (0x50, 1.4),
                         (0x58, 1.0), (0x5A, 1.4), (0x5B, 2.2), (0x60, 1.4), (0x68, 0.9), (0x70, 1.8), (0x71, 1.2),
                         (0x72, 1.8), (0x73, 2.4), (0x74, 3.0)):
        if code < limit:
            return depth
    return 0.6


def run_box(run: list[Char]) -> Box:
    solid = [c.box for c in run if c.c.strip()] or [c.box for c in run]
    return union(solid)


def make_line(runs: list[list[Char]]) -> Line:
    # 합자는 여러 글자가 같은 자리에 겹쳐 있으므로 글자가 아니라 조각 단위로 정렬한다.
    chars = [c for r in sorted(runs, key=lambda r: run_box(r)[0]) for c in r]
    sizes = Counter()
    # 문장 속 코드는 본문보다 조금 작게 쓰므로, 본문 글자가 섞여 있으면 줄의 크기를 정할 때 뺀다.
    plain = [c for c in chars if c.c.isalpha() and not c.style.mono and not c.math]
    for c in plain if len(plain) >= 4 else chars:
        if c.c.strip():
            sizes[round(c.size, 1)] += 1
    size = sizes.most_common(1)[0][0] if sizes else chars[0].size
    base = [c.y for c in chars if abs(c.size - size) < 0.6 and not c.math] or \
           [c.y for c in chars if abs(c.size - size) < 0.6] or [c.y for c in chars]
    # 낱말 사이가 공백 글자 없이 벌어져 있으면 공백을 넣고, 겹친 공백은 하나로 줄인다.
    out: list[Char] = []
    for c in chars:
        if out:
            gap = c.box[0] - out[-1].box[2]
            blank = out[-1].c.isspace()
            if c.c.isspace() and blank:
                continue
            if gap > size * 0.17 and not blank and not c.c.isspace() and not (c.math and out[-1].math and gap < size * 0.6):
                p = out[-1]
                out.append(Char(" ", (p.box[2], p.box[1], c.box[0], p.box[3]), p.box[2], p.y, p.size, p.font, p.style))
        elif c.c.isspace():
            continue
        out.append(c)
    while out and out[-1].c.isspace():
        out.pop()
    return Line(out, run_box(out), median(base), size)


def beside_another_column(boxes, base, left: int, right: int, size: float) -> bool:
    """오른쪽 조각의 시작 위치가 위아래 줄에서도 되풀이되면 낱말 간격이 아니라 다른 단이다."""
    x, edge = boxes[right][0], boxes[left][2]
    rows = {round(base[k]) for k, b in enumerate(boxes)
            if k != right and abs(b[0] - x) < 1.2 and 1 < abs(base[k] - base[right]) < size * 5}
    crossing = [k for k, b in enumerate(boxes) if b[0] < edge - 1 and b[2] > x + 1 and abs(base[k] - base[right]) < size * 2.5]
    return len(rows) >= 2 and len(crossing) < 2


def merge_runs(runs: list[list[Char]]) -> list[Line]:
    """같은 기준선에 나란히 놓인 조각과 위·아래첨자, 분수 조각을 한 줄로 합친다."""
    boxes = [run_box(r) for r in runs]
    parent = list(range(len(runs)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    main = [max(c.size for c in r) for r in runs]
    base = [median([c.y for c in r if c.size > main[i] - 0.6]) for i, r in enumerate(runs)]
    mathy = [sum(c.math for c in r) >= 0.5 * max(1, sum(bool(c.c.strip()) for c in r)) for r in runs]
    # 가까운 조각부터 합치되, 서로 다른 두 글줄이 큰 기호를 사이에 두고 하나로 엉키지 않게 막는다.
    prose = [[base[i]] if re.search(r"[^\W\d_]{3}", "".join(" " if c.math else c.c for c in r)) else [] for i, r in enumerate(runs)]
    links: list[tuple[float, int, int, float]] = []
    for i in range(len(runs)):
        for j in range(i + 1, len(runs)):
            a, b = boxes[i], boxes[j]
            if a[1] > b[3] + 12 or b[1] > a[3] + 12 or a[0] > b[2] + 40 or b[0] > a[2] + 40:
                continue
            size = max(main[i], main[j])
            gap = max(a[0], b[0]) - min(a[2], b[2])
            if gap > size * (2.2 if mathy[i] or mathy[j] else 1.6):
                continue
            tall = overlap(a[1], a[3], b[1], b[3]) / max(0.1, min(a[3] - a[1], b[3] - b[1]))
            same = abs(base[i] - base[j]) < size * 0.18 and gap > -size * 0.5
            attached = tall > 0.45 and (mathy[i] or mathy[j] or min(main[i], main[j]) < size * 0.85) \
                and abs(base[i] - base[j]) < size * 0.95
            code = runs[i][0].style.mono != runs[j][0].style.mono and gap < size and abs(base[i] - base[j]) < size * 0.05
            if gap > size * 0.6 and prose[i] and prose[j] and abs(main[i] - main[j]) > 0.8 and not code:
                continue                    # 본문 옆 단에 놓인 각주
            if (same or attached) and gap > size * 0.6:
                r, l = (i, j) if a[0] > b[0] else (j, i)
                if beside_another_column(boxes, base, l, r, size):
                    continue
            if same or attached:
                links.append(((0 if same else 1 + abs(base[i] - base[j]) / size) + max(0.0, gap) / size * 0.3, i, j, size))
    for _, i, j, size in sorted(links):
        a, b = find(i), find(j)
        if a == b or any(abs(x - y) > size * 0.5 for x in prose[a] for y in prose[b]):
            continue
        parent[a] = b
        prose[b] = prose[b] + prose[a]
    groups: dict[int, list[list[Char]]] = {}
    for i, r in enumerate(runs):
        groups.setdefault(find(i), []).append(r)
    # 분수의 분자는 왼쪽, 분모는 오른쪽 조각에 붙어 한 줄이 둘로 갈라졌으면 다시 잇는다.
    parts = sorted(((make_line(g), g) for g in groups.values()), key=lambda p: p[0].box[0])
    out: list[tuple[Line, list]] = []
    for line, g in parts:
        k = next((k for k, (o, _) in enumerate(out) if abs(o.y - line.y) < line.size * 0.18 and abs(o.size - line.size) < 0.6
                  and o.box[2] > line.box[0] + 1), None)
        if k is None:
            out.append((line, g))
        else:
            out[k] = (make_line(out[k][1] + g), out[k][1] + g)
    lines = [line for line, _ in out]
    # 문장 속 코드가 다음 줄로 넘어가 한 줄을 다 차지하면 그 줄도 본문 크기로 본다.
    for line in sorted(lines, key=lambda l: l.y):
        if all(c.style.mono or c.math or not c.c.strip() for c in line.chars):
            above = next((l for l in lines if 0 < line.y - l.y < l.size * 1.6 and overlap(l.box[0], l.box[2], line.box[0], line.box[2]) > 5
                          and 0.75 < line.size / l.size < 0.97 and abs(l.chars[-1].size - line.size) < 0.3), None)
            if above and (above.chars[-1].style.mono or above.chars[-1].math):
                line.size = above.size
    return lines


# ---------------------------------------------------------------- 고정 영역

def horizontal_rules(page: pymupdf.Page) -> list[Box]:
    rules = []
    for d in page.get_drawings():
        for item in d["items"]:
            if item[0] == "l":
                p, q = item[1], item[2]
                r = (min(p.x, q.x), min(p.y, q.y), max(p.x, q.x), max(p.y, q.y))
            elif item[0] == "re":
                r = tuple(item[1])
            else:
                continue
            if r[3] - r[1] < 1.6 and r[2] - r[0] > 40:
                rules.append(r)
    return sorted(rules, key=lambda r: r[1])


def find_tables(rules: list[Box], lines: list[Line], body: float) -> list[Box]:
    """너비가 같은 가로선이 쌓인 곳을 표로 본다(논문 표는 세로선이 없는 경우가 많다)."""
    tables, used = [], set()
    for i, top in enumerate(rules):
        if i in used:
            continue
        group = [i]
        for j in range(i + 1, len(rules)):
            r, last = rules[j], rules[group[-1]]
            if abs(r[0] - top[0]) > 4 or abs(r[2] - top[2]) > 4:
                continue
            between = [l for l in lines if last[1] < l.y < r[3] and overlap(l.box[0], l.box[2], top[0], top[2]) > 0]
            wide = [l for l in between if l.box[2] - l.box[0] > 0.93 * (top[2] - top[0]) and len(l.text) > 60
                    and max_gap(l) < body * 1.2]
            if len(wide) >= 3 or CAPTION.match(next((l.text for l in between), "")):
                break
            group.append(j)
        if len(group) >= 2:
            box = union(rules[k] for k in group)
            inside = [l for l in lines if contains(box, l.box, 2)]
            if len(inside) >= 2 and box[3] - box[1] > body * 1.5 and not stacked_fractions(inside):
                used.update(group)
                tables.append(union([box] + [l.box for l in inside]))
    return merge_boxes(tables)


def stacked_fractions(lines: list[Line]) -> bool:
    """여러 줄 수식의 긴 분수 막대도 너비가 같은 가로선이 쌓인 모양이다. 숫자가 아니라 기호로 차 있으면 수식이다."""
    solid = [c for l in lines for c in l.chars if c.c.strip() and not c.c.isdigit() and c.c not in ".,%+-±"]
    return len(solid) > 10 and sum(c.math for c in solid) > 0.6 * len(solid) and any(BIG_SYMBOL.match(c.font) for c in solid)


def max_gap(line: Line) -> float:
    solid = [c for c in line.chars if c.c.strip()]
    return max((b.box[0] - a.box[2] for a, b in zip(solid, solid[1:])), default=0)


def caption_lines(lines: list[Line], body: float) -> list[list[Line]]:
    """'Table 3:'으로 시작하는 줄과 그 아래로 같은 폭에 이어지는 줄들."""
    out = []
    for first in lines:
        if not CAPTION.match(first.text):
            continue
        group = [first]
        for l in sorted((l for l in lines if l.y > first.y), key=lambda l: l.y):
            last = group[-1]
            if l.y - last.y > first.size * 1.6:
                break
            inside = l.box[0] > first.box[0] - 2 and l.box[2] < max(g.box[2] for g in group) + 4
            if inside and abs(l.size - first.size) < 0.6 and l.y - last.y > first.size * 0.7:
                group.append(l)
        out.append(group)
    return out


def merge_boxes(boxes: list[Box], pad: float = 2) -> list[Box]:
    boxes = list(boxes)
    changed = True
    while changed:
        changed = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                if overlap(a[0] - pad, a[2] + pad, b[0], b[2]) > 0 and overlap(a[1] - pad, a[3] + pad, b[1], b[3]) > 0:
                    boxes[i] = union([a, b])
                    del boxes[j]
                    changed = True
                    break
            if changed:
                break
    return boxes


def find_figures(page: pymupdf.Page, lines: list[Line], tables: list[Box], body: float, runs: list) -> list[Box]:
    # 그림 옆에 본문이 나란히 있으면 줄로 합치는 과정에서 섞이므로, 짧은 글자는 합치기 전 조각으로 본다.
    bits = [(run_box(r), "".join(c.c for c in r).strip()) for r in runs]
    area = page.rect.width * page.rect.height
    found = []
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & page.rect
        if r.width > 25 and r.height > 25:
            found.append(tuple(r))
    for r in page.cluster_drawings(x_tolerance=8, y_tolerance=8):
        r = r & page.rect
        if r.width < 40 or r.height < 25 or r.width * r.height < area * 0.004:
            continue
        if any(contains(t, tuple(r), 4) for t in tables):
            continue
        prose = [l for l in lines if contains(tuple(r), l.box, 0) and abs(l.size - body) < 0.7
                 and len(l.text) > 45 and l.box[2] - l.box[0] > 0.75 * r.width]
        if len(prose) >= 3:      # 배경색만 깔린 글상자는 그림이 아니다
            continue
        found.append(tuple(r))
    found = [piece for f in found for piece in above_captions(f, lines)]
    found = merge_boxes(found + sparse_figures(page, lines, found + tables, bits), 6)
    edge = min((l.box[0] for l in lines), default=0)
    # 축 이름처럼 그림에 바짝 붙은 짧은 글자까지 그림으로 본다.
    for _ in range(3):
        for i, f in enumerate(found):
            near = [l.box for l in lines if len(l.text) < 45 and not CAPTION.match(l.text)
                    and not contains(f, l.box, 0) and (l.size < body * 0.98 or l.box[0] > edge + body * 3)
                    and overlap(f[0] - 14, f[2] + 14, l.box[0], l.box[2]) > 0.6 * (l.box[2] - l.box[0])
                    and overlap(f[1] - 12, f[3] + 9, l.box[1], l.box[3]) > 0.5 * (l.box[3] - l.box[1])]
            if near:
                found[i] = union([f] + near)
    return merge_boxes(found, 1)


def above_captions(figure: Box, lines: list[Line]) -> list[Box]:
    """그림의 상자는 잘려서 안 보이는 부분까지 포함해 캡션과 본문을 덮기도 한다. 캡션을 경계로 위쪽만 남긴다."""
    inside = sorted((l for l in lines if contains(figure, l.box, 2)), key=lambda l: l.box[1])
    starts = [i for i, l in enumerate(inside) if CAPTION.match(l.text) and l.text[:3].lower() == "fig"
              and l.box[1] - figure[1] > 25]
    if not starts:
        return [figure]
    out, top = [], figure[1]
    for i in starts:
        if inside[i].box[1] - top > 25:
            out.append((figure[0], top, figure[2], inside[i].box[1] - 2))
        top = inside[i].box[3]
        for l in inside[i + 1:]:            # 캡션이 이어지는 줄은 건너뛴다
            if abs(l.size - inside[i].size) < 0.5 and -1 < l.box[1] - top < l.size and l.box[0] < figure[2]:
                top = l.box[3]
    return out


def sparse_figures(page: pymupdf.Page, lines: list[Line], known: list[Box], bits: list) -> list[Box]:
    """화살표 몇 개로 이루어진 그림은 선만 봐서는 알 수 없다. '그림 N' 캡션 바로 위에 선이 흩어져 있으면 그림으로 본다."""
    captions = [l for l in lines if re.match(r"^(Figure|Fig\.)\s*\d+", l.text)]
    if not captions:
        return []
    marks = [tuple(d["rect"]) for d in page.get_drawings() if d["rect"].height > 4 or d["rect"].width < page.rect.width * 0.3]
    marks = [m for m in marks if m[3] - m[1] < page.rect.height * 0.7 and not any(contains(k, m, 4) for k in known)]
    out = []
    for c in captions:
        area = None
        top = c.box[1]
        while True:
            more = [m for m in marks if top - 45 < m[3] <= c.box[1] + 2 and m[1] < top and c.box[0] - 30 < (m[0] + m[2]) / 2 < c.box[2] + 30]
            if not more:
                break
            area = union(more + ([area] if area else []))
            top = area[1]
        if area and area[3] - area[1] > 25 and area[2] - area[0] > 40:
            for _ in range(2):
                area = union([area] + [b for b, t in bits if len(t) < 40 and b[3] <= c.box[1] + 2
                                       and overlap(area[0] - 6, area[2] + 6, b[0], b[2]) > 0.3 * (b[2] - b[0])
                                       and overlap(area[1] - 14, area[3] + 14, b[1], b[3]) > 0])
            out.append(area)
    return out


# ---------------------------------------------------------------- 읽는 순서

def find_gutter(items: list[Box], width: float) -> float | None:
    """두 단 사이의 빈 세로 띠. 양쪽에 충분히 긴 줄이 나란히 있어야 한다."""
    best, best_score = None, 0
    for step in range(30, 71):
        x = width * step / 100
        left = [b for b in items if b[2] <= x and b[2] - b[0] > width * 0.18]
        right = [b for b in items if b[0] >= x and b[2] - b[0] > width * 0.18]
        cross = sum(1 for b in items if b[0] < x - 1 and b[2] > x + 1)
        pairs = min(len(left), len(right))
        score = pairs - cross * 0.5 - abs(x - width / 2) / width
        if pairs >= 4 and score > best_score:
            best, best_score = x, score
    return best


def reading_order(items: list, width: float) -> list[tuple[int, object]]:
    """(단 번호, 요소) 목록. 전체 폭 요소는 위아래를 가르는 경계가 된다.

    쪽을 가로지르는 요소로 위아래 띠를 나누고, 띠 안에서는 왼쪽 단을 끝까지 읽은 뒤 오른쪽으로 간다.
    """
    gutter = find_gutter([i.box for i in items if isinstance(i, Line)], width)
    if gutter is None:
        return [(0, i) for i in sorted(items, key=lambda i: (i.box[1] + i.box[3]) / 2)]
    crossing = sorted((i for i in items if i.box[0] < gutter - 6 and i.box[2] > gutter + 6), key=lambda i: i.box[1])
    rest = [i for i in items if i not in crossing]
    out, top = [], -1.0
    for wall in crossing + [None]:
        limit = wall.box[1] if wall else float("inf")
        band = [i for i in rest if top <= (i.box[1] + i.box[3]) / 2 < limit]
        for col, side in ((1, lambda b: b[2] <= gutter + 6), (2, lambda b: b[2] > gutter + 6)):
            out += [(col, i) for i in sorted((i for i in band if side(i.box)), key=lambda i: (i.box[1] + i.box[3]) / 2)]
        if wall:
            out.append((0, wall))
            top = (wall.box[1] + wall.box[3]) / 2
    return out


# ---------------------------------------------------------------- 문단

FUNCTIONS = {"exp", "log", "max", "min", "arg", "argmax", "argmin", "softmax", "sin", "cos", "tanh", "det", "var", "ref", "SFT", "DPO"}


def is_equation(line: Line, col: Box, body: float, numbered: bool = False) -> bool:
    solid = [c for c in line.chars if c.c.strip()]
    if not solid:
        return False
    math = sum(c.math for c in solid) / len(solid)
    if re.fullmatch(r"\(\d+(\.\d+)?[a-z]?\)", line.text.strip()) and line.box[0] > (col[0] + col[2]) / 2:
        return True
    words = [w for w in re.findall(r"[A-Za-z]{3,}", "".join(c.c if not c.math else " " for c in line.chars))
             if w not in FUNCTIONS and w not in ("where", "and", "for")]
    numbered = numbered or bool(re.search(r"\(\d+(\.\d+)?[a-z]?\)$", line.text.strip()))
    offset = line.box[0] - col[0] > body * 1.5
    return (math > 0.45 and len(words) <= 2 and (offset or numbered)) or \
           (numbered and offset and (math > 0.2 or "=" in line.text) and len(words) <= 5)


def column_box(lines: list[Line]) -> Box:
    """단의 좌우 끝. 드물게 튀어나온 줄에 끌려가지 않도록 자주 나오는 끝을 쓴다."""
    x0 = Counter(round(l.box[0]) for l in lines).most_common()
    x1 = Counter(round(l.box[2]) for l in lines).most_common()
    top0 = [x for x, n in x0 if n >= max(1, x0[0][1] * 0.35)]
    top1 = [x for x, n in x1 if n >= max(1, x1[0][1] * 0.35)]
    return (min(top0), min(l.box[1] for l in lines), max(top1), max(l.box[3] for l in lines))


def base_style(lines: list[Line]) -> Style:
    count: Counter = Counter()
    for l in lines:
        for c in l.chars:
            if c.c.strip() and not c.math and c.size > l.size - 0.8:
                count[(c.style.bold, c.style.italic, c.style.mono, c.style.color if c.style.link is None else 0)] += 1
    if not count:
        return Style()
    b, i, m, color = count.most_common(1)[0][0]
    return Style(bold=b, italic=i, mono=m, color=color)


def splits(prev: Line, line: Line, col: Box, leading: float, size0: float) -> bool:
    """line에서 새 문단이 시작되는가."""
    if line.y - prev.y < line.size * 0.4 and line.box[0] > prev.box[2] + line.size * 3:      # 나란히 놓인 두 글
        return True
    if abs(prev.size - line.size) > 0.8:
        return True
    if line.y - prev.y > leading * 1.35 * max(1.0, line.size / size0):
        return True
    if BULLET.match(line.text):
        return True
    dx = line.box[0] - prev.box[0]
    ended = bool(SENTENCE_END.search(prev.text))
    short = prev.box[2] < col[2] - line.size * 1.5
    if ended and short:
        return True
    if ended and line.size * 0.7 < dx < line.size * 4 and abs(prev.box[0] - col[0]) < 2:
        return True
    a, b = base_style([prev]), base_style([line])
    if (a.bold, a.italic) != (b.bold, b.italic) and short and (HEADING_NO.match(prev.text) or a.bold):
        return True
    return False


def to_markup(para: Para, words: Counter) -> None:
    """줄들을 이어 붙이며 태그 붙은 원문을 만든다. 번호는 문단마다 1부터 시작한다."""
    stream: list[Char] = []
    for i, line in enumerate(para.lines):
        chars = list(line.chars)
        if i and stream and chars:
            last = stream[-1]
            if last.c in "-\u00ad" and len(stream) > 1 and stream[-2].c.isalpha() and chars[0].c.islower():
                head = re.search(r"[A-Za-z\-]+$", "".join(c.c for c in stream)).group()[:-1]
                tail = re.match(r"[a-z]+", "".join(c.c for c in chars))
                tail = tail.group() if tail else ""
                hyphenated, joined = f"{head}-{tail}".lower(), f"{head}{tail}".lower()
                compound = words[joined] == 0 and words[head.lower()] > 0 and words[tail] > 0
                if not (words[hyphenated] > words[joined] or "-" in head or compound):
                    stream.pop()          # 줄 끝 하이픈은 조판 때문에 생긴 것
            elif not last.c.isspace():
                stream.append(Char(" ", last.box, last.x, last.y, last.size, last.font, last.style))
        stream += chars

    base = para.base
    # 1) 수식 구간: 수식 글꼴 사이에 낀 괄호·숫자·쉼표도 포함한다.
    n = len(stream)
    math = [c.math for c in stream]
    row = {id(c): k for k, l in enumerate(para.lines) for c in l.chars}
    rows = [row.get(id(c), -1) for c in stream]
    # 수식에 붙은 본문 글꼴 첨자(π_ref의 ref)도 수식이다.
    for step in (1, -1):
        for q in (range(1, n) if step == 1 else range(n - 2, -1, -1)):
            a = stream[q - step]
            c = stream[q]
            if not math[q] and math[q - step] and c.c.strip() and c.size < para.size * 0.82 \
                    and abs(c.y - a.y) < para.size and abs(c.box[0] - a.box[2] if step == 1 else a.box[0] - c.box[2]) < para.size * 0.25:
                math[q] = True
    i = 0
    while i < n:
        if math[i]:
            j = i + 1
            while j < n:
                if math[j]:
                    j += 1
                    continue
                k = j
                while k < n and not math[k] and k - j < 4 and (stream[k].c in " ()[]{}|,.=+-−*/:∼<>" or stream[k].c.isdigit()):
                    k += 1
                same_line = k < n and rows[k] == rows[i]
                if k < n and math[k] and same_line and stream[k].box[0] - stream[j - 1].box[2] < stream[i].size * 1.6 \
                        and not any(stream[q].c in ",." and stream[q + 1].c == " " for q in range(j, k)):
                    for q in range(j, k):
                        math[q] = True
                    j = k + 1
                else:
                    break
            i = j
        i += 1
    out, open_style, atom_no = [], None, 0
    numbers: dict[Style, int] = {}

    def close():
        nonlocal open_style
        if open_style is not None:
            tail = ""
            while out and out[-1] == " ":
                tail += out.pop()
            out.append("{{/%d}}" % numbers[open_style])
            if tail:
                out.append(" ")
            open_style = None

    i = 0
    while i < n:
        c = stream[i]
        if math[i]:
            j = i
            while j < n and math[j] and rows[j] == rows[i]:
                j += 1
            piece = stream[i:j]
            tail = []
            while len(piece) > 1 and (piece[-1].c in ",.;:" or piece[-1].c.isspace()):
                tail.insert(0, piece.pop())
            text = "".join(p.c for p in piece)
            line = min(para.lines, key=lambda l: abs(l.y - piece[0].y))
            solo = text if re.fullmatch(r"[0-9.%×,]+", text) else None
            if solo:
                out.append(solo)
            else:
                atom_no += 1
                para.atoms[atom_no] = Atom(para.page, ink_box(piece), line.y, text, frozenset(q.origin for q in piece))
                close()
                out.append("{{m%d}}" % atom_no)
            out.extend(t.c for t in tail)
            i = j
            continue
        script = 0
        line = next((l for l in para.lines if any(x is c for x in l.chars)), None) if c.size < para.size * 0.82 else None
        if line is not None and c.c.strip():
            script = 1 if line.y - c.y > para.size * 0.12 else (-1 if c.y - line.y > para.size * 0.08 else 0)
        s = c.style
        color = 0 if s.link is not None and s.color == base.color else s.color
        style = Style(s.bold, s.italic, s.mono, color, script, s.link)
        plain = (style.bold, style.italic, style.mono, style.script, style.link) == \
                (base.bold, base.italic, base.mono, 0, None) and s.color == base.color
        if c.c.isspace():
            out.append(" ")
        elif plain:
            close()
            out.append(c.c)
        else:
            if style != open_style:
                close()
                if style not in numbers:
                    numbers[style] = len(numbers) + 1
                    para.styles[numbers[style]] = style
                out.append("{{%d}}" % numbers[style])
                open_style = style
            out.append(c.c)
        i += 1
    close()
    text = re.sub(r"([´`¨˜ˆ])\s?([A-Za-z])", lambda m: unicodedata.normalize("NFC", m[2] + ACCENTS[m[1]]), "".join(out))
    # 큰 괄호 때문에 둘로 나뉜 수식을 합친다.
    for n in sorted(para.atoms, reverse=True):
        a, b = para.atoms.get(n - 1), para.atoms[n]
        if a and re.search(r"\{\{m%d\}\} ?\{\{m%d\}\}" % (n - 1, n), text) and a.y == b.y and b.box[0] - a.box[2] < para.size:
            text = re.sub(r"\{\{m%d\}\} ?\{\{m%d\}\}" % (n - 1, n), "{{m%d}}" % (n - 1), text)
            text = re.sub(r"\{\{m(\d+)\}\}", lambda m: "{{m%d}}" % (int(m[1]) - (int(m[1]) > n)), text)
            para.atoms[n - 1] = Atom(a.page, union([a.box, b.box]), a.y, a.text + b.text, a.marks | b.marks)
            para.atoms = {k - (k > n): v for k, v in para.atoms.items() if k != n}
    # 같은 곳을 가리키는 이웃 링크("저자", "연도")는 하나로 합친다.
    text = re.sub(r"\{\{/(\d+)\}\}([,;]? ?)\{\{\1\}\}", r"\2", text)
    para.text = re.sub(r" {2,}", " ", text).strip()


def ink_box(piece: list[Char]) -> Box:
    """수식 조각의 영역. 글꼴이 알려 주는 상자가 과하게 높으므로 글자 크기로 제한한다."""
    boxes = []
    for c in piece:
        if not c.c.strip():
            continue
        if c.ink and c.ink[3] > c.ink[1]:
            boxes.append((min(c.box[0], c.ink[0]), c.ink[1] - 0.3, max(c.box[2], c.ink[2]), c.ink[3] + 0.3))
            continue
        tall = c.box[3] - c.box[1] > c.size * 1.7
        boxes.append(c.box if tall else (c.box[0], max(c.box[1], c.y - c.size * 0.95), c.box[2], min(c.box[3], c.y + c.size * 0.35)))
    return union(boxes)


# ---------------------------------------------------------------- 쪽과 문서

def survey(doc: pymupdf.Document):
    sizes, fonts, words = Counter(), Counter(), Counter()
    serif = 0
    for page in doc:
        for b in page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
            for l in b.get("lines", []):
                for s in l["spans"]:
                    n = len(s["text"].strip())
                    sizes[round(s["size"] * 2) / 2] += n
                    fonts[font_name(s["font"])] += n
                    serif += n if s["flags"] & 4 else -n
        text = re.sub(r"\S+-\n\S+", " ", page.get_text().translate(LIGATURES))      # 줄 끝에서 잘린 낱말은 세지 않는다
        words.update(w.lower() for w in re.findall(r"[A-Za-z]+(?:-[A-Za-z]+)*", text))
    main = fonts.most_common(1)[0][0]
    return sizes.most_common(1)[0][0], bool(ROMAN_CM.match(main)), serif > 0, words


def extract(path: str, pages: list[int] | None = None) -> Document:
    doc = pymupdf.open(path)
    body, cm, serif, words = survey(doc)
    out: list[Page] = []
    leadings: list[float] = []
    in_refs = False
    furniture = repeated_furniture(doc)
    for number, page in enumerate(doc, 1):
        wanted = pages is None or number in pages
        result, in_refs = extract_page(page, number, body, cm, words, in_refs, furniture, leadings)
        if wanted:
            out.append(result)
    link_paragraphs(out, body)
    return Document(path, body, median(leadings) if leadings else body * 1.2, serif, out)


def repeated_furniture(doc) -> set[str]:
    """여러 쪽의 위아래 여백에 되풀이되는 글(머리글·바닥글)."""
    seen = Counter()
    for page in doc:
        h = page.rect.height
        for b in page.get_text("blocks"):
            if b[6] == 0 and (b[3] < h * 0.09 or b[1] > h * 0.91):
                seen[re.sub(r"\d+", "#", b[4].strip())] += 1
    return {t for t, n in seen.items() if n >= max(2, len(doc) * 0.3)}


def extract_page(page, number, body, cm, words, in_refs, furniture, leadings):
    width, height = page.rect.width, page.rect.height
    links = page.get_links()
    runs, rotated = read_chars(page, links, cm)
    lines = merge_runs(runs)
    fixed = [Fixed(number, "furniture", r) for r in rotated]
    keep = []
    for l in lines:
        edge = l.box[3] < height * 0.09 or l.box[1] > height * 0.9
        if edge and (re.fullmatch(r"\W*\d{1,4}\W*", l.text) or re.sub(r"\d+", "#", l.text.strip()) in furniture):
            fixed.append(Fixed(number, "furniture", l.box))
        else:
            keep.append(l)
    lines = keep
    tables = find_tables(horizontal_rules(page), lines, body)
    figures = find_figures(page, lines, tables, body, runs)
    fixed += [Fixed(number, "table", t) for t in tables] + [Fixed(number, "figure", f) for f in figures]
    # 표·그림 안의 글자를 빼고 줄을 다시 짜서, 바로 옆 본문 줄에 섞여 들어가지 않게 한다.
    cells = [c for t in tables for c in read_cells(t, [r for r in runs if contains(t, run_box(r), 1)])]
    if tables or figures:
        runs = [r for r in runs if not any(contains(s, run_box(r), 1) for s in tables + figures)]
        taken = [f.box for f in fixed if f.kind == "furniture"]
        lines = [l for l in merge_runs(runs) if not any(contains(t, l.box, 0.5) for t in taken)]
    captions = caption_lines(lines, body)
    solid = tables + figures + [union(l.box for l in c) for c in captions]
    captioned = {id(l) for c in captions for l in c}
    beside = [c for c in captions if any(id(l) not in captioned and abs(l.y - c[0].y) < l.size for l in lines)]
    lines = [l for l in lines if not any(contains(s, l.box, 1) for s in tables + figures)]
    apart = {id(l) for c in beside for l in c}     # 본문 옆에 놓인 캡션은 본문 줄과 섞이지 않게 따로 다룬다
    lines = [l for l in lines if id(l) not in apart]
    if not lines:
        paras = []
        add_cells(paras, cells, number, words)
        return Page(number, width, height, paras, fixed, [], [], links), in_refs

    items = lines + [f for f in fixed if f.kind in ("table", "figure")]
    ordered = reading_order(items, width)
    columns: dict[int, Box] = {}
    for col in {c for c, _ in ordered}:
        members = [i for c, i in ordered if c == col and isinstance(i, Line) and abs(i.size - body) < 0.8]
        members = members or [i for c, i in ordered if c == col and isinstance(i, Line)]
        if members:
            columns[col] = column_box(members)

    steps = [b.y - a.y for (ca, a), (cb, b) in zip(ordered, ordered[1:])
             if ca == cb and isinstance(a, Line) and isinstance(b, Line)
             and abs(a.size - body) < 0.6 and abs(b.size - body) < 0.6 and body < b.y - a.y < body * 1.6]
    leading = median(steps) if steps else body * 1.2
    leadings += steps

    # 줄 → 문단·수식 덩어리
    groups: list[tuple[int, str, list]] = []
    tags = [l for l in lines if re.fullmatch(r"\(\d+(\.\d+)?[a-z]?\)", l.text.strip())]      # 홀로 떨어진 수식 번호
    for col, item in ordered:
        if isinstance(item, Fixed):
            groups.append((col, "fixed", [item]))
            continue
        cbox = columns[col]
        if is_equation(item, cbox, body, any(q is not item and q.box[0] > item.box[2] and
                                             overlap(q.box[1], q.box[3], item.box[1], item.box[3]) > 0 for q in tags)):
            if groups and groups[-1][1] == "eq" and groups[-1][0] == col and item.box[1] - groups[-1][2][-1].box[3] < leading * 0.9:
                groups[-1][2].append(item)
            else:
                groups.append((col, "eq", [item]))
            continue
        if groups and groups[-1][1] == "text":
            prev = groups[-1][2][-1]
            directly_below = 0 < item.y - prev.y < leading * 1.35 and abs(item.box[0] - prev.box[0]) < 30
            if groups[-1][0] != col and not directly_below:
                groups.append((col, "text", [item]))
                continue
            wraps = wrap_limit(prev, cbox, solid)
            if not splits(prev, item, (cbox[0], cbox[1], wraps, cbox[3]), leading, body):
                groups[-1][2].append(item)
                continue
        groups.append((col, "text", [item]))

    groups = keep_code([(g[0], "eq", g[2]) if g[1] == "text" and formula_block(g[2]) else g for g in groups])
    groups = absorb(groups, body)
    grid = grid_items(groups)
    groups += [(0, "text", c) for c in beside]
    paras, flow, frames = [], [], []
    seen_abstract = number > 1
    largest = max((m.size for _, what, ms in groups if what == "text" for m in ms if m.box[1] < height * 0.35 and len(m.text) > 8), default=0)
    last_frame: float | None = None
    for col, what, members in groups:
        cbox = columns.get(col, (0, 0, width, height))
        if what == "fixed":
            last_frame = None
            continue
        box = union(m.box for m in members)
        if what == "eq":
            item = Fixed(number, "equation", box, movable=True, marks=frozenset(c.origin for m in members for c in m.chars))
            fixed.append(item)
        else:
            size = Counter(round(m.size, 1) for m in members).most_common(1)[0][0]
            kind = classify(members, box, size, cbox, number, height, body, seen_abstract, in_refs, page, largest)
            if id(members) in grid and kind in ("body", "list", "small"):
                kind = "cell"
            text = " ".join(m.text for m in members)
            if re.fullmatch(r"(\d+\.?\s*)?(\w+\s+)?(References|Bibliography|Works Cited)", text.strip(), re.I):
                in_refs, kind = True, "ref"
            elif in_refs and kind == "heading":
                in_refs = False
            if kind == "heading" or (kind in ("body", "list", "small") and is_prose(members, text)):
                seen_abstract = True
            item = Para(f"p{number:03d}-{len(paras) + 1:02d}", number, kind, members, box, size, base_style(members))
            in_flow = kind in ("body", "list", "heading")
            set_alignment(item, cbox if in_flow or len(members) == 1 else box, solid)
            to_markup(item, words)
            paras.append(item)
        if what == "eq" or item.kind in ("body", "list", "heading"):
            # 표를 피해 흐르는 문단은 중간에 폭이 바뀌므로 줄 단위로 틀을 만든다.
            parts = [(box, cbox[2])] if what == "eq" else \
                [(m.box, max(m.box[2], wrap_limit(m, cbox, solid))) for m in members]
            for k, (part, right) in enumerate(parts):
                left = min(cbox[0], part[0])
                if last_frame is not None and abs(last_frame - left) < 6 and \
                        abs(frames[-1][2] - right) < 8 and part[1] >= frames[-1][3] - leading:
                    gap = max(0.0, part[1] - frames[-1][3])
                    frames[-1] = (min(frames[-1][0], left), frames[-1][1], max(frames[-1][2], right), max(frames[-1][3], part[3]))
                else:
                    # 폭만 달라지며 바로 아래로 이어지는 틀은 앞 틀 끝에 붙여, 사이 간격이 사라지지 않게 한다.
                    below = last_frame is not None and abs(last_frame - left) < 6 and 0 <= part[1] - frames[-1][3] < leading * 2.5 \
                        and right < frames[-1][2] + 8
                    gap = part[1] - frames[-1][3] if below else 0.0
                    frames.append((left, frames[-1][3] if below else part[1], right, part[3]))
                last_frame = left
                if k == 0:
                    item.gap, item.frame = gap, len(frames) - 1
            flow.append(item)
        else:
            last_frame = None
    add_cells(paras, cells, number, words)
    flow, frames = settle_headings(flow, frames)
    return Page(number, width, height, paras, fixed, frames, flow, links), in_refs


def read_cells(table: Box, runs: list[list[Char]]) -> list[tuple[Line, Box, str]]:
    """표를 칸으로 나눈다. (칸, 쓸 수 있는 자리, 정렬)을 돌려준다. 숫자만 든 칸은 옮길 것이 없다."""
    cells: list[Line] = []
    for line in merge_runs(runs):
        part: list[Char] = []
        for c in line.chars:
            solid = [q for q in part if q.c.strip()]
            if solid and c.c.strip() and c.box[0] - solid[-1].box[2] > line.size * 0.75:
                cells.append(cell_line(part))
                part = []
            part.append(c)
        if any(c.c.strip() for c in part):
            cells.append(cell_line(part))
    out = []
    for c in cells:
        if not re.search(r"[^\W\d_]{2,}", c.text) or any(q.math for q in c.chars):
            continue
        row = [o.box for o in cells if o is not c and overlap(o.box[1], o.box[3], c.box[1], c.box[3]) > 1]
        left = max([(b[2] + c.box[0]) / 2 for b in row if b[2] <= c.box[0]], default=table[0])
        right = min([(b[0] + c.box[2]) / 2 for b in row if b[0] >= c.box[2]], default=table[2])
        others = [o.box for o in cells if o is not c and overlap(o.box[0], o.box[2], c.box[0], c.box[2]) > 1]
        flush = sum(abs(b[0] - c.box[0]) < 1.5 for b in others)
        middle = sum(abs(b[0] + b[2] - c.box[0] - c.box[2]) < 3 for b in others)
        out.append((c, (left, c.box[1], right, c.box[3]), "left" if flush >= middle and flush else "center"))
    return out


def cell_line(chars: list[Char]) -> Line:
    while chars and not chars[-1].c.strip():
        chars = chars[:-1]
    size = Counter(round(c.size, 1) for c in chars).most_common(1)[0][0]
    return Line(chars, union(c.box for c in chars if c.c.strip()), chars[0].y, size)


def add_cells(paras: list[Para], cells, number: int, words: Counter) -> None:
    for line, room, align in cells:
        p = Para(f"p{number:03d}-{len(paras) + 1:02d}", number, "cell", [line], line.box, line.size, base_style([line]), align=align, spot=None)
        p.room = room
        to_markup(p, words)
        paras.append(p)


def mostly_math(line: Line) -> bool:
    solid = [c for c in line.chars if c.c.strip()]
    words = [w for w in re.findall(r"[^\W\d_]{3,}", "".join(" " if c.math else c.c for c in line.chars)) if w not in FUNCTIONS]
    return bool(solid) and sum(c.math for c in solid) > 0.45 * len(solid) and len(words) <= 1


def formula_block(lines: list[Line]) -> bool:
    """들여 쓰지 않았고 번호도 없지만 기호로만 이루어진 덩어리."""
    solid = sum(bool(c.c.strip()) for l in lines for c in l.chars)
    return solid >= 12 and all(mostly_math(l) for l in lines)


CODE = re.compile(r"^\s*(import|from|def|class|return|for|while|if)\s.*[:.(\w]$|\w+\([^)]*\)\s*$|^\s*[\w, ]+ = \S|[{};]\s*$|[=!]=")


def keep_code(groups: list) -> list:
    """고정폭 글꼴로 쓴 프로그램 코드는 수식처럼 원본을 그대로 옮긴다. 고정폭으로 쓴 산문(프롬프트 등)은 번역한다."""
    mono = [g[1] == "text" and base_style(g[2]).mono for g in groups]
    out, i = list(groups), 0
    while i < len(groups):
        j = i
        while j < len(groups) and mono[j]:
            j += 1
        lines = [l for g in groups[i:j] for l in g[2]]
        if len(lines) >= 2 and sum(bool(CODE.search(l.text)) for l in lines) >= max(2, len(lines) * 0.3):
            for k in range(i, j):
                out[k] = (groups[k][0], "eq", groups[k][2])
        i = max(j, i + 1)
    return out


def grid_items(groups: list) -> set[int]:
    """이름 목록처럼 짧은 항목을 바둑판으로 늘어놓은 곳. 순서대로 흘리지 않고 제자리에서 옮긴다."""
    short = [(m[0].box, id(m)) for _, what, m in groups if what == "text" and len(m) == 1 and len(m[0].text) < 45]
    rows: list[list] = []
    for box, key in sorted(short, key=lambda x: (round(x[0][1]), x[0][0])):
        if rows and abs(rows[-1][0][0][1] - box[1]) < 2.5 and box[0] > rows[-1][-1][0][2]:
            rows[-1].append((box, key))
        else:
            rows.append([(box, key)])
    wide = [r for r in rows if len(r) >= 3]
    out: set[int] = set()
    for r in wide:
        near = [q for q in rows if q is not r and abs(q[0][0][1] - r[0][0][1]) < 40
                and all(any(abs(b[0] - c[0]) < 6 for c, _ in r) for b, _ in q)]
        if any(len(q) >= 3 for q in near):
            out |= {k for q in [r] + near for _, k in q}
    return out


def absorb(groups: list, body: float) -> list:
    """수식 바로 아래의 작은 설명이나 외따로 떨어진 숫자를 그 수식에 합친다."""
    eqs = [(union(m.box for m in g[2]), g) for g in groups if g[1] == "eq"]
    rest, out = [], []
    for g in groups:
        if g[1] == "text":
            b = union(m.box for m in g[2])
            tiny = all(m.size < body * 0.8 for m in g[2]) or len("".join(m.text for m in g[2])) <= 6
            home = next((e for eb, e in eqs if tiny and b[0] > eb[0] - 20 and b[2] < eb[2] + 20 and overlap(b[1] - 7, b[3] + 7, eb[1], eb[3]) > 0), None)
            if not home and len(g[2]) == 1 and mostly_math(g[2][0]):
                # 큰 괄호 안에서 끊긴 수식의 나머지 조각은 같은 높이에 나란히 놓여 있다.
                home = next((e for eb, e in eqs if e[0] == g[0] and overlap(b[1], b[3], eb[1], eb[3]) > 0.5 * (b[3] - b[1])), None)
            if home:
                home[2].extend(g[2])
                continue
        rest.append(g)
    for g in rest:          # 설명을 다 붙인 뒤에 이웃한 수식을 합친다
        if g[1] == "eq" and out and out[-1][1] == "eq" and out[-1][0] == g[0] and \
                overlap(*[f(m.box[k] for m in q[2]) for q in (out[-1], g) for f, k in ((min, 1), (max, 3))]) > -body * 0.5:
            out[-1][2].extend(g[2])
            continue
        out.append(g)
    return out


def settle_headings(flow: list, frames: list[Box]):
    """홀로 떨어진 제목(초록 등)은 본문과 함께 흐르지 않고 제자리에 둔다."""
    used: dict[int, list] = {}
    for i in flow:
        used.setdefault(i.frame, []).append(i)
    alone = {f for f, items in used.items() if len(items) == 1 and getattr(items[0], "kind", "") == "heading" and items[0].align == "center"
             and not (f + 1 < len(frames) and abs(frames[f + 1][0] - frames[f][0]) < 6)}
    if not alone:
        return flow, frames
    renumber = {f: n for n, f in enumerate(f for f in range(len(frames)) if f not in alone)}
    flow = [i for i in flow if i.frame not in alone]
    for i in flow:
        i.frame = renumber[i.frame]
    return flow, [f for n, f in enumerate(frames) if n not in alone]


def wrap_limit(line: Line, col: Box, solid: list[Box]) -> float:
    """줄 오른쪽에 표나 그림이 끼어 있으면 그 앞까지가 쓸 수 있는 폭이다."""
    limit = col[2]
    for s in solid:
        if s[0] > line.box[0] + 40 and s[0] < limit and s[1] - 6 < line.y < s[3] + 6:
            limit = min(limit, max(line.box[2], s[0] - 8))
    return limit


def capital_heading(members: list[Line], text: str) -> bool:
    """굵지도 크지도 않고 대문자로만 쓴 제목. 작은 대문자는 글자 크기가 섞여 있어 크기로는 알 수 없다."""
    letters = [c for c in text if c.isalpha()]
    return len(members) <= 2 and 4 <= len(letters) and len(text) < 120 and all(c.isupper() for c in letters) \
        and bool(HEADING_NO.match(text) or re.fullmatch(r"(APPENDIX|APPENDICES|ABSTRACT|ACKNOWLEDGE?MENTS?|SUPPLEMENTARY MATERIALS?)", text.strip()))


def is_prose(members: list[Line], text: str) -> bool:
    """"초록"이라는 제목 없이 바로 시작하는 본문을 저자·소속 목록과 가른다. 이름과 기관은 대부분 대문자로 시작한다."""
    words = [w for w in re.findall(r"[^\W\d_]+", text) if len(w) > 1]
    if len(members) < 3 or len(words) < 40 or "@" in text:
        return False
    return sum(not w[0].isupper() for w in words) > len(words) * 0.7


def classify(members, box, size, col, number, height, body, seen_abstract, in_refs, page, largest) -> str:
    text = " ".join(m.text for m in members)
    style = base_style(members)
    if CAPTION.match(text):
        return "caption"
    if number == 1 and box[1] < height * 0.35 and not re.match(r"\d", text) and not seen_abstract \
            and (size > body * 1.3 or (size > body * 1.15 and size >= largest - 0.3)):
        return "title"
    if capital_heading(members, text):
        return "heading"
    if in_refs and not (size > body + 0.8 or (style.bold and len(text) < 80)):
        return "ref"
    if size < body - 0.7 and box[1] > height * 0.6 and (members[0].chars[0].size < size - 0.8 or re.match(r"[\d*†‡§]", text)):
        return "footnote"
    if number == 1 and not seen_abstract and not re.match(r"abstract\b", text, re.I) and not HEADING_NO.match(text) \
            and not is_prose(members, text):
        return "author"
    if len(members) <= 3 and len(text) < 140 and (size > body + 0.8 or style.bold or
                                                  (style.italic and HEADING_NO.match(text))) and not SENTENCE_END.search(text):
        return "heading"
    if abs(size - body) > 0.7:
        return "small"
    return "list" if BULLET.match(text) else "body"


def set_alignment(p: Para, col: Box, solid: list[Box]) -> None:
    first, rest = p.lines[0], p.lines[1:]
    right = wrap_limit(first, col, solid)
    mid = (col[0] + right) / 2
    centered = all(abs((l.box[0] + l.box[2]) / 2 - mid) < 4 for l in p.lines) and \
        any(l.box[0] - col[0] > 8 for l in p.lines)
    if centered and p.kind != "body" or (centered and len(p.lines) > 1):
        p.align = "center"
        return
    if p.kind not in ("body", "list", "heading"):
        p.indent = first.box[0] - min(l.box[0] for l in p.lines)
        p.indent = p.indent if p.indent > 1.5 else 0.0
        p.align = "left" if len(p.lines) == 1 else "justify"
        return
    p.left = max(0.0, min(l.box[0] for l in (rest or [first])) - col[0])
    if p.left < 2 or (not rest and p.kind == "body"):
        p.left = 0.0
    p.indent = first.box[0] - col[0] - p.left
    if abs(p.indent) < 1.5:
        p.indent = 0.0
    if p.kind == "heading":
        p.align = "left"


def link_paragraphs(pages: list[Page], body: float) -> None:
    """단이나 쪽이 바뀌며 끊긴 문단을 앞 문단에 잇는다."""
    prev: Para | None = None
    for page in pages:
        for item in page.flow:
            if isinstance(item, Fixed):
                prev = None
                continue
            if prev and item.kind == "body" and prev.kind in ("body", "list") and \
                    (item.page != prev.page or item.frame != prev.frame):
                tail = re.sub(r"\{\{[^}]*\}\}", "", prev.text)
                head = re.sub(r"\{\{[^}]*\}\}", "", item.text)
                if not SENTENCE_END.search(tail) and re.match(r"[a-z(\[0-9]", head) and abs(prev.size - item.size) < 0.6 \
                        and abs(item.page - prev.page) <= 1:
                    item.continues = prev.id
            prev = item
