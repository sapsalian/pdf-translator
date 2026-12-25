"""언어별 조판 규칙. 새 언어는 여기에 한 줄을 더하면 된다."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .messages import say

ASSETS = Path(__file__).resolve().parents[2] / "static"
FONTS = Path(os.environ.get("PDF_TRANSLATOR_FONTS") or Path.home() / ".pdf-translator" / "fonts")      # --install-fonts로 받은 것
SYSTEM = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts", Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path("/Library/Fonts"),
          Path("/System/Library/Fonts"), Path.home() / ".fonts", Path.home() / ".local/share/fonts", Path.home() / "Library/Fonts"]


@dataclass(frozen=True)
class Language:
    code: str
    name: str
    scale: float                     # 원문 글자 크기에 곱하는 기본 배율
    leading: tuple[float, float]     # 글자 크기에 대한 줄 간격의 최소·최대
    serif: tuple[str, ...] = ()
    serif_bold: tuple[str, ...] = ()
    sans: tuple[str, ...] = ()
    sans_bold: tuple[str, ...] = ()
    rtl: bool = False
    breaks: str = "word"             # word 띄어쓰기 / char 글자 사이 / thai 사전
    italic: bool = False             # 기울임꼴을 쓰는 문자인가
    indent_em: float | None = None   # 원문에 들여쓰기가 있을 때 쓰는 값


LATIN = dict(serif=("NotoSerif-Regular.ttf", "times.ttf", "Tinos-Regular.ttf", "LiberationSerif-Regular.ttf"),
             serif_bold=("NotoSerif-Bold.ttf", "timesbd.ttf", "Tinos-Bold.ttf", "LiberationSerif-Bold.ttf"),
             sans=("NotoSans-Regular.ttf",), sans_bold=("NotoSans-Bold.ttf",), italic=True)

LANGUAGES = {l.code: l for l in [
    Language("ko", "Korean", 0.92, (1.32, 1.62), ("NotoSerifKR-Regular.ttf", "batang.ttc"), ("NotoSerifKR-Bold.ttf",),
             ("NotoSansKR-Regular.ttf",), ("NotoSansKR-Bold.ttf",)),
    Language("ja", "Japanese", 0.90, (1.35, 1.70), ("NotoSerifJP-Regular.ttf", "yumin.ttf"), ("NotoSerifJP-Bold.ttf", "yumindb.ttf"),
             ("NotoSansJP-Regular.ttf", "YuGothR.ttc"), ("NotoSansJP-Bold.ttf", "YuGothB.ttc"), breaks="char", indent_em=1.0),
    Language("zh", "Simplified Chinese", 0.92, (1.35, 1.70), ("NotoSerifSC-Regular.ttf", "simsun.ttc"), ("NotoSerifSC-Bold.ttf",),
             ("NotoSansSC-Regular.ttf", "msyh.ttc"), ("NotoSansSC-Bold.ttf", "msyhbd.ttc"), breaks="char", indent_em=2.0),
    Language("zh-TW", "Traditional Chinese", 0.92, (1.35, 1.70), ("NotoSerifTC-Regular.ttf", "mingliu.ttc"), ("NotoSerifTC-Bold.ttf",),
             ("NotoSansTC-Regular.ttf", "msjh.ttc"), ("NotoSansTC-Bold.ttf", "msjhbd.ttc"), breaks="char", indent_em=2.0),
    Language("en", "English", 1.0, (1.10, 1.30), **LATIN),
    Language("de", "German", 0.98, (1.10, 1.30), **LATIN),
    Language("fr", "French", 0.98, (1.10, 1.30), **LATIN),
    Language("es", "Spanish", 0.98, (1.10, 1.30), **LATIN),
    Language("pt", "Portuguese", 0.98, (1.10, 1.30), **LATIN),
    Language("it", "Italian", 0.98, (1.10, 1.30), **LATIN),
    Language("pl", "Polish", 0.98, (1.10, 1.30), **LATIN),
    Language("tr", "Turkish", 0.98, (1.10, 1.30), **LATIN),
    Language("vi", "Vietnamese", 0.96, (1.18, 1.38), **LATIN),
    Language("ru", "Russian", 0.96, (1.12, 1.32), **LATIN),
    Language("uk", "Ukrainian", 0.96, (1.12, 1.32), **LATIN),
    Language("el", "Greek", 0.96, (1.12, 1.32), **LATIN),
    Language("ar", "Arabic", 1.05, (1.25, 1.60), ("NotoNaskhArabic-Regular.ttf", "times.ttf"), ("NotoNaskhArabic-Bold.ttf", "timesbd.ttf"),
             ("NotoSansArabic-Regular.ttf", "arial.ttf"), ("NotoSansArabic-Bold.ttf", "arialbd.ttf"), rtl=True),
    Language("fa", "Persian", 1.05, (1.25, 1.60), ("NotoNaskhArabic-Regular.ttf", "times.ttf"), ("NotoNaskhArabic-Bold.ttf", "timesbd.ttf"),
             ("NotoSansArabic-Regular.ttf", "arial.ttf"), ("NotoSansArabic-Bold.ttf", "arialbd.ttf"), rtl=True),
    Language("he", "Hebrew", 0.98, (1.15, 1.40), ("NotoSerifHebrew-Regular.ttf", "times.ttf"), ("NotoSerifHebrew-Bold.ttf", "timesbd.ttf"),
             ("NotoSansHebrew-Regular.ttf", "arial.ttf"), ("NotoSansHebrew-Bold.ttf", "arialbd.ttf"), rtl=True),
    Language("hi", "Hindi", 0.95, (1.35, 1.65), ("NotoSerifDevanagari-Regular.ttf", "Nirmala.ttc"), ("NotoSerifDevanagari-Bold.ttf",),
             ("NotoSansDevanagari-Regular.ttf", "Nirmala.ttc"), ("NotoSansDevanagari-Bold.ttf",)),
    Language("th", "Thai", 1.0, (1.35, 1.70), ("NotoSerifThai-Regular.ttf", "LeelawUI.ttf"), ("NotoSerifThai-Bold.ttf", "LeelaUIb.ttf"),
             ("NotoSansThai-Regular.ttf", "LeelawUI.ttf"), ("NotoSansThai-Bold.ttf", "LeelaUIb.ttf"), breaks="thai"),
]}

ALIASES = {"한국어": "ko", "일본어": "ja", "중국어": "zh", "영어": "en", "zh-cn": "zh", "zh-hans": "zh", "zh-hant": "zh-TW", "zh-tw": "zh-TW"}

LATIN_SERIF = {(0, 0): ("times.ttf", "Tinos-Regular.ttf", "LiberationSerif-Regular.ttf"), (1, 0): ("timesbd.ttf", "Tinos-Bold.ttf", "LiberationSerif-Bold.ttf"),
               (0, 1): ("timesi.ttf", "Tinos-Italic.ttf", "LiberationSerif-Italic.ttf"), (1, 1): ("timesbi.ttf", "Tinos-BoldItalic.ttf", "LiberationSerif-BoldItalic.ttf")}
LATIN_SANS = {(0, 0): ("NotoSans-Regular.ttf",), (1, 0): ("NotoSans-Bold.ttf",),
              (0, 1): ("NotoSans-Italic.ttf",), (1, 1): ("NotoSans-BoldItalic.ttf",)}
MONO = ("NotoSansMono-Regular.ttf", "consola.ttf", "cour.ttf", "LiberationMono-Regular.ttf")
SYMBOLS = ("NotoSansMath-Regular.ttf", "NotoSansSymbols-Regular.ttf", "NotoSansSymbols2-Regular.ttf", "NotoSansKR-Regular.ttf")


def language(code: str) -> Language:
    code = ALIASES.get(code, ALIASES.get(code.lower(), code))
    if code not in LANGUAGES:
        codes = ", ".join(LANGUAGES)
        raise ValueError(say(f"unsupported language: {code} (available: {codes})", f"지원하지 않는 언어입니다: {code} (가능: {codes})"))
    return LANGUAGES[code]


@lru_cache(None)
def locate(name: str) -> str | None:
    """프로젝트의 static 폴더, 받아 둔 글꼴, 시스템 글꼴 순서로 찾는다."""
    for root in [ASSETS, FONTS] + SYSTEM:
        if not root.is_dir():
            continue
        direct = root / name
        if direct.is_file():
            return str(direct)
        found = next(root.rglob(name), None) if root is ASSETS or root.name != "Fonts" else None
        if found:
            return str(found)
    return None


def first_font(names) -> str | None:
    return next((p for p in map(locate, names) if p), None)
