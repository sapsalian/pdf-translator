"""번역 단위. 단이나 쪽이 바뀌며 끊긴 문단은 하나로 묶어 문장이 잘리지 않게 한다."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .model import Atom, Document, Para, Style
from .typeset import TAG

SKIP = {"author", "ref"}


@dataclass
class Unit:
    id: str
    kind: str
    paras: list[Para]
    text: str
    styles: dict[int, Style] = field(default_factory=dict)
    atoms: dict[int, Atom] = field(default_factory=dict)


def plain(markup: str) -> str:
    return TAG.sub("", markup)


def needs_translation(p: Para) -> bool:
    text = re.sub(r"(https?://|www\.)\S*(\s\S*[/.]\S*)*", " ", plain(p.text))
    if not re.search(r"[A-Za-z\u00c0-\uffff]{2,}", text):
        return False
    # 표 안의 온전한 문장이나 여러 줄로 이어지는 글은 대개 모델 출력이나 예문이라, 옮기면 표가 보여 주려는 차이가 사라진다.
    if p.kind == "cell" and (len(p.lines) > 1 or len(text) > 60):
        return len(text) < 250 and not re.search(r"[a-z][.?!][\"'”’]?(\s+[A-Z]|$)", text.strip())
    return not (p.kind == "cell" and re.search(r"\w[.?!][\"'”’]?$", text.strip()) and len(text.split()) >= 4)


def make_units(doc: Document) -> list[Unit]:
    units: list[Unit] = []
    owner: dict[str, Unit] = {}
    for page in doc.pages:
        for p in page.paras:
            if p.kind in SKIP or not needs_translation(p):
                continue
            if p.kind == "cell":          # 같은 말이 든 칸은 한 번만 옮긴다
                key = "cell:" + plain(p.text)
                if key in owner:
                    owner[key].paras.append(p)
                else:
                    owner[key] = Unit(key, "cell", [p], p.text, dict(p.styles), dict(p.atoms))
                    units.append(owner[key])
                continue
            if p.continues and p.continues in owner:
                unit = owner[p.continues]
                join(unit, p)
            else:
                unit = Unit(p.id, p.kind, [p], p.text, dict(p.styles), dict(p.atoms))
                units.append(unit)
            owner[p.id] = unit
    return units


def join(unit: Unit, p: Para) -> None:
    """뒤 문단의 태그 번호를 앞 문단에 맞춰 다시 매기며 이어 붙인다."""
    known = {s: n for n, s in unit.styles.items()}
    renumber: dict[int, int] = {}
    for n, s in p.styles.items():
        if s not in known:
            known[s] = max(unit.styles, default=0) + 1
            unit.styles[known[s]] = s
        renumber[n] = known[s]
    shift = max(unit.atoms, default=0)
    unit.atoms.update({n + shift: a for n, a in p.atoms.items()})
    text = TAG.sub(lambda m: "{{%s%s%d}}" % (m[1], m[2], int(m[3]) + shift if m[2] else renumber[int(m[3])]), p.text)
    if re.search(r"[A-Za-z]-$", unit.text) and re.match(r"[a-z]", text):
        unit.text = unit.text[:-1] + text
    else:
        unit.text += " " + text
    unit.paras.append(p)
