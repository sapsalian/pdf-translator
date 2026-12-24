import json
import re

import pymupdf
import pytest

from pdf_translator.check import collisions, glyphs
from pdf_translator.cli import main
from pdf_translator.extract import extract
from pdf_translator.languages import LANGUAGES, language
from pdf_translator.pseudo import SAMPLES, pseudo
from pdf_translator.translate import acceptable, translate
from pdf_translator.typeset import Fonts, Shaped, parse
from pdf_translator.model import Style
from pdf_translator.units import make_units

LEFT = "The left column comes first and explains how the method reads a page. " * 7
RIGHT = "Then the right column continues with experiments on several datasets. " * 7


@pytest.fixture
def paper(tmp_path):
    """두 단 본문. 오른쪽 단을 먼저 그려 PDF 안의 순서와 읽는 순서를 다르게 만든다."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox((310, 100, 540, 500), RIGHT, fontname="tiro", fontsize=10)
    page.insert_textbox((60, 100, 290, 500), LEFT, fontname="tiro", fontsize=10)
    page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(60, 100, 290, 112), "uri": "https://example.com"})
    path = tmp_path / "paper.pdf"
    doc.save(path)
    return path


def text_of(units):
    return " ".join(re.sub(r"\{\{.*?\}\}", "", u.text) for u in units)


def test_reads_left_column_before_right(paper):
    text = text_of(make_units(extract(str(paper))))
    assert text.index("left column") < text.index("right column")
    assert text.count("left column") == 7 and text.count("right column") == 7


@pytest.mark.parametrize("code", sorted(SAMPLES))
def test_every_script_fits_without_collisions(paper, tmp_path, code):
    out = tmp_path / f"{code}.pdf"
    assert main([str(paper), "--to", code, "--pseudo", "-o", str(out)]) == 0
    page = pymupdf.open(out)[0]
    assert collisions(glyphs(page)) <= 2
    assert "left column" not in page.get_text()
    assert [l["uri"] for l in page.get_links()][:1] == ["https://example.com"]


def test_text_beside_a_table_never_runs_into_it(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    words = (LEFT + RIGHT).split()
    y = 100
    while words:                            # 표 옆은 좁게, 표 아래는 넓게 흐르는 문단
        right, line = (320 if y < 215 else 540), ""
        while words and pymupdf.get_text_length(line + words[0], "tiro", 10) < right - 60:
            line += words.pop(0) + " "
        page.insert_text((60, y), line, fontname="tiro", fontsize=10)
        y += 12
    for ry in (92, 106, 206):
        page.draw_line((340, ry), (540, ry), width=0.8)
    for i in range(8):
        page.insert_text((350, 102 + i * 13.5), f"Model {i}", fontname="tiro", fontsize=9)
        page.insert_text((480, 102 + i * 13.5), f"{i * 7}.{i}", fontname="tiro", fontsize=9)
    src, out = tmp_path / "t.pdf", tmp_path / "o.pdf"
    doc.save(src)
    frames = extract(str(src)).pages[0].frames
    assert all(f[2] < 340 and f[3] < 215 for f in frames[:-1]) and frames[-1][2] > 500 and frames[-1][1] > 206
    for code in ("ru", "ko", "de", "th"):
        assert main([str(src), "--to", code, "--pseudo", "-o", str(out)]) == 0
        assert collisions(glyphs(pymupdf.open(out)[0])) <= 2, code


def rows(text, code, width=120):
    lang = language(code)
    rich = parse(text, Style(), {}, {})
    return [[p.text for p in r.pieces if not p.space] for r in Shaped(rich, Fonts(lang, True), 10).rows(lambda i: width, 10)]


def test_korean_never_breaks_inside_a_word():
    text = "기계 번역은 언어 간 번역을 자동으로 수행하는 컴퓨터 시스템을 사용하는 것을 말한다"
    assert {w for r in rows(text, "ko") for w in ["".join(r)]} and \
        "".join("".join(r) for r in rows(text, "ko")) == text.replace(" ", "")
    assert all(w in text.split() for r in rows(text, "ko") for w in r)


def test_japanese_line_never_starts_with_punctuation():
    lines = ["".join(r) for r in rows("本研究では、学習手法を提案する。実験の結果、有効性を確認した。" * 4, "ja", 97)]
    assert not any(l[0] in "、。）」" for l in lines)


def test_arabic_runs_right_to_left_but_numbers_do_not():
    line = rows("النتائج 2024 جيدة", "ar", 400)[0]
    assert line.index("جيدة") < line.index("2024") < line.index("النتائج")


def test_broken_tags_are_retried_then_reported(paper):
    units = make_units(extract(str(paper)))
    calls = []

    def ask(prompt, batch):
        calls.append(batch)
        return {k: ("번역 " + v if len(calls) > 1 else "{{9}}엉뚱한 태그{{/9}}") for k, v in batch.items()}

    done, failed = translate(units, language("ko"), ask)
    assert not failed and len(calls) > 1 and all(acceptable(u.text, done[u.id]) for u in units)
    done, failed = translate(units, language("ko"), lambda p, b: {})
    assert failed == [u.id for u in units]


def test_cache_avoids_asking_again(paper, tmp_path):
    units = make_units(extract(str(paper)))
    cache = tmp_path / "c.json"
    translate(units, language("ko"), lambda p, b: {k: "번역 " + v for k, v in b.items()}, cache)

    def never(prompt, batch):
        raise AssertionError("다시 요청하면 안 된다")
    assert translate(units, language("ko"), never, cache)[1] == []


def test_all_languages_find_a_font():
    for code in LANGUAGES:
        assert Fonts(language(code), True).pick("A", Style())


def test_missing_key_is_explained(paper, monkeypatch, capsys):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert main([str(paper), "--to", "ko"]) == 1
    assert "OPENAI_API_KEY" in capsys.readouterr().err
