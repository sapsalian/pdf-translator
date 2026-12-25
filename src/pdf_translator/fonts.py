"""컴퓨터에 없는 글꼴을 Google Fonts에서 받아 둔다. 모두 SIL Open Font License로 공개된 글꼴이다."""
from __future__ import annotations

import hashlib
import io
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from . import languages as L
from .messages import say as message

COMMIT = "ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9"          # 누가 언제 받아도 같은 파일이 되도록 고정한다
SOURCE = f"https://raw.githubusercontent.com/google/fonts/{COMMIT}/ofl/"

# 이름: (경로, 크기, git blob 해시). 가변 글꼴 하나에서 Regular와 Bold를 만든다.
VARIABLE = {
    "NotoSerifKR": ("notoserifkr/NotoSerifKR[wght].ttf", 23795420, "cc85b383766708c9291f72baeeab05760774f492"),
    "NotoSerifJP": ("notoserifjp/NotoSerifJP[wght].ttf", 13574352, "bd98d809e02880e32f20f1f2a91ef97854f52f57"),
    "NotoSerifSC": ("notoserifsc/NotoSerifSC[wght].ttf", 25125512, "eab063faf229160a52d3760f5555150e4eb9e5bf"),
    "NotoSerifTC": ("notoseriftc/NotoSerifTC[wght].ttf", 16851596, "f27659681d4141ddc96fe29cccf77e23a3d3b639"),
    "NotoSansJP": ("notosansjp/NotoSansJP[wght].ttf", 9589900, "cdd8f083c1f5928ff3361f8cda4d3fc9462cbe89"),
    "NotoSansSC": ("notosanssc/NotoSansSC[wght].ttf", 17772300, "fb0637bafbcd804fe32152370a1225990745b4bc"),
    "NotoSansTC": ("notosanstc/NotoSansTC[wght].ttf", 11941968, "82943579ad39c281212df8f14ac999824694a6ab"),
    "NotoSansArabic": ("notosansarabic/NotoSansArabic[wdth,wght].ttf", 844676, "f1d01edce4ebaedcbe9a06fc75fec07b304ec3df"),
    "NotoNaskhArabic": ("notonaskharabic/NotoNaskhArabic[wght].ttf", 307592, "a8d2867262dc7bb28492ad746de5d56235735c8b"),
    "NotoSansHebrew": ("notosanshebrew/NotoSansHebrew[wdth,wght].ttf", 112640, "f31f73b8be8086692ff0156544f80975640e5a42"),
    "NotoSerifHebrew": ("notoserifhebrew/NotoSerifHebrew[wdth,wght].ttf", 183600, "44852f1c303a24e74434d4f88f8fe9dc7361c922"),
    "NotoSansDevanagari": ("notosansdevanagari/NotoSansDevanagari[wdth,wght].ttf", 641944, "163f04bddc5a96fc523e4080466cac5c588f6594"),
    "NotoSerifDevanagari": ("notoserifdevanagari/NotoSerifDevanagari[wdth,wght].ttf", 757692, "3d90da279fe70b5017d9b51f58772f0c9ea4146e"),
    "NotoSansThai": ("notosansthai/NotoSansThai[wdth,wght].ttf", 218652, "34b48ab6f74867dbfce19410a2f452abef34e3ff"),
    "NotoSerifThai": ("notoserifthai/NotoSerifThai[wdth,wght].ttf", 292188, "ef511270e21b250f7befe58b33bb3b44edf58369"),
    "NotoSansMono": ("notosansmono/NotoSansMono[wdth,wght].ttf", 1708408, "07ecc66508b893f34f09d20951039ac9c136f3b5"),
}
FIXED = {       # Times New Roman과 글자 폭이 같은 글꼴
    "Tinos-Regular.ttf": ("tinos/Tinos-Regular.ttf", 521588, "893a1b525962984481aee5ce275516d384eb4865"),
    "Tinos-Bold.ttf": ("tinos/Tinos-Bold.ttf", 597880, "887fc97a95d30a08190217b6075a5e0a0f92bec7"),
    "Tinos-Italic.ttf": ("tinos/Tinos-Italic.ttf", 565016, "5aed4f3757537bf334ca89dd6893063a3ef9ecc9"),
    "Tinos-BoldItalic.ttf": ("tinos/Tinos-BoldItalic.ttf", 578976, "a9abd086816f68d6eb3672f1d0babd1db1807d4a"),
}
Fetch = Callable[[str], bytes]


def wanted(lang: L.Language) -> list[str]:
    """이 언어를 제대로 찍는 데 필요하지만 이 컴퓨터에 없는 글꼴."""
    out = [name for names in (lang.serif, lang.sans) for name in [names[0].split("-")[0]]
           if name in VARIABLE and not all(L.locate(f"{name}-{w}.ttf") for w in ("Regular", "Bold"))]
    if not all(L.first_font(names) for names in L.LATIN_SERIF.values()):
        out += [name for name in FIXED if not L.locate(name)]
    if not L.first_font(L.MONO):
        out.append("NotoSansMono")
    return out


def advice(lang: L.Language) -> str | None:
    """원본 같은 모양을 내지 못하는 글꼴이 빠졌으면 무엇을 하면 되는지 알려 준다."""
    if L.first_font(lang.serif) and L.first_font(L.LATIN_SERIF[0, 0]):
        return None
    command = f"python -m pdf_translator --install-fonts {lang.code}"
    return message(f"the preferred body font is missing, so another font was used. To install it: {command}",
                   f"본문용 글꼴이 이 컴퓨터에 없어 다른 글꼴로 대신합니다. 설치: {command}")


def usable(lang: L.Language) -> bool:
    return bool(L.first_font(lang.serif) or L.first_font(lang.sans))


def download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read()


def checked(entry: tuple[str, int, str], fetch: Fetch) -> bytes:
    path, size, digest = entry
    data = fetch(SOURCE + urllib.parse.quote(path))
    if len(data) != size or hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != digest:
        raise ValueError(message(f"the downloaded font is not the expected file: {path}", f"받은 글꼴이 원본과 다릅니다: {path}"))
    return data


def store(path: Path, data: bytes) -> None:
    """쓰다가 끊겨도 반쪽짜리 글꼴이 남지 않게 한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_bytes(data)
    part.replace(path)


def weights(data: bytes, name: str) -> dict[str, bytes]:
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont
    out = {}
    for label, weight in (("Regular", 400), ("Bold", 700)):
        font = TTFont(io.BytesIO(data))
        axes = {a.axisTag: a.defaultValue for a in font["fvar"].axes} | {"wght": weight}
        instantiateVariableFont(font, axes, inplace=True)
        table = font["name"]                        # 두 굵기가 PDF 안에서 같은 이름을 쓰지 않게 한다
        table.names = [r for r in table.names if r.nameID not in (16, 17, 21, 22, 25)]
        for record in table.names:
            record.string = {1: name, 2: label, 4: f"{name} {label}", 6: f"{name}-{label}"}.get(record.nameID, record.string)
        buffer = io.BytesIO()
        font.save(buffer)
        out[f"{name}-{label}.ttf"] = buffer.getvalue()
    return out


def install(langs: list[L.Language], fetch: Fetch = download, say: Callable[[str], None] = print) -> list[str]:
    names = list(dict.fromkeys(name for lang in langs for name in wanted(lang)))
    for name in names:
        entry = VARIABLE.get(name) or FIXED[name]
        size = f"{entry[1] / 1e6:.1f}MB"
        say(message(f"Downloading {name} ({size})", f"{name} 받는 중 ({size})"))
        data = checked(entry, fetch)
        for file, content in (weights(data, name) if name in VARIABLE else {name: data}).items():
            store(L.FONTS / file, content)
    L.locate.cache_clear()
    return names
