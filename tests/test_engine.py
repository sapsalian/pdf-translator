import json
import re

import pymupdf
import pytest

from dataclasses import replace
from pathlib import Path

from pdf_translator.check import collisions, glyphs
from pdf_translator.cli import main
from pdf_translator.extract import extract, reading_order
from pdf_translator.languages import LANGUAGES, language
from pdf_translator.messages import korean
from pdf_translator.pipeline import build
from pdf_translator.pseudo import SAMPLES, pseudo
from pdf_translator.translate import POLITE, acceptable, translate
from pdf_translator.typeset import Fonts, Shaped, parse
from pdf_translator.layout import Composer
from pdf_translator.model import Char, Line, Style
from pdf_translator.render import draw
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


def test_references_urls_and_sample_sentences_are_left_alone(tmp_path):
    from pdf_translator.model import Para, Style as S
    from pdf_translator.units import needs_translation

    def para(kind, text):
        return Para("x", 1, kind, [], (0, 0, 1, 1), 10, S(), text=text)
    assert not needs_translation(para("footnote", "{{1}}2{{/1}}{{2}}https://huggingface.co/CarperAI/model_sft{{/2}}"))
    assert not needs_translation(para("cell", "It is hot and windy."))
    assert needs_translation(para("cell", "Number of heads"))
    assert needs_translation(para("body", "It is hot and windy."))


def test_name_grid_stays_in_place(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox((60, 60, 540, 200), LEFT, fontname="tiro", fontsize=10)
    for i in range(12):
        page.insert_text((66 + i % 4 * 115, 220 + i // 4 * 12), f"{i + 1}. Person Name", fontname="tiro", fontsize=10)
    path = tmp_path / "grid.pdf"
    doc.save(path)
    kinds = [p.kind for p in extract(str(path), [1]).pages[0].paras]
    assert kinds.count("cell") == 12


def test_appendix_after_references_is_translated(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    y = 80
    for text in (LEFT, "REFERENCES", "Ada Lovelace. Notes on the engine. Journal of Machines, 1843.", "10 APPENDIX", RIGHT):
        page.insert_textbox((60, y, 540, y + 100), text, fontname="tiro", fontsize=10)
        y += 110
    path = tmp_path / "appendix.pdf"
    doc.save(path)
    text = text_of(make_units(extract(str(path))))
    assert "right column" in text and "APPENDIX" in text and "Lovelace" not in text


def test_smaller_inline_code_stays_in_its_sentence(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox((60, 60, 540, 160), LEFT, fontname="tiro", fontsize=11)
    page.insert_text((60, 200), "Suming that the unlabeled sentence is", fontname="tiro", fontsize=11)
    page.insert_text((60 + pymupdf.get_text_length("Suming that the unlabeled sentence is", "tiro", 11) + 7.5, 200), "my dog is", fontname="cour", fontsize=9)
    page.insert_text((60, 213), "hairy", fontname="cour", fontsize=9)
    page.insert_text((88, 213), ", we mask the fourth token of it.", fontname="tiro", fontsize=11)
    path = tmp_path / "code.pdf"
    doc.save(path)
    text = re.sub(r"\{\{/?\d+\}\}", "", text_of(make_units(extract(str(path)))))
    assert "sentence is my dog is hairy, we mask" in text


def test_references_follow_their_column_when_mirrored(tmp_path):
    doc = pymupdf.open()
    first = doc.new_page()
    first.insert_textbox((60, 80, 540, 200), LEFT, fontname="tiro", fontsize=10)
    first.insert_text((60, 230), "References", fontname="tibo", fontsize=12)
    first.insert_textbox((60, 250, 540, 290), "Ada Lovelace. Notes on the engine. Journal of Machines, 1843.", fontname="tiro", fontsize=10)
    page = doc.new_page()
    page.insert_textbox((60, 80, 290, 300), "Alan Turing. On computable numbers. Proceedings of the Society, 1936. " * 5, fontname="tiro", fontsize=10)
    page.insert_text((60, 420), "A Appendix", fontname="tibo", fontsize=12)
    page.insert_textbox((60, 440, 290, 600), LEFT, fontname="tiro", fontsize=10)
    page.insert_textbox((310, 80, 540, 600), RIGHT, fontname="tiro", fontsize=10)
    path, out = tmp_path / "refs.pdf", tmp_path / "refs.ar.pdf"
    doc.save(path)
    d = extract(str(path))
    units = make_units(d)
    lang = language("ar")
    draw(d, Composer(d, units, {u.id: "نص عربي قصير للاختبار" for u in units}, lang).compose(), lang, str(out))
    made = pymupdf.open(out)
    spots = made[1].search_for("Alan Turing")
    assert spots and all(r.x0 > 300 for r in spots)


def test_scale_of_large_numbers():
    from pdf_translator.translate import amounts, spell, wrong_scale
    assert amounts("7/13B models, 1.3 million rows and GPT-4 Base") == {"7B": 7 * 10**9, "13B": 13 * 10**9, "1.3 million": 1300000}
    assert spell(33 * 10**9, "ko") == "330억" and spell(120 * 10**6, "ja") == "1億 2,000万"
    for source, answer, wrong in (("33B parameters", "33억 파라미터", True), ("33B parameters", "330억 파라미터", False),
                                  ("120M rows", "1억 2천만 행", False), ("80M rows", "8백만 행", True), ("100,000 rows", "10만 행", False)):
        assert wrong_scale(source, answer, "ko") == wrong
    assert not wrong_scale("33B parameters", "33 Milliarden Parameter", "de")


def test_wrong_scale_and_broken_tags_are_asked_again():
    from pdf_translator.units import Unit
    units = [Unit("a", "body", [], "Mistral 7B has 7.3 billion parameters.", {}, {}), Unit("b", "body", [], "The {{1}}most{{/1}} important point.", {}, {})]
    answers = {"a": ["Mistral 7B의 매개변수는 7.3억 개이다.", "Mistral 70억의 매개변수는 73억 개이다.", "Mistral 7B의 매개변수는 73억 개이다."], "b": ["가장 중요한 점이다.", "{{1}}가장{{/1}} 중요한 점이다."]}
    prompts = []

    def ask(prompt, batch):
        prompts.append(prompt)
        return {k: answers[k].pop(0) for k in batch}
    done, failed = translate(units, language("ko"), ask, workers=1)
    assert done["a"] == "Mistral 7B의 매개변수는 73억 개이다." and done["b"] == "{{1}}가장{{/1}} 중요한 점이다." and not failed
    assert "7.3 billion = 73억" in prompts[0]
    assert any("rejected for its tags" in p for p in prompts[1:])


def test_merged_styling_is_better_than_leaving_the_source():
    from pdf_translator.translate import usable
    from pdf_translator.units import Unit
    source = "{{1}}Best{{/1}} of {{1}}all{{/1}} is {{m1}}."
    assert usable(source, "{{1}}모두 중 최고{{/1}}는 {{m1}}이다.")
    assert not usable(source, "{{1}}모두 중 최고{{/1}}이다.")            # 수식이 빠짐
    assert not usable(source, "{{1}}모두 중 최고는 {{m1}}이다.")         # 짝이 없음
    unit = Unit("a", "body", [], source, {}, {})
    done, failed = translate([unit], language("ko"), lambda p, b: {k: "{{1}}모두 중 최고{{/1}}는 {{m1}}이다." for k in b})
    assert done["a"].startswith("{{1}}모두") and not failed


def test_lost_bracket_is_noticed():
    from pdf_translator.translate import unbalanced
    assert unbalanced("using PPO [{{1}}39{{/1}}].", "PPO [{{1}}39{{/1}}를 사용한다.")
    assert not unbalanced("using PPO [{{1}}39{{/1}}].", "PPO [{{1}}39{{/1}}]를 사용한다.")
    assert not unbalanced("a) first", "a) 첫째")


def test_bundled_fonts_are_found():
    from pdf_translator.languages import ASSETS, LATIN_SANS, SYMBOLS, locate
    for name in SYMBOLS + ("NotoSansKR-Bold.ttf",) + sum(LATIN_SANS.values(), ()):
        assert locate(name) and ASSETS in Path(locate(name)).parents


def test_fonts_are_installed_from_verified_files(tmp_path, monkeypatch):
    import hashlib
    from pdf_translator import fonts, languages as L
    data = Path(L.locate("NotoSansSymbols2-Regular.ttf")).read_bytes()
    sha = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    monkeypatch.setattr(L, "FONTS", tmp_path / "fonts")
    monkeypatch.setattr(L, "SYSTEM", [])                     # 글꼴이 하나도 깔리지 않은 컴퓨터
    monkeypatch.setattr(fonts, "FIXED", {k: ("a b.ttf", len(data), sha) for k in fonts.FIXED})
    monkeypatch.setattr(fonts, "VARIABLE", {})
    L.locate.cache_clear()
    try:
        german, hindi = language("de"), language("hi")
        assert fonts.usable(german) and fonts.advice(german) and not fonts.usable(hindi)
        assert main(["--install-fonts", "xx"]) == 1
        quiet = dict(say=lambda _: None)
        with pytest.raises(ValueError):
            fonts.install([german], fetch=lambda url: data[:-1] + b"x", **quiet)
        assert not (tmp_path / "fonts").exists()
        monkeypatch.setattr(fonts, "wanted", lambda lang, real=fonts.wanted: [n for n in real(lang) if n in fonts.FIXED])
        urls = []
        assert len(fonts.install([german], fetch=lambda url: urls.append(url) or data, **quiet)) == 4
        assert urls[0].endswith("/ofl/a%20b.ttf") and fonts.advice(german) is None
        assert fonts.install([german], fetch=None, **quiet) == []
    finally:
        monkeypatch.undo()
        L.locate.cache_clear()


def test_text_gives_way_to_a_longer_caption(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    words, y = (LEFT + RIGHT + LEFT).split(), 100
    while words:
        right, line = (380 if y < 236 else 540), []
        wide = lambda ws: sum(pymupdf.get_text_length(w, "tiro", 10) for w in ws)
        while words and wide(line + words[:1]) + 2.5 * len(line) < right - 60:
            line.append(words.pop(0))
        x, gap = 60, (right - 60 - wide(line)) / max(1, len(line) - 1) if words else 2.5
        for w in line:                      # 논문처럼 양쪽 끝을 맞춘다
            page.insert_text((x, y), w, fontname="tiro", fontsize=10)
            x += wide([w]) + gap
        y += 12
    for ry in (92, 106, 206):
        page.draw_line((400, ry), (540, ry), width=0.8)
    for i in range(8):
        page.insert_text((410, 102 + i * 13.5), f"Model {i}", fontname="tiro", fontsize=9)
        page.insert_text((500, 102 + i * 13.5), f"{i * 7}.{i}", fontname="tiro", fontsize=9)
    page.insert_text((400, 224), "Table 1: Model architecture.", fontname="tiro", fontsize=9)
    src, out = tmp_path / "c.pdf", tmp_path / "o.pdf"
    doc.save(src)
    units = make_units(extract(str(src)))
    caption = next(u for u in units if u.kind == "caption")
    texts = {u.id: pseudo(u.text, "de") for u in units}
    texts[caption.id] = "Tabelle 1: Eine deutlich längere Beschreibung der gesamten Architektur des Modells mit allen Schichten, Parametern und Einstellungen."
    build(str(src), texts, "de", str(out))
    spans = [x for b in pymupdf.open(out)[0].get_text("dict")["blocks"] for l in b.get("lines", []) for x in l["spans"]
             if x["text"].strip() and x["bbox"][1] > 208 and x["bbox"][2] > 402]
    small = next(x["size"] for x in spans if "Tabelle" in x["text"])       # 캡션은 본문보다 글자가 작다
    ours = [x["bbox"] for x in spans if abs(x["size"] - small) < 0.1]
    under = [x["bbox"] for x in spans if x["size"] > small + 0.3]
    assert len({round(b[1]) for b in ours}) > 2 and min(b[1] for b in under) > max(b[3] for b in ours) - 3


def test_brackets_stay_together_in_right_to_left_text():
    from pdf_translator.typeset import levels
    text = "خادم vLLM [17] و"
    found = dict(zip(text, levels(text, True)))
    assert found["["] == found["]"] == found["v"] == found["7"]
    text = "العنوان (vLLM) هنا"
    found = dict(zip(text, levels(text, True)))
    assert found["("] == found[")"] == 1 and found["v"] == 2


@pytest.mark.parametrize("code", sorted(LANGUAGES))
def test_every_language_has_its_letters(code):
    letters = {"ko": "한국어", "ja": "日本語かなカナ", "zh": "简体汉语查值", "zh-TW": "繁體漢語查值它", "vi": "ạếữđ", "tr": "ğışİ", "pl": "łąężź",
               "ru": "жщыё", "uk": "їєґі", "el": "άέήώ", "ar": "العربية", "fa": "پچژگ", "he": "עברית", "hi": "हिन्दी", "th": "ภาษาไทย"}
    for serif in (True, False):
        assert not Fonts(language(code), serif).missing(letters.get(code, "éüñçãøß"))


@pytest.mark.parametrize("code,text", [("tr", "fikir"), ("de", "Auffassung"), ("ko", "한다."), ("he", "תקציר"), ("ar", "الانتباه"), ("hi", "प्रस्तुत"), ("th", "ที่นี่")])
def test_letters_can_be_copied(tmp_path, code, text):
    lang = language(code)
    font = Fonts(lang, True).pick(text[0], Style())
    found = [g[4] for g in font.shape(text, lang.rtl, code)[0]]
    assert "".join(reversed(found) if lang.rtl else found) == text


def test_spaces_and_hyphens_are_copied_as_typed(paper, tmp_path):
    out = tmp_path / "o.pdf"
    texts = {u.id: "well-known words " * 20 for u in make_units(extract(str(paper)))}
    build(str(paper), texts, "de", str(out))
    text = pymupdf.open(out)[0].get_text()
    assert "well-known words" in text and "\u00ad" not in text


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


def test_answers_attached_to_the_wrong_paragraph_are_asked_again():
    from pdf_translator.units import Unit
    texts = {"a": "Table 9: GPT-4 chooses GT over DPO.", "b": "Table 10: GPT-4 is wrong here.", "c": "It has 13 million rows."}
    units = [Unit(k, "body", [], t, {}, {}) for k, t in texts.items()]
    right = {"a": "표 9: GPT-4는 GT를 고른다.", "b": "표 10: 여기서 GPT-4는 틀렸다.", "c": "행이 1,300만 개이다."}
    calls = []

    def ask(prompt, batch):
        calls.append(sorted(batch))
        return {k: (right[k] if len(batch) == 1 else "대공황은 여러 나라를 위기로 몰았다.") for k in batch}
    done, failed = translate(units, language("ko"), ask, workers=1)
    assert done["a"] == right["a"] and done["b"] == right["b"] and done["c"] == right["c"] and not failed
    assert calls.count(["c"]) == 1          # 정당한 숫자 변환은 되풀이해 묻지 않는다


def test_finished_batches_survive_an_interruption(paper, tmp_path):
    units = make_units(extract(paper))
    long = [replace(u, text=u.text + " word" * 1200) for u in units if u.kind != "cell"][:3]        # 문단마다 한 묶음이 되게 한다
    cache, asked = tmp_path / "c.json", []

    def stops(prompt, batch):
        asked.append(batch)
        if len(asked) > 1:
            raise KeyboardInterrupt
        return {k: "번역 " + v for k, v in batch.items()}
    with pytest.raises(KeyboardInterrupt):
        translate(long, language("ko"), lambda p, b: {} if "text" in b else stops(p, b), cache, workers=1)
    assert list(asked[0])[0] in json.loads(cache.read_text(encoding="utf-8"))


def test_cache_avoids_asking_again(paper, tmp_path):
    units = make_units(extract(str(paper)))
    cache = tmp_path / "c.json"
    translate(units, language("ko"), lambda p, b: {k: "번역 " + v for k, v in b.items()}, cache)

    def never(prompt, batch):
        raise AssertionError("다시 요청하면 안 된다")
    assert translate(units, language("ko"), never, cache)[1] == []
    units[0].text = "A different paragraph now has this number."
    done, _ = translate(units, language("ko"), lambda p, b: {k: "새 번역" for k in b}, cache)
    assert done[units[0].id] == "새 번역"


def test_all_languages_find_a_font():
    for code in LANGUAGES:
        assert Fonts(language(code), True).pick("A", Style())


def test_terms_and_tone_are_kept_consistent(tmp_path):
    doc = pymupdf.open()
    for text in (LEFT, RIGHT):
        for _ in range(4):
            page = doc.new_page()
            page.insert_textbox((60, 100, 290, 500), text, fontname="tiro", fontsize=10)
    path = tmp_path / "long.pdf"
    doc.save(path)
    units, prompts = make_units(extract(str(path))), []

    def ask(prompt, batch):
        if "text" in batch:
            return {"left column": "왼쪽 단", "never seen": "없음"}
        prompts.append(prompt)
        polite = len(prompts) == 1
        return {k: v + (" 설명합니다." if polite else " 설명한다.") for k, v in batch.items()}

    done, failed = translate(units, language("ko"), ask, workers=1)
    assert not failed and done["_glossary"] == "left column = 왼쪽 단"
    assert "left column = 왼쪽 단" in prompts[0]
    assert not any("합니다" in done[u.id] for u in units)


def test_polite_endings_are_told_apart():
    assert all(POLITE["ko"].search(t) for t in ("제안합니다.", "모델입니다", "감사드립니다."))
    assert not any(POLITE["ko"].search(t) for t in ("사실이 아니다.", "의미를 지니다", "제안한다."))


def test_missing_key_is_explained(paper, monkeypatch, capsys):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert main([str(paper), "--to", "ko"]) == 1
    assert "OPENAI_API_KEY" in capsys.readouterr().err


@pytest.mark.parametrize("ui", ["en", "ko"])
def test_messages_follow_the_users_language(paper, tmp_path, monkeypatch, capsys, ui):
    monkeypatch.setenv("PDF_TRANSLATOR_UI", ui)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    blank = pymupdf.open()
    blank.new_page()
    pdf, some = str(paper), tmp_path / "some.json"
    some.write_text("{}", encoding="utf-8")
    for args in (["--help"], [], ["none.pdf"], [pdf, "--to", "xx"], [pdf, "--to", "fr", "--pseudo"], [pdf, "--to", "de"], [saved(blank, tmp_path)],
                 [pdf, "--export", str(tmp_path / "e.json")], [pdf, "--to", "de", "--pseudo"], [pdf, "--to", "de", "--translations", str(some)]):
        try:
            main(args)
        except SystemExit:
            pass
        said = "".join(capsys.readouterr()).replace(str(tmp_path), "")
        assert bool(re.search("[가-힣]", said)) == (ui == "ko"), (args, said)


def test_scanned_pdf_is_explained(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PDF_TRANSLATOR_UI", "en")
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 60, 80), False))
    assert main([saved(doc, tmp_path), "--to", "ko"]) == 1
    assert "Scanned PDFs are not supported" in capsys.readouterr().err


def test_message_language_comes_from_the_system(monkeypatch):
    for name in ("PDF_TRANSLATOR_UI", "LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LANG", "ko_KR.UTF-8")
    assert korean()
    monkeypatch.setenv("LC_ALL", "en_US.UTF-8")
    assert not korean()
    monkeypatch.setenv("PDF_TRANSLATOR_UI", "ko")
    assert korean()


def saved(doc, tmp_path):
    path = tmp_path / "made.pdf"
    doc.save(path)
    return str(path)


def column(page, x, top, lines, size=10):
    for i, line in enumerate(lines):
        page.insert_text((x, top + i * size * 1.2), line, fontname="tiro", fontsize=size)


def test_columns_with_a_narrow_gap_stay_apart(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    left = ["left words fill the whole width of this first column", "and left words keep on going down until the end of it"] * 9
    wide = max(pymupdf.get_text_length(l, "tiro", 10) for l in left)
    column(page, 60, 100, left)
    column(page, 60 + wide + 11, 100, ["right words fill the whole width of the other column", "and right words keep on going down to the very end"] * 9)
    text = text_of(make_units(extract(saved(doc, tmp_path))))
    assert text.rindex("left") < text.index("right")


def test_lines_of_header_and_footer_do_not_make_a_table(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    column(page, 200, 100, ["This text sits between the line under the header and the line drawn over the footer"] * 28, 10)
    for y in (60, 760):
        page.draw_line((40, y), (570, y), width=0.5)
    result = extract(saved(doc, tmp_path)).pages[0]
    assert not [f for f in result.fixed if f.kind == "table"] and {p.kind for p in result.paras} == {"body"}


def test_numbers_along_a_plot_belong_to_it(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    column(page, 60, 80, ["A paragraph of plain text comes before the plot and sets the usual size of letters."] * 5)
    page.draw_rect((150, 200, 400, 350), width=0.5)
    page.draw_polyline([(150 + i * 10, 340 - i * i * 0.2) for i in range(25)], width=1)
    for i in range(4):
        page.insert_text((122, 210 + i * 40), f"{-100 - i * 20}", fontname="tiro", fontsize=10)
        page.insert_text((180 + i * 60, 363), f"{i * 20}", fontname="tiro", fontsize=10)
    result = extract(saved(doc, tmp_path)).pages[0]
    figure = next(f.box for f in result.fixed if f.kind == "figure")
    assert figure[0] < 124 and figure[3] > 360
    assert not any(re.search(r"\d", p.text) for p in result.paras)


def test_wrapped_cells_are_one_text_but_listed_items_are_not(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    for y in (90, 106, 146, 200):
        page.draw_line((60, y), (400, y), width=0.6)
    column(page, 64, 102, ["Group"])
    column(page, 200, 102, ["Status"])
    column(page, 64, 117, ["Highest completed level", "of education"], 9)
    column(page, 200, 117, ["162 finished high school and", "33 finished some university"], 9)
    for i, name in enumerate(("dim", "n layers", "window size", "vocab size")):
        page.insert_text((64, 157 + i * 11), name, fontname="tiro", fontsize=9)
        page.insert_text((200, 157 + i * 11), str(i * 32), fontname="tiro", fontsize=9)
    cells = [p.text for p in extract(saved(doc, tmp_path)).pages[0].paras if p.kind == "cell"]
    assert "Highest completed level of education" in cells and "162 finished high school and 33 finished some university" in cells
    assert {"dim", "n layers", "window size", "vocab size"} <= set(cells)


def test_nothing_beside_a_wide_line_is_dropped():
    def line(x0, y0, x1, y1, text):
        chars = [Char(c, (x0, y0, x1, y1), x0, y1, 10, "Times", Style()) for c in text]
        return Line(chars, (x0, y0, x1, y1), y1, 10)
    columns = [line(x, 100 + i * 12, x + 230, 110 + i * 12, "body") for x in (50, 310) for i in range(20)]
    wide, tail = line(60, 400, 330, 440, "wide"), line(450, 402, 540, 430, "tail")
    order = [i for _, i in reading_order([*columns, wide, tail], 600)]
    assert len(order) == 42 and any(i is tail for i in order)


BODY = "Plain sentences of the article keep going from the left edge to the right edge here"


def test_rules_repeated_on_every_page_are_not_a_table(tmp_path):
    doc = pymupdf.open()
    for _ in range(4):
        page = doc.new_page()
        column(page, 200, 90, [BODY] * 6)
        column(page, 200, 200, ["Name          Score", "first          12", "second         34"], 9)
        for y in (50, 190, 206, 230, 780):
            page.draw_line((40 if y in (50, 780) else 200, y), (560, y), width=0.5)
        column(page, 200, 300, [BODY] * 30)
    for page in extract(saved(doc, tmp_path)).pages:
        tables = [f.box for f in page.fixed if f.kind == "table"]
        assert len(tables) == 1 and 180 < tables[0][1] and tables[0][3] < 240
        assert sum("Plain sentences" in p.text and p.kind == "body" for p in page.paras) >= 2


def test_small_notes_beside_the_text_are_read_apart(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    column(page, 190, 80, [BODY] * 40)
    column(page, 36, 80, ["Funding: this work was paid for", "by a public research agency and", "by nobody else at all."], 7.5)
    paras = extract(saved(doc, tmp_path)).pages[0].paras
    note = next(p for p in paras if "Funding" in p.text)
    assert "nobody else" in note.text and "Plain" not in note.text
    assert not any("agency" in p.text for p in paras if p is not note)


def test_plot_lines_hidden_by_a_clip_do_not_cover_the_next_column(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    left, right = ["The first column has lines of this very length"] * 20, ["The other column has text of this same length"] * 50
    column(page, 60, 300, left)
    column(page, 310, 80, right)
    page.draw_polyline([(70 + i * 12, 240 - i * i * 0.2) for i in range(28)], width=1)      # 옆 단까지 뻗은 곡선
    result = extract(saved(doc, tmp_path)).pages[0]
    assert all(f.box[2] < 312 for f in result.fixed if f.kind == "figure")
    assert sum(p.text.count("other column") for p in result.paras) == 50
