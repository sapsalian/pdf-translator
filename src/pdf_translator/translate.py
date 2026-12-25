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
- Translate every sentence and every clause. Do not summarise, drop, merge away or add content.
- Work out what each sentence means first: what modifies what, and what "it", "which" and "respectively" refer to. Then write it as a researcher who is a native speaker would, not in the word order of the source. Avoid literal renderings of idioms. Keep "our" and "we" where they tell the authors' own work from that of others.
- {{{{n}}}}...{{{{/n}}}} marks styled or linked text. Keep each pair around the matching words. Move pairs if word order requires it.
- {{{{mN}}}} stands for a formula. Keep each one exactly once, wherever the sentence needs it.
- Keep numbers, citations, code and URLs unchanged.
- Keep names of people, methods named after people, models, datasets, products and companies in the original script. Do not transliterate or translate them. Names of languages, countries and peoples (Kazakh, Russian) are ordinary words: always translate them. Words quoted from a figure to point at its parts (“The cat sat on”) stay as they are. Example dialogues, questions and prompts printed as text are translated like any other sentence.
- Where the source spells out an abbreviation, keep the spelled-out name in the original script if it has no established translation.
- Keep shortened amounts such as 7B, 33B or 450k exactly as written. Amounts in words (1.3 million) may use the units of {name}, but the value must stay the same.
- Keep the author's degree of certainty (may, suggest, likely).
- Use the same translation for the same term throughout.
- Table cells ("cell:") must be as short as the original. Return names unchanged.

{style}
Input is a JSON object of id to text. Return a JSON object with the same ids and the translated text."""

# 여러 번에 나눠 요청하면 문체가 섞이기 쉬운 언어들
STYLE = {
    "ko": 'End sentences in the plain written style "-다" (한다, 이다, 하였다). Never use "-습니다" or "-요", including in captions, footnotes and acknowledgements. Call sections "절", not "섹션" or "장". Attach particles to the preceding word or tag without a space.',
    "ja": "Use the plain written style (だ・である調). Never use です・ます, including in captions, footnotes and acknowledgements.",
}
# "합니다"는 잡고 "아니다"는 지나치도록, 받침이 ㅂ인 글자 뒤의 "니다"만 찾는다.
POLITE = {"ko": re.compile("[" + "".join(chr(0xAC00 + i) for i in range(17, 11172, 28)) + "]니다"), "ja": re.compile(r"(です|ます|ました|ません)[。）\s]|(です|ます)$")}

GLOSSARY = """You prepare a glossary for translating an academic paper into {name} ({code}).
List up to 50 technical terms that occur repeatedly in the text and need one fixed translation. Use the translation that researchers in the field actually use, in the sense the term has in this paper.
Include every technical verb or process that recurs (training, fine-tuning and so on) as well as nouns.
Different source terms with different meanings must get different translations (for example reasoning and inference). Spelling variants of one term must get the same translation.
Leave out names of people, models, datasets, products and benchmarks, and leave out abbreviations.
Return a JSON object of source term (lower case, singular) to translation."""

Ask = Callable[[str, dict[str, str]], dict[str, str]]


def tags(text: str) -> Counter:
    return Counter(m.group() for m in TAG.finditer(text))


def acceptable(source: str, answer) -> bool:
    if not isinstance(answer, str) or not answer.strip() or tags(source) != tags(answer):
        return False
    # {{n}}처럼 잘못 만든 태그는 태그로 세지 않으므로 그대로 인쇄된다.
    return "{{" in TAG.sub("", source) or not re.search(r"\{\{|\}\}", TAG.sub("", answer))


def usable(source: str, answer) -> bool:
    """굵게 같은 서식을 몇 군데 묶거나 나눈 정도의 차이. 수식과 태그의 짝이 온전하면 원문으로 남기는 것보다 낫다."""
    if not isinstance(answer, str) or not answer.strip() or re.search(r"\{\{|\}\}", TAG.sub("", answer)):
        return False
    math = lambda t: Counter(m[3] for m in TAG.finditer(t) if m[2])
    if math(source) != math(answer) or set(tags(source)) != set(tags(answer)):
        return False
    opened = None
    for m in TAG.finditer(answer):
        if m[2]:
            continue
        if (opened is None) == bool(m[1]) or (m[1] and m[3] != opened):
            return False
        opened = None if m[1] else m[3]
    return opened is None


def unbalanced(source: str, answer: str) -> bool:
    """괄호 한쪽을 빠뜨린 번역."""
    source, answer = TAG.sub("", source), TAG.sub("", answer)
    lopsided = lambda t, pair: len(re.findall(pair[0], t)) != len(re.findall(pair[1], t))
    return any(lopsided(answer, p) and not lopsided(source, p) for p in (("[(（]", "[)）]"), (r"[\[［]", r"[\]］]")))


def shifted(source: str, answer: str) -> bool:
    """여러 문단을 한꺼번에 보내면 모델이 답을 옆 문단 번호에 붙이기도 한다. 원문의 숫자가 거의 안 보이면 의심한다."""
    digits = lambda t: set(re.findall(r"\d+", re.sub(r"(?<=\d)[.,](?=\d)", "", TAG.sub(" ", t))))
    want = digits(source)
    return bool(want) and len(want & digits(answer)) < len(want) * 0.5


UNITS = {"k": 10 ** 3, "thousand": 10 ** 3, "m": 10 ** 6, "million": 10 ** 6, "b": 10 ** 9, "billion": 10 ** 9, "t": 10 ** 12, "trillion": 10 ** 12}
AMOUNT = re.compile(r"(?<![\w.])((?:\d[\d,]*(?:\.\d+)?\s?[/–-]\s?)*\d[\d,]*(?:\.\d+)?)(?:\s?-?(thousand|million|billion|trillion)|([kKMBT]))\b")
MYRIADS = {"ko": "만억조", "ja": "万億兆", "zh": "万亿兆", "zh-TW": "萬億兆"}


def amounts(text: str) -> dict[str, int]:
    """33B, 7/13B, 1.3 million처럼 줄여 쓴 큰 수와 그 값."""
    out = {}
    for m in AMOUNT.finditer(TAG.sub(" ", text)):
        for n in re.findall(r"\d[\d,]*(?:\.\d+)?", m[1]):
            out[f"{n} {m[2]}" if m[2] else n + m[3]] = round(float(n.replace(",", "")) * UNITS[(m[2] or m[3]).lower()])
    return out


def spell(value: int, code: str) -> str:
    """만 단위로 끊어 읽는 언어의 표기. 330억, 1억 2,000만."""
    parts = []
    for power, name in ((12, 2), (8, 1), (4, 0)):
        n, value = divmod(value, 10 ** power)
        if n:
            parts.append(f"{n:,}{MYRIADS[code][name]}")
    return " ".join(parts + ([f"{value:,}"] if value else []))


def wrong_scale(source: str, answer: str, code: str) -> bool:
    """33B를 33억으로 옮기는 식의 자릿수 오류. 숫자 모양은 같아서 숫자 대조로는 잡히지 않는다."""
    if code not in MYRIADS:
        return False
    plain = [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", TAG.sub(" ", source)) if n.replace(",", "").isdigit()]
    known = {*amounts(source).values(), *(n for n in plain if n >= 1000)}
    a, b, c = MYRIADS[code]
    number = r"\d[\d,]*(?:\.\d+)?"
    worth = {"": 1, "십": 10, "백": 100, "천": 1000, "百": 100, "千": 1000}
    for m in re.finditer(rf"(?:{number}\s?[십백천百千]?[{a}{b}{c}]\s?)+", TAG.sub(" ", answer)):
        value = sum(float(n.replace(",", "")) * worth[k] * 10 ** {a: 4, b: 8, c: 12}[u]
                    for n, k, u in re.findall(rf"({number})\s?([십백천百千]?)([{a}{b}{c}])", m[0]))
        if not any(abs(value - k) <= k * 0.001 for k in known) \
                and any(abs(value * 10 ** e - k) <= k * 0.001 for k in known for e in (-4, -3, -2, -1, 1, 2, 3, 4)):
            return True
    return False


def rewritten(source: str, answer: str) -> bool:
    """7B처럼 줄여 쓴 크기는 모델 이름의 일부일 때가 많아(Mistral 7B) 풀어 쓰지 않는다."""
    short = lambda t: set(re.findall(r"\d[\d.]*[kKMBT](?![A-Za-z0-9])", TAG.sub("", t)))
    return bool(short(source) - short(answer))


def stems(text: str) -> str:
    """fine-tuning, finetuned처럼 꼴이 달라도 같은 용어로 찾는다."""
    return " " + " ".join(re.sub(r"(ings?|ed|es|s|e)$", "", w) if len(w) > 4 else w for w in re.findall(r"\w+", text.lower().replace("-", ""))) + " "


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
    low = stems(text)
    return {k: v for k, v in answer.items() if isinstance(v, str) and v.strip() and low.count(stems(k)) >= 2}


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
    faults: dict[str, str] = {}
    spare: dict[str, str] = {}

    def run(batch: dict[str, str]) -> dict[str, str]:
        text = TAG.sub("", " ".join(batch.values()))
        low = stems(text)
        used = [f"{k} = {v}" for k, v in terms if stems(k) in low]
        large = [f"{k} = {spell(v, lang.code)}" for k, v in amounts(text).items() if " " in k] if lang.code in MYRIADS else []
        extra = ("\n\nGlossary, always use these:\n" + "\n".join(used) if used else "") + \
                ("\n\nAmounts in words:\n" + "\n".join(large) if large else "")
        try:
            extra += "".join(faults.get(k, "") for k in batch)
            answer = ask(prompt + extra, batch)
        except Exception as e:              # 한 묶음이 실패해도 나머지는 살린다
            problems.append(e)
            return {}
        for k in batch:
            if not acceptable(batch[k], answer.get(k)):
                want, got = tags(batch[k]), tags(str(answer.get(k) or ""))
                faults[k] = "\n\nAn earlier answer was rejected for its tags." + \
                    "".join(f" {word}: {' '.join(diff.elements())}." for word, diff in (("Left out", want - got), ("Too many", got - want)) if diff) + \
                    " Every tag of the input must appear exactly as often as in the input."
                if usable(batch[k], answer.get(k)):
                    spare[k] = answer[k]
        return {k: answer[k] for k in batch if acceptable(batch[k], answer.get(k))}

    def save() -> None:
        if cache:
            cache.write_text(json.dumps(done | {"_source": known | {k: s for k, s in stamps.items() if k in done}}, ensure_ascii=False, indent=1), encoding="utf-8")

    for attempt in range(3):
        todo = [u for u in units if not acceptable(u.text, done.get(u.id))
                or wrong_scale(u.text, done[u.id], lang.code) or rewritten(u.text, done[u.id])
                or (attempt < 2 and u.id not in checked and (shifted(u.text, done[u.id]) or unbalanced(u.text, done[u.id])))
                or (polite and attempt < 2 and polite.search(done[u.id]))]
        if attempt:
            checked |= {u.id for u in todo}         # 1.3 billion → 13억처럼 정당하게 바뀐 것은 한 번만 다시 묻는다
        if not todo:
            break
        with ThreadPoolExecutor(workers) as pool:
            for part in pool.map(run, batches(todo, 5000 if attempt == 0 else 1)):
                done.update(part)
                save()                              # 도중에 멈춰도 받은 번역은 남긴다
    for u in units:
        if u.id in spare and not acceptable(u.text, done.get(u.id)):
            done[u.id] = spare[u.id]
            save()
    failed = [u.id for u in units if not acceptable(u.text, done.get(u.id)) and u.id not in spare]
    if failed and problems and len(failed) == len(units):
        raise problems[-1]
    return done, failed


def openai_ask(model: str, usage: Counter | None = None, effort: str | None = None) -> Ask:
    from openai import OpenAI
    client = OpenAI(max_retries=6)
    if effort is None and model.startswith("gpt-6"):
        # 추론을 늘려도 번역이 나아지지 않았다(docs/quality.md). sol과 astra는 low가 가장 낮은 값이다.
        effort = "none" if re.search("luna|terra", model) else "low"

    def ask(prompt: str, batch: dict[str, str]) -> dict[str, str]:
        r = client.chat.completions.create(
            model=model, response_format={"type": "json_object"}, **({"reasoning_effort": effort} if effort else {}),
            messages=[{"role": "system", "content": prompt}, {"role": "user", "content": json.dumps(batch, ensure_ascii=False)}])
        if usage is not None and r.usage:
            usage.update({"in": r.usage.prompt_tokens, "out": r.usage.completion_tokens, "calls": 1})
        return json.loads(r.choices[0].message.content)
    return ask
