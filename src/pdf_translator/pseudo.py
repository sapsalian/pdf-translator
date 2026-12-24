"""가짜 번역문. API 없이 언어별 글자 모양·방향·길이를 흉내 내어 조판을 시험한다."""
from __future__ import annotations

import itertools
import re

from .typeset import TAG

# 언어별 낱말과, 영어 원문 대비 번역문의 대략적인 글자 수 비율
SAMPLES = {
    "ko": ("모델은 데이터의 분포를 학습하고 결과를 평가한다 이러한 방법은 기존 연구보다 높은 성능을 보였으며", 0.52),
    "ja": ("本研究では大規模な言語モデルの学習手法を提案し評価実験によって有効性を確認した", 0.45),
    "zh": ("本文提出一种新的训练方法并在多个数据集上验证模型的性能与效率", 0.33),
    "de": ("Die Ergebnisse zeigen dass unsere Trainingsmethode die Leistungsfähigkeit großer Sprachmodelle deutlich verbessert", 1.2),
    "ru": ("Результаты показывают что предложенный метод значительно улучшает производительность языковых моделей", 1.12),
    "ar": ("تُظهر النتائج أن الطريقة المقترحة تحسّن أداء النماذج اللغوية الكبيرة بشكل ملحوظ", 0.85),
    "hi": ("परिणाम बताते हैं कि प्रस्तावित विधि बड़े भाषा मॉडल के प्रदर्शन में उल्लेखनीय सुधार करती है", 1.0),
    "th": ("ผลลัพธ์แสดงให้เห็นว่าวิธีที่เสนอช่วยปรับปรุงประสิทธิภาพของแบบจำลองภาษาขนาดใหญ่อย่างมีนัยสำคัญ", 0.95),
}


def pseudo(markup: str, code: str) -> str:
    sample, ratio = SAMPLES[code]
    glue = "" if code in ("ja", "zh", "th") else " "
    words = itertools.cycle(sample.split() if glue else re.findall(".{1,4}", sample))
    out, at, debt = [], 0, 0.0
    for m in list(TAG.finditer(markup)) + [None]:
        piece = markup[at:m.start() if m else len(markup)]
        for token in re.findall(r"\s+|\S+", piece):
            if token.isspace():
                debt += len(token) * ratio
            elif re.search(r"\d", token) or not re.search(r"[^\W\d_]{2}", token):
                out.append(token + glue)           # 수와 기호는 그대로
            else:
                debt += len(token) * ratio
                while debt > 0:
                    w = next(words)
                    out.append(w + glue)
                    debt -= len(w) + len(glue)
        if m:
            if m[1] and out and out[-1].endswith(" "):
                out[-1] = out[-1].rstrip()
                out.append(m.group() + " ")
            else:
                out.append(m.group())
            at = m.end()
    return "".join(out).strip()
