"""번역 제공자. 태그가 빠지거나 늘어난 응답은 받아들이지 않고 다시 요청한다."""
from __future__ import annotations

import json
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

Input is a JSON object of id to text. Return a JSON object with the same ids and the translated text."""

Ask = Callable[[str, dict[str, str]], dict[str, str]]


def tags(text: str) -> Counter:
    return Counter(m.group() for m in TAG.finditer(text))


def acceptable(source: str, answer) -> bool:
    return isinstance(answer, str) and bool(answer.strip()) and tags(source) == tags(answer)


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


def translate(units: list[Unit], lang: Language, ask: Ask, cache: Path | None = None, workers: int = 8) -> tuple[dict[str, str], list[str]]:
    """(번역문, 끝내 옮기지 못한 단위)를 돌려준다. 캐시가 있으면 이미 옮긴 단위는 다시 요청하지 않는다."""
    done: dict[str, str] = json.loads(cache.read_text(encoding="utf-8")) if cache and cache.exists() else {}
    prompt = PROMPT.format(name=lang.name, code=lang.code)
    problems: list[Exception] = []

    def run(batch: dict[str, str]) -> dict[str, str]:
        try:
            answer = ask(prompt, batch)
        except Exception as e:              # 한 묶음이 실패해도 나머지는 살린다
            problems.append(e)
            return {}
        return {k: answer[k] for k in batch if acceptable(batch[k], answer.get(k))}

    for attempt in range(3):
        todo = [u for u in units if not acceptable(u.text, done.get(u.id))]
        if not todo:
            break
        with ThreadPoolExecutor(workers) as pool:
            for part in pool.map(run, batches(todo, 5000 if attempt == 0 else 1)):
                done.update(part)
        if cache:
            cache.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
    failed = [u.id for u in units if not acceptable(u.text, done.get(u.id))]
    if failed and problems and len(failed) == len(units):
        raise problems[-1]
    return done, failed


def openai_ask(model: str) -> Ask:
    from openai import OpenAI
    client = OpenAI(max_retries=6)

    def ask(prompt: str, batch: dict[str, str]) -> dict[str, str]:
        r = client.chat.completions.create(
            model=model, response_format={"type": "json_object"},
            messages=[{"role": "system", "content": prompt}, {"role": "user", "content": json.dumps(batch, ensure_ascii=False)}])
        return json.loads(r.choices[0].message.content)
    return ask
