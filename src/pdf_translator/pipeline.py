"""추출 → 번역 → 배치 → 그리기."""
from __future__ import annotations

from .extract import extract
from .languages import language
from .layout import Composer
from .render import draw
from .units import make_units


def build(source: str, translations: dict[str, str], target: str, out: str, pages: list[int] | None = None):
    lang = language(target)
    doc = extract(source, pages)
    units = make_units(doc)
    composer = Composer(doc, units, translations, lang)
    layouts = composer.compose()
    draw(doc, layouts, lang, out)
    return doc, units, layouts, composer
