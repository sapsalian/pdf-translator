# PDF Translator

[![test](https://github.com/sapsalian/pdf-translator/actions/workflows/test.yml/badge.svg)](https://github.com/sapsalian/pdf-translator/actions/workflows/test.yml) · [한국어](README.ko.md)

Give it a research paper as a PDF and get back **the same pages with only the text translated**. Columns, tables, figures, formulas, links, bold text and colours stay where they were.

![An English paper turning into its Korean, Japanese, German and Arabic translations](docs/images/demo.gif)

- Translates into 21 languages, including Korean, Japanese, Chinese, German and Arabic ([full list](docs/usage.md#languages)).
- Uses the OpenAI API for the translation. A 26-page paper costs about $0.17 (December 2026).
- Runs from the command line on Windows, macOS and Linux.

**[Results](#results) · [Getting started](#getting-started) · [Before you use it](#before-you-use-it)**

## Results

The original is on the left, the Korean translation made by this tool on the right. The text is exactly what the default model returned, with no editing by hand.

**Formulas** are moved over from the original, including those inside sentences.

![A page with formulas, original and translation](docs/images/formulas.png)

**Tables** keep their cells and numbers, and text that wraps around a table still does.

![A page with a table, original and translation](docs/images/tables.png)

**Figures** stay untouched; only captions and body text change.

![A page with figures, original and translation](docs/images/figures.png)

<details>
<summary><b>More</b>: a full two-column page, and Japanese, German and Arabic</summary>

![First page of a two-column paper, original and translation](docs/images/before-after.png)

Line breaking follows the rules of each language, and right-to-left languages such as Arabic also get their columns in reverse order.

![The same paper in Japanese, German and Arabic](docs/images/languages.png)

</details>

<sub>All papers shown are published under CC BY 4.0. [Sources](docs/compare/README.md#원문과-라이선스)</sub>

## Getting started

### 1. What you need

- [Python](https://www.python.org/downloads/) 3.11 or later. 3.12 to 3.14 is recommended ([why](docs/usage.md#when-the-layout-differs-slightly-from-the-examples)).
- [Git](https://git-scm.com/downloads)
- An [OpenAI API key](https://platform.openai.com/api-keys), billed separately from a ChatGPT subscription. You can [try an example](#try-it-without-an-api-key) without one.

### 2. Install

**Windows** (PowerShell)

```powershell
git clone --depth 1 https://github.com/sapsalian/pdf-translator.git
cd pdf-translator
python -m pip install -e .
python -m pdf_translator --install-fonts ja
```

**macOS, Linux**

```bash
git clone --depth 1 https://github.com/sapsalian/pdf-translator.git
cd pdf-translator
python3 -m venv .venv && source .venv/bin/activate    # run "source .venv/bin/activate" in every new terminal
python -m pip install -e .
python -m pdf_translator --install-fonts ja
```

The last line downloads the fonts for Japanese (`ja`). Use the code of the language you want. Fonts you already have are skipped.

### 3. Translate

**Windows** (PowerShell)

```powershell
$env:OPENAI_API_KEY="your key"
python -m pdf_translator "C:\papers\paper.pdf" --to ja
```

**macOS, Linux**

```bash
export OPENAI_API_KEY="your key"
python -m pdf_translator ~/papers/paper.pdf --to ja
```

This writes `paper-ja.pdf` next to the original. It also writes `paper-ja.json`, which stores the translated text, so if a run stops halfway the next one does not ask for finished paragraphs again.

### Try it without an API key

The repository contains a few finished translations. Save [this paper](https://arxiv.org/pdf/2403.19399v3) in the `pdf-translator` folder as `2403.19399v3.pdf` and run the command below. The first page comes out in German.

```bash
python -m pdf_translator 2403.19399v3.pdf --to de --pages 1 --translations examples/translations/2403.19399.de.json
```

## Common commands

| To do this | Run |
|---|---|
| Translate into French | `python -m pdf_translator paper.pdf --to fr` |
| Translate pages 1–3 and 7 only | `python -m pdf_translator paper.pdf --to fr --pages 1-3,7` |
| Use a cheaper model (about $0.02, more awkward wording) | `python -m pdf_translator paper.pdf --to fr --model gpt-6-luna` |
| Choose the output file | `python -m pdf_translator paper.pdf --to fr -o result.pdf` |
| See all options | `python -m pdf_translator --help` |

Without `--to`, the target is Korean. You can also type `pdf-translator` instead of `python -m pdf_translator`. All options, language codes and solutions to common problems are in the [user guide](docs/usage.md).

## Before you use it

- **Scanned PDFs do not work.** You must be able to select the text with the mouse.
- **The text of the PDF is sent to OpenAI.** Do not use it on documents that must stay private.
- **Translations can be wrong.** Missing paragraphs and wrong numbers are caught automatically, but meaning is not checked. Compare important passages with the original.
- References, author details, program code and text inside figures stay as they are.
- It was built and tested on papers written in English. Translation quality was assessed for Korean only; for the other languages only the characters and layout were checked.
- Pages with tall formulas inside most sentences can end up with overlapping text. [All known limits](docs/usage.md#known-limits)

## Learn more

| Document | Contents |
|---|---|
| [User guide](docs/usage.md) | Every option, languages, fonts, troubleshooting, known limits |
| [How it works](docs/how-it-works.md) (in Korean) | Why PDFs are hard to translate, the approach, code structure, tests |
| [Translation quality](docs/quality.md) (in Korean) | How models were compared, and the results |
| [From v1 to v2](docs/history.md) (in Korean) | What changed since the first version, with comparison images |

## License

[AGPL v3](LICENSE)
