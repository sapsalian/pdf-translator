"""pdf-translator 논문.pdf --to ko"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

from . import fonts
from .extract import extract
from .languages import FONTS, LANGUAGES, language
from .layout import Composer
from .messages import say
from .pseudo import SAMPLES, pseudo
from .render import draw
from .translate import openai_ask, translate
from .units import make_units


def page_list(text: str | None) -> list[int] | None:
    if not text:
        return None
    out: list[int] = []
    for part in text.split(","):
        a, _, b = part.partition("-")
        out += range(int(a), int(b or a) + 1)
    return out


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="pdf-translator", description=say(
        "Translate a research paper PDF and keep its layout.", "논문 PDF를 원본의 모양을 지키며 번역합니다."))
    ap.add_argument("pdf", type=Path, nargs="?", help=say("the PDF to translate", "번역할 PDF"))
    ap.add_argument("--to", default="ko", metavar="LANG",
                    help=say("target language, %(default)s by default: ", "번역할 언어. 기본값 %(default)s: ") + " ".join(LANGUAGES))
    ap.add_argument("-o", "--out", type=Path, help=say("output file (default: NAME-LANG.pdf next to the original)", "저장할 파일. 기본값은 원본 옆의 이름-언어.pdf"))
    ap.add_argument("--pages", help=say("translate only these pages, e.g. 1-3,7", "이 쪽들만 번역합니다. 예: 1-3,7"))
    ap.add_argument("--model", default="gpt-6.1-terra", help=say(
        "OpenAI model (default: %(default)s). gpt-6-luna costs about a tenth", "기본값 %(default)s. 비용을 10분의 1로 줄이려면 gpt-6-luna"))
    ap.add_argument("--effort", choices=("none", "low", "medium", "high"), help=say(
        "reasoning effort (default: the lowest the model allows)", "모델의 추론 강도. 기본값은 그 모델의 가장 낮은 값"))
    ap.add_argument("--translations", type=Path, help=say(
        "use the translations in this JSON file (paragraph id to text) instead of the API", "API 대신 쓸 번역 JSON(문단 번호 → 번역문)"))
    ap.add_argument("--export", type=Path, help=say("save the text to translate as JSON and stop", "번역할 원문을 JSON으로 저장하고 끝냅니다"))
    ap.add_argument("--pseudo", action="store_true", help=say("test the layout with filler text, without the API", "API 없이 가짜 번역문으로 조판만 시험합니다"))
    ap.add_argument("--install-fonts", metavar="LANG", help=say(
        "download the fonts for this language from Google Fonts and stop; all for every language",
        "그 언어에 필요한 글꼴을 Google Fonts에서 받아 두고 끝냅니다. all은 모든 언어"))
    a = ap.parse_args(argv)
    if a.install_fonts:
        try:
            names = fonts.install(list(LANGUAGES.values()) if a.install_fonts == "all" else [language(a.install_fonts)])
        except (ValueError, OSError) as e:
            print(say(f"Could not install the fonts: {e}", f"글꼴을 설치하지 못했습니다: {e}"), file=sys.stderr)
            return 1
        print(say(f"Installed {len(names)} font families in {FONTS}.", f"글꼴 {len(names)}종을 {FONTS}에 설치했습니다.") if names else
              say("The fonts you need are already installed.", "필요한 글꼴이 이미 있습니다."))
        return 0
    try:
        lang = language(a.to)
    except ValueError as e:
        ap.error(str(e))
    if not a.pdf:
        ap.error(say("give the PDF to translate", "번역할 PDF를 지정하세요"))
    if not a.pdf.exists():
        ap.error(say(f"file not found: {a.pdf}", f"파일이 없습니다: {a.pdf}"))
    if not a.export and not fonts.usable(lang):
        command = f"python -m pdf_translator --install-fonts {lang.code}"
        print(say(f"No {lang.name} font found. Install one first: {command}", f"{lang.name} 글꼴이 없습니다. 먼저 설치하세요: {command}"), file=sys.stderr)
        return 1

    doc = extract(str(a.pdf), page_list(a.pages))
    units = make_units(doc)
    if not units:
        print(say("No text to translate was found. Scanned PDFs are not supported yet.", "번역할 글자를 찾지 못했습니다. 스캔한 PDF는 아직 지원하지 않습니다."), file=sys.stderr)
        return 1
    if a.export:
        a.export.write_text(json.dumps({u.id: u.text for u in units}, ensure_ascii=False, indent=1), encoding="utf-8")
        print(say(f"Saved {len(units)} paragraphs to {a.export}.", f"원문 {len(units)}개를 {a.export}에 저장했습니다."))
        return 0

    out = a.out or a.pdf.with_name(f"{a.pdf.stem}-{lang.code}.pdf")
    failed: list[str] = []
    if a.pseudo:
        if lang.code not in SAMPLES:
            ap.error(say("--pseudo works with: ", "--pseudo를 쓸 수 있는 언어: ") + " ".join(SAMPLES))
        texts = {u.id: pseudo(u.text, lang.code) for u in units}
    elif a.translations:
        texts = json.loads(a.translations.read_text(encoding="utf-8"))
        failed = [u.id for u in units if u.id not in texts and u.kind != "cell"]
    else:
        if not os.environ.get("OPENAI_API_KEY"):
            print(say("The environment variable OPENAI_API_KEY is not set. Set your key, or test the layout first with --pseudo.",
                      "환경 변수 OPENAI_API_KEY가 없습니다. 키를 설정하거나, --pseudo로 조판만 먼저 시험해 보세요."), file=sys.stderr)
            return 1
        usage = Counter()
        texts, failed = translate(units, lang, openai_ask(a.model, usage, a.effort), out.with_suffix(".json"))

        if usage:
            print(say(f"API requests: {usage['calls']}, tokens in: {usage['in']:,}, out: {usage['out']:,}",
                      f"API 요청 {usage['calls']}번, 토큰 입력 {usage['in']:,} 출력 {usage['out']:,}"))

    composer = Composer(doc, units, texts, lang)
    layouts = composer.compose()
    draw(doc, layouts, lang, str(out))
    size, warning = f"{composer.common * lang.scale:.0%}", say("Warning", "주의")
    print(out)
    print(say(f"Pages: {len(layouts)}, body text at {size} of the original size", f"본문 크기 {size}, {len(layouts)}쪽"))
    for l in layouts:
        if l.overflow:
            ids = ", ".join(l.overflow[:3])
            print(f"{warning}: " + say(f"some text did not fit on page {l.page.number} ({ids})", f"{l.page.number}쪽에 다 들어가지 않은 글이 있습니다 ({ids})"))
    if fonts.advice(lang):
        print(f"{warning}: {fonts.advice(lang)}")
    if failed:
        ids = ", ".join(failed[:8])
        print(f"{warning}: " + say(f"paragraphs left in the original language because they could not be translated: {len(failed)} ({ids})",
                                  f"번역하지 못해 원문으로 남긴 문단 {len(failed)}개: {ids}"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
