"""화면에 보이는 안내문. 영어가 기본이고, 한국어 환경에서는 한국어로 보인다."""
from __future__ import annotations

import os
import sys


def korean() -> bool:
    for name in ("PDF_TRANSLATOR_UI", "LC_ALL", "LC_MESSAGES", "LANG"):
        if value := os.environ.get(name):
            return value.lower().startswith("ko")
    if sys.platform == "win32":
        import ctypes
        return ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x12       # 하위 10비트가 언어, 0x12가 한국어
    return False


def say(en: str, ko: str) -> str:
    return ko if korean() else en
