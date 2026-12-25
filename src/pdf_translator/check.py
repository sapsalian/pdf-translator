"""결과 PDF를 원본과 맞대어 자동으로 검사한다. 어떤 방법으로 만든 PDF든 같은 기준으로 잴 수 있다."""
from __future__ import annotations

import re
from collections import Counter, defaultdict

import pymupdf

from .extract import MATH_FONT, font_name
from .model import Box, overlap


def glyphs(page: pymupdf.Page) -> list[tuple[str, Box, float]]:
    out = []
    for b in page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE)["blocks"]:
        for l in b.get("lines", []):
            for s in l["spans"]:
                for c in s["chars"]:
                    if c["c"].strip() and c["c"] not in "\u200b\u200c\u200d":
                        x0, y0, x1, y1 = c["bbox"]
                        mid, h = c["origin"][1] - s["size"] * 0.3, s["size"] * 0.3
                        flat = abs(l["dir"][1]) < 0.01
                        out.append((c["c"], (x0, mid - h, x1, mid + h) if flat else (x0, y0, x1, y1), s["size"]))
    return out


def collisions(chars) -> int:
    """다른 글자와 겹쳐 찍힌 글자 수."""
    grid = defaultdict(list)
    for i, (_, b, _) in enumerate(chars):
        for gx in range(int(b[0] // 20), int(b[2] // 20) + 1):
            for gy in range(int(b[1] // 20), int(b[3] // 20) + 1):
                grid[gx, gy].append(i)
    hit = set()
    for cell in grid.values():
        for n, i in enumerate(cell):
            for j in cell[n + 1:]:
                a, b = chars[i][1], chars[j][1]
                area = max(0, overlap(a[0], a[2], b[0], b[2])) * max(0, overlap(a[1], a[3], b[1], b[3]))
                small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
                if small > 0 and area > small * 0.4:
                    hit |= {i, j}
    return len(hit)


def numbers(text: str) -> Counter:
    return Counter(re.findall(r"\d+(?:[.,]\d+)*", text))


def broken_words(page: pymupdf.Page, words: set[str]) -> int:
    """줄 끝에서 잘린 낱말 수. 두 줄의 끝과 처음을 이어야만 번역문에 있는 낱말이 되면 잘린 것이다."""
    lines = [l for b in page.get_text("dict", flags=0)["blocks"] for l in b.get("lines", [])]
    texts = [("".join(s["text"] for s in l["spans"]), l["bbox"]) for l in lines]
    rows: list[list] = []
    for t, b in sorted(texts, key=lambda x: (round(x[1][0] > page.rect.width / 2), x[1][3])):
        if rows and abs(rows[-1][1][3] - b[3]) < 4 and b[0] >= rows[-1][1][0]:
            rows[-1][0] += t
        else:
            rows.append([t, b])
    count = 0
    for (a, _), (b, _) in zip(rows, rows[1:]):
        x, y = re.search(r"(\S+)\s*$", a), re.match(r"\s*(\S+)", b)
        if x and y and re.match(r"[\u0e00-\u0e7f\u3040-\u30ff\u4e00-\u9fff]", x[1][-1] + y[1][0]):
            continue                        # 띄어 쓰지 않는 글자는 어디서 줄을 바꿔도 된다
        if x and y and x[1] not in words and y[1] not in words and x[1] + y[1] in words:
            count += 1
    return count


def formulas(page: pymupdf.Page) -> Counter:
    """수식 글꼴로 찍힌 글자들. 옮기는 과정에서 기호가 빠졌는지 본다."""
    return Counter(c["c"] for b in page.get_text("rawdict", flags=0)["blocks"] for l in b["lines"] for s in l["spans"]
                   if MATH_FONT.match(font_name(s["font"])) for c in s["chars"] if c["c"].strip() and c["c"] not in ".,:;×")


def goals(page: pymupdf.Page) -> set:
    """링크가 가리키는 곳. 줄이 바뀌며 나뉜 링크는 하나로 센다."""
    return {l.get("uri") or l.get("nameddest") or l.get("name") or str(l.get("to")) for l in page.get_links()}


def measure(original: str, page_a: int, result: str, page_b: int, translations: list[str] = ()) -> dict:
    a, b = pymupdf.open(original)[page_a - 1], pymupdf.open(result)[page_b - 1]
    ga, gb = glyphs(a), glyphs(b)
    words = {w for t in translations for w in re.sub(r"\{\{/?m?\d+\}\}", "", t).split()}
    lost = numbers(a.get_text()) - numbers(b.get_text())
    where = [l["from"] for l in b.get_links()]
    return {
        "겹친 글자": collisions(gb),
        "원본의 겹친 글자": collisions(ga),
        "깨진 글자": max(0, sum(c == "\ufffd" for c, _, _ in gb) - sum(c == "\ufffd" for c, _, _ in ga)),
        "사라진 수식 글자": sum((formulas(a) - formulas(b)).values()),
        "되풀이된 수식 글자": sum((formulas(b) - formulas(a)).values()),
        "잘린 낱말": broken_words(b, words) if words else None,
        "사라진 수": sum(lost.values()),
        "링크가 가리키는 곳": f"{len(goals(b) & goals(a))}/{len(goals(a))}",
        "글자 위에 놓인 링크": sum(any(overlap(r.x0, r.x1, g[1][0], g[1][2]) > 0.5 and overlap(r.y0, r.y1, g[1][1], g[1][3]) > 1 for g in gb) for r in where),
        "쪽 밖 글자": sum(x[1][0] < -1 or x[1][2] > b.rect.width + 1 or x[1][3] > b.rect.height + 1 for x in gb),
    }
