# PDF 번역기

[![test](https://github.com/sapsalian/pdf-translator/actions/workflows/test.yml/badge.svg)](https://github.com/sapsalian/pdf-translator/actions/workflows/test.yml) · [English](README.md)

논문 PDF를 넣으면 **모양은 그대로, 글만 번역된 PDF**가 나옵니다. 단 나눔, 표, 그림, 수식, 링크, 굵은 글씨와 글자색이 제자리에 남습니다.

![영어 논문이 한국어, 일본어, 독일어, 아랍어 번역본으로 바뀌는 데모](docs/images/demo.gif)

- 한국어, 일본어, 중국어, 독일어, 아랍어 등 [21개 언어](docs/usage.ko.md#지원-언어)로 번역합니다.
- 번역은 OpenAI API가 합니다. 26쪽 논문 한 편에 약 $0.17가 듭니다(2026년 12월 기준).
- Windows, Mac, Linux에서 명령 한 줄로 씁니다.

**[결과 비교](#결과-비교) · [시작하기](#시작하기) · [쓰기 전에 알아 둘 점](#쓰기-전에-알아-둘-점)**

## 결과 비교

왼쪽이 원문, 오른쪽이 이 도구로 만든 번역본입니다. 기본 모델이 번역한 그대로이고, 손으로 고치지 않았습니다.

**수식** 문장 속 수식까지 원본 그대로 옮깁니다.

![수식이 많은 쪽의 원문과 번역본](docs/images/formulas.png)

**표** 칸과 숫자를 지키고, 표를 비켜 흐르는 본문도 그대로 비켜 흐릅니다.

![표가 있는 쪽의 원문과 번역본](docs/images/tables.png)

**그림** 그림은 그대로 두고 설명과 본문만 바꿉니다.

![그림이 있는 쪽의 원문과 번역본](docs/images/figures.png)

<details>
<summary><b>더 보기</b>: 두 단 논문 한 쪽 전체, 일본어·독일어·아랍어 번역본</summary>

![두 단 논문 첫 쪽의 원문과 번역본](docs/images/before-after.png)

언어마다 줄바꿈 규칙이 다르고, 아랍어처럼 오른쪽에서 왼쪽으로 쓰는 언어는 단의 순서도 뒤집습니다.

![같은 논문의 일본어, 독일어, 아랍어 번역본](docs/images/languages.png)

</details>

<sub>그림 속 논문은 모두 CC BY 4.0으로 공개된 것입니다. [출처](docs/compare/README.md#원문과-라이선스)</sub>

## 시작하기

### 1. 준비물

- [Python](https://www.python.org/downloads/) 3.11 이상. 3.12~3.14를 권합니다([이유](docs/usage.ko.md#배치가-예시와-조금-다를-때)).
- [Git](https://git-scm.com/downloads)
- [OpenAI API 키](https://platform.openai.com/api-keys). ChatGPT 구독과는 별도로 결제합니다. 키 없이 먼저 [맛보기](#api-키-없이-맛보기)를 해 볼 수도 있습니다.

### 2. 설치

**Windows** (PowerShell)

```powershell
git clone --depth 1 https://github.com/sapsalian/pdf-translator.git
cd pdf-translator
python -m pip install -e .
python -m pdf_translator --install-fonts ko
```

**Mac, Linux**

```bash
git clone --depth 1 https://github.com/sapsalian/pdf-translator.git
cd pdf-translator
python3 -m venv .venv && source .venv/bin/activate    # 새 터미널을 열 때마다 source .venv/bin/activate
python -m pip install -e .
python -m pdf_translator --install-fonts ko
```

마지막 줄은 한국어 글꼴을 받는 명령입니다. 다른 언어로 번역하려면 `ko` 대신 그 언어의 코드를 씁니다. 이미 있는 글꼴은 받지 않습니다.

### 3. 번역

API 키를 넣고, PDF 파일의 위치를 적어 실행합니다.

**Windows** (PowerShell)

```powershell
$env:OPENAI_API_KEY="여기에 키"
python -m pdf_translator "C:\논문\paper.pdf"
```

**Mac, Linux**

```bash
export OPENAI_API_KEY="여기에 키"
python -m pdf_translator ~/논문/paper.pdf
```

원본과 같은 폴더에 `paper-ko.pdf`가 생깁니다. 함께 생기는 `paper-ko.json`은 번역문을 저장한 파일입니다. 이 파일이 있으면 중간에 멈췄다 다시 실행해도 끝난 문단은 다시 요청하지 않습니다.

### API 키 없이 맛보기

번역문이 들어 있는 예시로 결과를 바로 볼 수 있습니다. [이 논문](https://arxiv.org/pdf/2403.19399v3)을 `pdf-translator` 폴더에 `2403.19399v3.pdf`로 저장하고 실행하세요. 첫 쪽이 한국어로 바뀐 PDF가 생깁니다.

```bash
python -m pdf_translator 2403.19399v3.pdf --pages 1 --translations examples/translations/2403.19399.ko.json
```

## 자주 쓰는 명령

| 하고 싶은 일 | 명령 |
|---|---|
| 일본어로 번역 | `python -m pdf_translator paper.pdf --to ja` |
| 1~3쪽과 7쪽만 번역 | `python -m pdf_translator paper.pdf --pages 1-3,7` |
| 더 싼 모델로 번역(약 $0.02, 어색한 표현이 늘어남) | `python -m pdf_translator paper.pdf --model gpt-6-luna` |
| 다른 이름으로 저장 | `python -m pdf_translator paper.pdf -o 결과.pdf` |
| 모든 옵션 보기 | `python -m pdf_translator --help` |

`python -m pdf_translator` 대신 짧게 `pdf-translator`라고 써도 됩니다. 모든 옵션과 문제 해결 방법은 [사용 설명서](docs/usage.ko.md)에 있습니다.

## 쓰기 전에 알아 둘 점

- **스캔한 PDF는 번역하지 못합니다.** 글자를 마우스로 선택할 수 있는 PDF여야 합니다.
- **PDF의 글이 OpenAI로 전송됩니다.** 밖으로 내보내면 안 되는 문서에는 쓰지 마세요.
- **오역이 있을 수 있습니다.** 빠진 문단과 틀린 숫자는 자동으로 걸러 내지만, 뜻이 맞는지는 확인하지 못합니다. 중요한 내용은 원문과 비교하세요.
- 참고문헌, 저자 정보, 프로그램 코드, 그림 속 글자는 원문 그대로 둡니다.
- 영어 논문을 기준으로 만들고 시험했습니다. 큰 수식이 문장마다 끼어든 쪽에서는 글자가 겹칠 수 있습니다. [알려진 한계 전체](docs/usage.ko.md#알려진-한계)

## 더 알아보기

| 문서 | 내용 |
|---|---|
| [사용 설명서](docs/usage.ko.md) | 모든 옵션, 지원 언어, 글꼴, 문제 해결, 알려진 한계 |
| [작동 방식](docs/how-it-works.md) | PDF 번역이 어려운 이유와 푼 방법, 코드 구조, 언어 추가와 테스트 |
| [번역 품질 비교](docs/quality.md) | 모델별 품질과 비용을 비교한 방법과 결과 |
| [v1에서 v2로](docs/history.md) | 처음 만든 버전과 달라진 점, 전후 비교 그림 |

## 라이선스

[AGPL v3](LICENSE)
