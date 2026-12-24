"""번역 제공자. 태그가 빠지거나 늘어난 응답은 받아들이지 않고 다시 요청한다."""
from __future__ import annotations

import json
import re
import zlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from .languages import Language
from .typeset import TAG
from .units import Unit

PROMPT = """You translate academic papers into {name} ({code}). Write in the formal register used in published papers.

Rules
- Translate every sentence. Do not summarise, merge away or add content.
- {{{{n}}}}...{{{{/n}}}} marks styled or linked text. Keep each pair around the matching words. Move pairs if word order requires it.
- {{{{mN}}}} stands for a formula. Keep each one exactly once, wherever the sentence needs it.
- Keep numbers, citations, model, dataset and product names, code and URLs unchanged.
- Keep the author's degree of certainty (may, suggest, likely).
- Use the same translation for the same term throughout.
- Table cells ("cell:") must be as short as the original. Return names unchanged.

{style}
Input is a JSON object of id to text. Return a JSON object with the same ids and the translated text."""

# 여러 번에 나눠 요청하면 문체가 섞이기 쉬운 언어들
STYLE = {
    "ko": 'End sentences in the plain written style "-다" (한다, 이다, 하였다). Never use "-습니다" or "-요", including in captions, footnotes and acknowledgements.',
    "ja": "Use the plain written style (だ・である調). Never use です・ます, including in captions, footnotes and acknowledgements.",
}
# "합니다"는 잡고 "아니다"는 지나치도록, 받침이 ㅂ인 글자 뒤의 "니다"만 찾는다.
POLITE = {"ko": re.compile("[" + "".join(chr(0xAC00 + i) for i in range(17, 11172, 28)) + "]니다"), "ja": re.compile(r"(です|ます|ました|ません)[。）\s]|(です|ます)$")}

GLOSSARY = """You prepare a glossary for translating an academic paper into {name} ({code}).
List up to 50 technical terms that occur repeatedly in the text and need one fixed translation. Use the translation that researchers in the field actually use.
Leave out names of people, models, datasets, products and benchmarks, and leave out abbreviations.
Return a JSON object of source term (lower case, singular) to translation."""

Ask = Callable[[str, dict[str, str]], dict[str, str]]


def tags(text: str) -> Counter:
    return Counter(m.group() for m in TAG.finditer(text))


def acceptable(source: str, answer) -> bool:
    return isinstance(answer, str) and bool(answer.strip()) and tags(source) == tags(answer)


def shifted(source: str, answer: str) -> bool:
    """여러 문단을 한꺼번에 보내면 모델이 답을 옆 문단 번호에 붙이기도 한다. 원문의 숫자가 거의 안 보이면 의심한다."""
    digits = lambda t: set(re.findall(r"\d+", re.sub(r"(?<=\d)[.,](?=\d)", "", TAG.sub(" ", t))))
    want = digits(source)
    return bool(want) and len(want & digits(answer)) < len(want) * 0.5


def batches(units: list[Unit], limit: int = 5000) -> list[dict[str, str]]:
    out: list[dict[str, str]] = [{}]
    size = 0
    for u in units:
        if out[-1] and size + len(u.text) > limit:
            out.append({})
            size = 0
        out[-1][u.id] = u.text
        size += len(u.text)
    return [b for b in out if b]


def glossary(units: list[Unit], lang: Language, ask: Ask) -> dict[str, str]:
    """문서 전체에서 되풀이되는 용어의 번역을 먼저 정한다. 실패해도 번역은 계속한다."""
    text = "\n".join(TAG.sub("", u.text) for u in units if u.kind != "cell")
    if len(text) < 3000:
        return {}
    try:
        answer = ask(GLOSSARY.format(name=lang.name, code=lang.code), {"text": text[:120000]})
    except Exception:
        return {}
    low = text.lower()
    return {k: v for k, v in answer.items() if isinstance(v, str) and v.strip() and low.count(k.lower()) >= 2}


def translate(units: list[Unit], lang: Language, ask: Ask, cache: Path | None = None, workers: int = 8) -> tuple[dict[str, str], list[str]]:
    """(번역문, 끝내 옮기지 못한 단위)를 돌려준다. 캐시가 있으면 이미 옮긴 단위는 다시 요청하지 않는다."""
    done: dict[str, str] = json.loads(cache.read_text(encoding="utf-8")) if cache and cache.exists() else {}
    # 문단 번호가 같아도 원문이 달라졌으면 옛 번역을 쓰지 않는다.
    stamps = {u.id: f"{zlib.crc32(u.text.encode()):08x}" for u in units}
    known = done.pop("_source", {})
    done = {k: v for k, v in done.items() if k == "_glossary" or known.get(k) == stamps.get(k, known.get(k))}
    prompt = PROMPT.format(name=lang.name, code=lang.code, style=STYLE.get(lang.code, ""))
    if any(not acceptable(u.text, done.get(u.id)) for u in units) and "_glossary" not in done:
        done["_glossary"] = "\n".join(f"{k} = {v}" for k, v in glossary(units, lang, ask).items())
    terms = [t.split(" = ", 1) for t in done.get("_glossary", "").splitlines() if " = " in t]
    polite = POLITE.get(lang.code)
    problems: list[Exception] = []
    checked: set[str] = set()

    def run(batch: dict[str, str]) -> dict[str, str]:
        low = " ".join(batch.values()).lower()
        used = [f"{k} = {v}" for k, v in terms if k.lower() in low]
        try:
            answer = ask(prompt + ("\n\nGlossary, always use these:\n" + "\n".join(used) if used else ""), batch)
        except Exception as e:              # 한 묶음이 실패해도 나머지는 살린다
            problems.append(e)
            return {}
        return {k: answer[k] for k in batch if acceptable(batch[k], answer.get(k))}

    for attempt in range(3):
        todo = [u for u in units if not acceptable(u.text, done.get(u.id))
                or (attempt < 2 and u.id not in checked and shifted(u.text, done[u.id]))
                or (polite and attempt < 2 and polite.search(done[u.id]))]
        if attempt:
            checked |= {u.id for u in todo}         # 1.3 billion → 13억처럼 정당하게 바뀐 것은 한 번만 다시 묻는다
        if not todo:
            break
        with ThreadPoolExecutor(workers) as pool:
            for part in pool.map(run, batches(todo, 5000 if attempt == 0 else 1)):
                done.update(part)
        if cache:
            cache.write_text(json.dumps(done | {"_source": known | {k: s for k, s in stamps.items() if k in done}}, ensure_ascii=False, indent=1), encoding="utf-8")
    failed = [u.id for u in units if not acceptable(u.text, done.get(u.id))]
    if failed and problems and len(failed) == len(units):
        raise problems[-1]
    return done, failed


def openai_ask(model: str, usage: Counter | None = None) -> Ask:
    from openai import OpenAI
    client = OpenAI(max_retries=6)

    def ask(prompt: str, batch: dict[str, str]) -> dict[str, str]:
        r = client.chat.completions.create(
            model=model, response_format={"type": "json_object"},
            messages=[{"role": "system", "content": prompt}, {"role": "user", "content": json.dumps(batch, ensure_ascii=False)}])
        if usage is not None and r.usage:
            usage.update({"in": r.usage.prompt_tokens, "out": r.usage.completion_tokens, "calls": 1})
        return json.loads(r.choices[0].message.content)
    return ask
