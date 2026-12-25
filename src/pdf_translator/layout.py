"""번역문을 쪽에 배치한다. 본문은 단을 따라 이어 흐르고, 글자 크기는 문서 전체에서 맞춘다."""
from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median

from .languages import Language
from .messages import say
from .model import Box, Document, Fixed, Page, Para, overlap, place, union
from .typeset import Fonts, Piece, Rich, Row, Shaped, parse
from .units import Unit

ASCENT, DESCENT = 0.86, 0.24
MIN_SCALE = 0.72


@dataclass
class Placed:
    piece: Piece
    x: float
    y: float
    size: float


@dataclass
class Moved:
    item: Fixed
    x: float
    y: float
    scale: float = 1.0


@dataclass
class PageLayout:
    page: Page
    texts: list[Placed] = field(default_factory=list)
    moved: list[Moved] = field(default_factory=list)
    replaced: list[Para] = field(default_factory=list)
    scale: float = 1.0             # 언어 기본 크기에 대한 본문 배율
    leading: float = 1.0
    overflow: list[str] = field(default_factory=list)
    rows: list[dict] = field(default_factory=list)      # 검수용 기록


@dataclass
class Job:
    para: Para
    shaped: Shaped | None          # None이면 앞 문단에 합쳐진 자리
    starts: bool = True


def slice_rich(rich: Rich, a: int, b: int) -> Rich:
    while a < b and rich.text[a].isspace():
        a += 1
    return Rich(rich.text[a:b], rich.styles[a:b], {i - a: x for i, x in rich.atoms.items() if a <= i < b})


def split_by_page(unit: Unit, rich: Rich, mode: str) -> dict[int, Rich]:
    """쪽을 넘는 문단은 원문이 나뉜 비율에 가까운 자리에서 나눈다."""
    from .typeset import break_points
    sizes: dict[int, int] = {}
    for p in unit.paras:
        sizes[p.page] = sizes.get(p.page, 0) + sum(len(l.chars) for l in p.lines)
    if len(sizes) == 1:
        return {unit.paras[0].page: rich}
    points, total, at, start, out = break_points(rich.text, mode), sum(sizes.values()), 0, 0, {}
    for n, (page, size) in enumerate(sizes.items()):
        at += size
        end = len(rich.text) if n == len(sizes) - 1 else \
            min((p for p in points if p > start), key=lambda p: abs(p - len(rich.text) * at / total), default=len(rich.text))
        out[page] = slice_rich(rich, start, end)
        start = end
    return out


class Composer:
    def __init__(self, doc: Document, units: list[Unit], translations: dict[str, str], lang: Language):
        self.doc, self.lang = doc, lang
        self.fonts = Fonts(lang, doc.serif)
        if lang.rtl:
            for page in doc.pages:
                mirror(page)
        self.jobs: dict[int, dict[str, Job]] = {p.number: {} for p in doc.pages}
        for unit in units:
            markup = translations.get(unit.id)
            if not markup or (unit.kind == "cell" and markup == unit.text):
                continue
            if unit.kind == "cell":
                for p in unit.paras:
                    self.jobs[p.page][p.id] = Job(p, Shaped(parse(markup, p.base, p.styles, p.atoms), self.fonts, p.size))
                continue
            rich = parse(markup, unit.paras[0].base, unit.styles, unit.atoms)
            parts = split_by_page(unit, rich, lang.breaks)
            done = set()
            for p in unit.paras:
                if p.page in done:
                    self.jobs[p.page][p.id] = Job(p, None)
                else:
                    done.add(p.page)
                    self.jobs[p.page][p.id] = Job(p, Shaped(parts[p.page], self.fonts, p.size), p is unit.paras[0])
        self.origin = {(p.number, i): x for p in doc.pages for i, x in enumerate(getattr(p, "origins", []))}
        self.bottom = max((f[3] for p in doc.pages for f in p.frames), default=0)
        heights = [l.box[3] - l.box[1] for p in doc.pages for q in p.paras if q.kind == "body" for l in q.lines[:3]]
        self.line_gap = max(0.0, doc.leading - (median(heights) if heights else doc.body_size * 1.15))

    # ------------------------------------------------------------ 문서

    def compose(self) -> list[PageLayout]:
        best = {}
        for page in self.doc.pages:
            if any(j.shaped for j in self.jobs[page.number].values()) and page.frames:
                best[page.number] = self.largest_scale(page)
        fitting = sorted(best.values())
        # 몇몇 쪽이 빡빡하다고 문서 전체를 줄이지는 않는다. 대부분이 들어가는 크기를 고른다.
        common = min(1.0, max(0.86, fitting[int(len(fitting) * 0.15)])) if fitting else 1.0
        self.common = common
        return [self.compose_page(p, min(common, best.get(p.number, common))) for p in self.doc.pages]

    def largest_scale(self, page: Page) -> float:
        lo = self.lang.leading[0]
        for step in range(0, 57):
            scale = 1.0 - step * 0.005
            if self.flow(page, scale, lo, extend=True).overflow == []:
                return scale
        return MIN_SCALE

    def compose_page(self, page: Page, scale: float) -> PageLayout:
        lo, hi = self.lang.leading
        layout = None
        if page.frames:
            extend = bool(self.flow(page, scale, lo, extend=False).overflow)
            low, high = lo, hi
            layout = self.flow(page, scale, hi, extend)
            if layout.overflow:
                for _ in range(9):
                    mid = (low + high) / 2
                    trial = self.flow(page, scale, mid, extend)
                    low, high = (low, mid) if trial.overflow else (mid, high)
                layout = self.flow(page, scale, low, extend)
        layout = layout or PageLayout(page, scale=scale)
        layout.moved += [Moved(x, x.spot[0], x.spot[1]) for x in page.fixed if x.spot]
        self.carry(page, layout)
        self.place_fixed_text(page, layout, scale)
        return layout

    def carry(self, page: Page, layout: PageLayout) -> None:
        """단이 좌우로 바뀐 쪽에서는 번역하지 않는 문단(참고문헌 등)도 제 단을 따라 옮긴다."""
        jobs = self.jobs[page.number]
        for p in page.paras:
            if p.spot and p.id not in jobs and p not in page.flow:
                item = Fixed(page.number, "text", p.box, marks=frozenset(c.origin for l in p.lines for c in l.chars))
                layout.moved.append(Moved(item, p.spot[0], p.spot[1]))
                layout.replaced.append(p)

    # ------------------------------------------------------------ 본문 흐름

    @staticmethod
    def stacked(a: Box, b: Box) -> bool:
        return abs(a[0] - b[0]) < 6 and abs(a[3] - b[1]) < 0.5

    def frames(self, page: Page, extend: bool, scale: float = 1.0) -> list[Box]:
        frames = self.wrapped(page, scale)
        if not extend:
            return frames
        out = []
        for i, f in enumerate(frames):
            limit = max(self.bottom, f[3])
            walls = [place(x) for x in page.fixed if not x.movable] + [g for j, g in enumerate(frames) if j != i] + \
                    [place(p) for p in page.paras if p not in page.flow]
            for b in walls:
                if b[1] > f[3] - 2 and overlap(f[0], f[2], b[0], b[2]) > 4:
                    limit = min(limit, b[1] - self.doc.body_size * 0.7)
            out.append((f[0], f[1], f[2], max(f[3], limit)))
        return out

    def wrapped(self, page: Page, scale: float) -> list[Box]:
        """본문이 감싸는 표의 캡션이 길어지면, 그만큼 아래 본문이 늦게 넓어지게 한다."""
        frames = list(page.frames)
        for p in page.paras:
            job = self.jobs[page.number].get(p.id)
            if p.kind != "caption" or p in page.flow or not job or not job.shaped:
                continue
            home = place(p)
            for k in range(1, len(frames)):
                f, g = frames[k - 1], frames[k]
                if abs(f[0] - g[0]) > 6 or abs(f[3] - g[1]) > p.size or g[1] < home[3] - 2 or g[1] > home[3] + p.size * 2 or overlap(home[0], home[2], g[0], g[2]) < 2 \
                        or overlap(home[0], home[2], f[0], f[2]) > 2:
                    continue
                box = self.room(page, p, union(frames))
                size, leading = p.size * self.lang.scale * min(1.0, scale), self.lang.leading[0] + 0.12
                rows = job.shaped.rows(lambda i: box[2] - box[0], size, min(p.indent, size * 2))
                floor = home[1] + size * (ASCENT + DESCENT) + (len(rows) - 1) * size * min(self.lang.leading[1], leading) + size * 0.4
                if g[1] < floor < g[3] - size * 2:
                    frames[k - 1], frames[k] = (*f[:3], floor), (g[0], floor, *g[2:])
        return frames

    def flow(self, page: Page, scale: float, leading: float, extend: bool) -> PageLayout:
        layout = PageLayout(page, scale=scale, leading=leading)
        frames, jobs = self.frames(page, extend, scale), self.jobs[page.number]
        if not any(j.shaped for j in jobs.values()):
            return layout
        n, y, fresh = 0, frames[0][1], True
        for index, item in enumerate(page.flow):
            job = jobs.get(item.id) if isinstance(item, Para) else None
            if isinstance(item, Para) and job is None:
                job = Job(item, self.original(item))        # 번역이 없는 문단은 원문을 같은 흐름에 다시 놓는다
            if job and job.shaped is None:
                layout.replaced.append(item)
                continue
            extra = 0.0 if fresh else max(0.0, item.gap - self.line_gap) * scale
            if isinstance(item, Fixed):
                height = item.box[3] - item.box[1]
                y += extra + (0 if fresh else self.doc.body_size * 0.25)
                if y + height > frames[n][3] + 1.5 and n + 1 < len(frames):
                    n, y = n + 1, frames[n + 1][1]
                if y + height > frames[n][3] + 1.5:
                    layout.overflow.append(say("formula", "수식"))
                source = page.frames[item.frame] if item.frame < len(page.frames) else frames[n]
                x = item.box[0] - self.origin.get((page.number, item.frame), source[0]) + frames[n][0]
                layout.moved.append(Moved(item, x, y))
                y += height + self.doc.body_size * 0.1
                fresh = False
                continue
            size = item.size * self.lang.scale * scale
            step = size * leading
            layout.replaced.append(item)
            top = y if fresh else y + extra + max(0.0, step - size * (ASCENT + DESCENT))
            keep = 2.6 if item.kind == "heading" and index + 1 < len(page.flow) else 0
            if top + size + keep * step > frames[n][3] and n + 1 < len(frames) and not fresh:
                top = max(top, frames[n + 1][1]) if self.stacked(frames[n], frames[n + 1]) else frames[n + 1][1]
                n += 1
            capacity = [max(0, int((frames[n][3] - top - size * (ASCENT + DESCENT)) / step + 1.02))]
            for f in frames[n + 1:]:
                capacity.append(int((f[3] - f[1] - size * (ASCENT + DESCENT)) / step + 1.02))

            def frame_of(row, start=n):
                for k, c in enumerate(capacity):
                    if row < c:
                        return start + k
                    row -= c
                return start + len(capacity) - 1

            indent = self.indent(item, size, frames[n]) if job.starts else 0.0
            left = item.left if item.left < (frames[n][2] - frames[n][0]) * 0.5 else 0.0
            # 줄의 폭은 그 줄이 놓일 틀을 미리 정해야 알 수 있다. 어긋나면 틀에 들어간 줄 수를 고쳐 다시 나눈다.
            while True:
                rows = job.shaped.rows(lambda i: frames[frame_of(i)][2] - frames[frame_of(i)][0] - left, size, indent)
                spots, m, count, baseline, bottom, fits, over = [], n, 0, None, top, True, []
                for k, row in enumerate(rows):
                    up, down = row_extent(row, size)
                    nxt = top + up if baseline is None else max(baseline + step, bottom + up + size * 0.06)
                    target = max(m, frame_of(k))
                    if target > m:
                        joined = self.stacked(frames[m], frames[target])
                        nxt = max(nxt, frames[target][1] + up) if joined else frames[target][1] + up
                        m, count = target, 0
                    if nxt + down > frames[m][3] + 1.5:
                        if m + 1 < len(frames):
                            capacity[m - n], fits = count, False
                            break
                        over.append(item.id)
                    baseline, bottom, count = nxt, nxt + down, count + 1
                    spots.append((row, m, nxt))
                if fits:
                    break
            layout.overflow += over
            for k, (row, m, line) in enumerate(spots):
                self.put_row(layout, item, row, frames[m], left, indent if k == 0 else 0.0, line, size)
            n = m
            y, fresh = bottom, False
        return layout

    def original(self, para: Para) -> Shaped:
        return Shaped(parse(para.text, para.base, para.styles, para.atoms), self.fonts, para.size)

    def indent(self, item: Para, size: float, frame: Box) -> float:
        if item.kind != "body" and item.indent > 0 or item.indent < 0:
            return item.indent if item.kind == "list" else max(0.0, item.indent)
        if item.indent > 3 and self.lang.indent_em:
            return self.lang.indent_em * size
        return min(item.indent, size * 2)

    def put_row(self, layout: PageLayout, para: Para, row: Row, frame: Box, left: float, indent: float, y: float, size: float,
                align: str | None = None) -> None:
        align = align or para.align
        width = frame[2] - frame[0] - left - indent
        used = row.width * size
        rtl = self.lang.rtl
        spaces = [p for p in row.pieces if p.space]
        joints = max(0, len(row.pieces) - 1)
        extra = letter = 0.0
        slack = width - used
        if align == "justify" and not row.last and slack > 0:
            if self.lang.breaks == "char" and joints:
                letter = slack / joints if slack / joints < size * 0.6 else 0.0
            elif spaces and self.lang.breaks != "thai" and slack / len(spaces) < size * 0.9:
                extra = slack / len(spaces)
        filled = used + extra * len(spaces) + letter * joints
        if align == "center":
            x = frame[0] + left + (width - filled) / 2
        elif rtl:
            x = frame[2] - left - indent - filled
        else:
            x = frame[0] + left + indent
        layout.rows.append(dict(id=para.id, box=(x, y - size * ASCENT, x + filled, y + size * DESCENT), size=size, frame=frame,
                                over=used - width, extra=extra, last=row.last, para=para.size))
        for p in row.pieces:
            if not p.space or p.style.link is not None:
                layout.texts.append(Placed(p, x, y - p.rise * size, size * p.shrink))
            elif p.space:
                layout.texts.append(Placed(p, x, y, size))
            x += p.width * size + (extra if p.space else 0.0) + letter

    # ------------------------------------------------------------ 제목·캡션·각주처럼 자리가 정해진 글

    def place_fixed_text(self, page: Page, layout: PageLayout, body_scale: float) -> None:
        jobs = self.jobs[page.number]
        apart = [p for p in page.paras if p.id in jobs and jobs[p.id].shaped and p not in page.flow]
        margins = union([place(p) for p in page.paras] + page.frames) if page.paras else (0, 0, page.width, page.height)
        for p in apart:
            shaped = jobs[p.id].shaped
            if p.kind == "cell":
                self.place_cell(p, shaped, layout)
                continue
            box = self.room(page, p, margins)
            lo, hi = self.lang.leading
            chosen = None
            for k in range(0, 60):
                scale = min(1.0, body_scale) - k * 0.01
                size = p.size * self.lang.scale * scale
                for leading in (min(hi, lo + 0.12), lo):
                    rows = shaped.rows(lambda i: box[2] - box[0], size, min(p.indent, size * 2))
                    tall = size * (ASCENT + DESCENT) + (len(rows) - 1) * size * leading
                    chosen = (rows, size, leading)
                    if tall <= box[3] - box[1] + 1.5:
                        break
                else:
                    continue
                break
            else:
                layout.overflow.append(p.id)
            rows, size, leading = chosen
            layout.replaced.append(p)
            align = "center" if self.centered(p, margins) else ("justify" if len(rows) > 1 else "left")
            if self.lang.rtl and align == "left":
                align = "justify"
            home = place(p)
            tall = size * (ASCENT + DESCENT) + (len(rows) - 1) * size * leading
            if p.kind == "caption" and tall > home[3] - home[1]:      # 아래가 표로 막힌 캡션은 위로 늘린다
                others = [place(x) for x in page.fixed] + [place(q) for q in page.paras if q is not p]
                below = min((b[1] for b in others if b[1] >= home[3] - 2 and overlap(home[0], home[2], b[0], b[2]) > 2), default=1e6)
                above = max((b[3] for b in others if b[3] <= home[1] + 2 and overlap(home[0], home[2], b[0], b[2]) > 2), default=20)
                lift = min(home[1] + tall + size * 0.35 - below, max(0.0, home[1] - above - 3))
                home = (home[0], home[1] - max(0.0, lift), home[2], home[3])
            y = home[1] + size * ASCENT + (max(0, (home[3] - home[1]) - size * (ASCENT + DESCENT)) / 2 if len(rows) == len(p.lines) == 1 else 0)
            for k, row in enumerate(rows):
                self.put_row(layout, p, row, box, 0.0, min(p.indent, size * 2) if k == 0 else 0.0, y, size, align)
                y += size * leading

    def place_cell(self, p: Para, shaped: Shaped, layout: PageLayout) -> None:
        room = p.room or p.box
        table = next((x for x in layout.page.fixed if x.kind == "table" and x.spot and x.box[0] <= p.box[0] <= x.box[2]
                      and x.box[1] <= p.box[1] <= x.box[3]), None)
        shift = table.spot[0] - table.box[0] if table else 0.0
        size = p.size * self.lang.scale
        if len(p.lines) > 1:               # 칸 안에서 줄이 바뀌는 글은 그 칸의 높이에 맞춘다
            leading = self.lang.leading[0]
            while True:
                rows = shaped.rows(lambda i: room[2] - room[0], size)
                if size * (ASCENT + DESCENT + (len(rows) - 1) * leading) <= room[3] - room[1] + 1.5 or size < p.size * 0.6:
                    break
                size *= 0.97
            layout.replaced.append(p)
            for k, row in enumerate(rows):
                self.put_row(layout, p, row, (room[0] + shift, room[1], room[2] + shift, room[3]), 0.0, 0.0,
                             room[1] + size * (ASCENT + k * leading), size, "left")
            return
        row = shaped.rows(lambda i: 1e6, size)[0]
        if p.align == "left":
            room = (p.box[0], room[1], room[2], room[3])
        else:                              # 가운데 맞춤이 어긋나지 않도록 좁은 쪽에 맞춘다
            mid = (p.box[0] + p.box[2]) / 2
            half = min(mid - room[0], room[2] - mid)
            room = (mid - half, room[1], mid + half, room[3])
        size = min(size, (room[2] - room[0]) / max(row.width, 0.1))
        room = (room[0] + shift, room[1], room[2] + shift, room[3])
        layout.replaced.append(p)
        if p.align == "left" and self.lang.rtl:
            room = (room[0], room[1], room[0] + row.width * size, room[3])
        self.put_row(layout, p, row, room, 0.0, 0.0, p.lines[0].y, size, p.align)

    def centered(self, p: Para, margins: Box) -> bool:
        if p.align == "center" or p.kind == "title":
            return p.kind != "title" or abs((place(p)[0] + place(p)[2]) / 2 - (margins[0] + margins[2]) / 2) < 12
        return False

    def room(self, page: Page, p: Para, margins: Box) -> Box:
        """이 글이 다른 요소를 건드리지 않고 쓸 수 있는 자리."""
        others = [place(x) for x in page.fixed] + [place(q) for q in page.paras if q is not p]
        home = place(p)
        left, right = home[0], home[2]
        if len(p.lines) == 1 or p.kind == "title":
            left_limit, right_limit = margins[0], margins[2]
            for f in page.frames:
                if f[0] - 3 <= home[0] and home[2] <= f[2] + 3:
                    left_limit, right_limit = max(left_limit, f[0]), min(right_limit, f[2])
            for b in others + (page.frames if p.kind == "caption" and p not in page.flow else []):
                if overlap(home[1], home[3], b[1], b[3]) > 2:
                    if b[0] >= home[2]:
                        right_limit = min(right_limit, b[0] - 8)
                    elif b[2] <= home[0]:
                        left_limit = max(left_limit, b[2] + 8)
            if p.align == "center" or p.kind in ("title", "caption"):
                mid = (left + right) / 2
                half = max((right - left) / 2, min(mid - left_limit, right_limit - mid))
                left, right = mid - half, mid + half
                if p.kind == "caption" and abs(home[0] - left_limit) < 3:
                    left, right = home[0], max(home[2], right_limit)
            else:
                left, right = (min(left, left_limit), right) if self.lang.rtl else (left, max(right, right_limit))
        floor = page.height - 30
        for b in others:
            if b[1] >= home[3] - 2 and overlap(left, right, b[0], b[2]) > 2:
                floor = min(floor, b[1] - 3)
        return (left, home[1], right, max(home[3], min(floor, home[3] + p.size * 2.5)))


def mirror(page: Page) -> None:
    """오른쪽부터 읽는 언어는 단의 좌우도 뒤집는다. 표와 그림은 뒤집지 않고 자리만 옮긴다."""
    lefts = sorted(f[0] for f in page.frames)
    if not lefts or lefts[-1] - lefts[0] < page.width * 0.25:
        return
    axis = min(f[0] for f in page.frames) + max(f[2] for f in page.frames)

    def flip(b: Box) -> Box:
        return (axis - b[2], b[1], axis - b[0], b[3])

    page.origins = [f[0] for f in page.frames]
    page.frames = [flip(f) for f in page.frames]
    captions = [p for p in page.paras if p.kind == "caption"]
    # 넓은 캡션뿐 아니라, 짧아도 쪽 한가운데를 가로지르는 캡션은 두 단에 걸친 그림의 것이다.
    wide = [c for c in captions if c.box[2] - c.box[0] > (axis - 2 * lefts[0]) * 0.6 or c.box[0] + 6 < axis / 2 < c.box[2] - 6]

    def single(f: Fixed) -> bool:
        """한 단 안에 있고, 전체 폭 캡션이 딸린 그림의 일부가 아닌 것만 옮긴다."""
        near = min(captions, key=lambda c: min(abs(c.box[1] - f.box[3]), abs(f.box[1] - c.box[3])), default=None)
        return near is None or not any(near is c for c in wide)

    for item in [f for f in page.fixed if f.kind in ("table", "figure") and single(f)] + [p for p in page.paras if p not in page.flow]:
        target = flip(item.box)
        if isinstance(item, Para) and item.kind == "ref":       # 내어쓰기가 지켜지게 단째로 옮긴다
            side = [p.box for p in page.paras if p.kind == "ref" and (p.box[0] + p.box[2] < axis) == (item.box[0] + item.box[2] < axis)]
            shift = axis - min(b[0] for b in side) - max(b[2] for b in side)
            target = (item.box[0] + shift, item.box[1], item.box[2] + shift, item.box[3])
        if abs(target[0] - item.box[0]) > 12 and not (isinstance(item, Para) and item.kind in ("author", "title", "cell")):
            item.spot = target


def row_extent(row: Row, size: float) -> tuple[float, float]:
    up, down = size * ASCENT, size * DESCENT
    for p in row.pieces:
        if p.atom:
            k = p.atom_scale * size
            up = max(up, (p.atom.y - p.atom.box[1]) * k)
            down = max(down, (p.atom.box[3] - p.atom.y) * k)
    return up, down
