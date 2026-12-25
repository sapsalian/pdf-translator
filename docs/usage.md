# User guide

[한국어](usage.ko.md)

New here? Start with [Getting started](../README.md#getting-started) in the README. This page covers the details you may need after installing.

- [Options](#options)
- [Files it creates](#files-it-creates)
- [Models and cost](#models-and-cost)
- [Languages](#languages)
- [Fonts](#fonts)
- [Using it without the API](#using-it-without-the-api)
- [Troubleshooting](#troubleshooting)
- [Known limits](#known-limits)

The examples below use the short name `pdf-translator`. It is the same as `python -m pdf_translator`.

## Options

```
pdf-translator paper.pdf [options]
```

| Option | Meaning | Default |
|---|---|---|
| `--to ja` | Target language, as a code from [Languages](#languages) | `ko` |
| `-o result.pdf` | Output file | `NAME-LANG.pdf` next to the original |
| `--pages 1-3,7` | Translate only these pages. The other pages stay in the result untranslated | all |
| `--model gpt-6-luna` | OpenAI model to use | `gpt-6.1-terra` |
| `--effort low` | Reasoning effort of the model (`none`, `low`, `medium`, `high`) | the lowest the model allows |
| `--install-fonts ja` | Download the fonts for this language and stop. `all` means every language | |
| `--export source.json` | Save the text to translate, paragraph by paragraph, and stop | |
| `--translations translated.json` | Use the translations in this file instead of the API | |
| `--pseudo` | Test the layout with filler text, without the API | |

Messages are shown in Korean on a Korean system and in English everywhere else. To choose, set the environment variable `PDF_TRANSLATOR_UI` to `en` or `ko`.

## Files it creates

Translating `paper.pdf` into Japanese creates two files in the same folder.

- `paper-ja.pdf`: the translated paper.
- `paper-ja.json`: the translation of each paragraph and the glossary. When you run the command again, paragraphs in this file are not sent to the API. Only paragraphs whose original text has changed are translated again.

**To correct a translation yourself**, edit the paragraph in `paper-ja.json` and run the command below. It rebuilds the PDF with your text, without using the API. Keep marks such as `{{1}}…{{/1}}` and `{{m1}}`: they hold the place of formatting and formulas.

```bash
pdf-translator paper.pdf --to ja --translations paper-ja.json
```

**To translate from scratch**, for example after switching models, delete this file and run the command again.

## Models and cost

Cost of translating one 26-page paper (prices of December 2026).

| Model | Cost | Notes |
|---|---|---|
| `gpt-6.1-terra` (default) | about $0.17 | The best balance of cost and quality |
| `gpt-6-luna` | about $0.02 | Few serious errors, but a lot of awkward wording |

The number of tokens actually used is shown at the end of each run. How the models were compared, and how others did, is in [Translation quality](quality.md) (in Korean).

## Languages

| Code | Language | Code | Language | Code | Language |
|---|---|---|---|---|---|
| `ko` | Korean | `es` | Spanish | `el` | Greek |
| `ja` | Japanese | `pt` | Portuguese | `ar` | Arabic |
| `zh` | Simplified Chinese | `it` | Italian | `fa` | Persian |
| `zh-TW` | Traditional Chinese | `pl` | Polish | `he` | Hebrew |
| `en` | English | `tr` | Turkish | `hi` | Hindi |
| `de` | German | `ru` | Russian | `th` | Thai |
| `fr` | French | `uk` | Ukrainian | `vi` | Vietnamese |

How much was checked depends on the language.

- **Korean**: whole papers in different formats were translated and checked, and translation quality was assessed.
- **Japanese, German, Arabic**: one whole paper was translated to check characters and layout. Translation quality was not assessed.
- **The other 17**: the first 3 pages of one paper were translated to check characters and layout. Translation quality was not assessed.

Only papers written in English were used as originals.

Thai needs a dictionary to split words. Install with `python -m pip install -e ".[thai]"`.

## Fonts

`--install-fonts` downloads the open fonts (Noto, Tinos) that the language needs and your computer does not have. They come from Google Fonts and are stored in `.pdf-translator/fonts` in your home folder. Korean takes about 28 MB, all languages about 126 MB. To use another folder, set the environment variable `PDF_TRANSLATOR_FONTS` to its path.

You can also skip this step: if your computer has a font that works, it is used. When the preferred body font is missing, the result can look different from the original, and a message tells you so.

## Using it without the API

You can put in translations made by a person or by another translator.

```bash
pdf-translator paper.pdf --export source.json                       # 1. extract the paragraphs
# 2. translate each paragraph in source.json and save the result as translated.json; keep the paragraph ids and the {{…}} marks
pdf-translator paper.pdf --to ja --translations translated.json     # 3. build the translated PDF
```

To see only how the layout of your PDF turns out, use `--pseudo`. It fills the pages with meaningless text. It works with `ko`, `ja`, `zh`, `de`, `ru`, `ar`, `hi` and `th`.

## Troubleshooting

| What you see | What to do |
|---|---|
| The command `pdf-translator` is not found | Run `python -m pdf_translator` instead. On macOS and Linux, run `source .venv/bin/activate` first. |
| `The environment variable OPENAI_API_KEY is not set` | The key has to be set again in every new terminal. To keep it on Windows, run `setx OPENAI_API_KEY "your key"` once and open a new terminal. |
| An `insufficient_quota` error | Your OpenAI API balance is empty. It is charged separately from a ChatGPT subscription. |
| `No text to translate was found` | The PDF is a scan. Files that went through text recognition (OCR) may not work well either. |
| `No … font found` | Run the `--install-fonts` command shown in the message. |
| `paragraphs left in the original language` | Run the same command again. Only those paragraphs are requested again. |
| `some text did not fit on page …` | The translation is too long for that page. Shorten it by [editing the translation](#files-it-creates). |

### When the layout differs slightly from the examples

The result depends a little on the version of PyMuPDF, the library that reads the PDF. Development and checks used 2.3. As of December 2026, 2.x does not install on Python 3.15 and 1.28 is installed instead. Everything still works, but in a comparison of 14 papers, 2 had slightly more overlapping characters. Python 3.12 to 3.14 does not have this difference.

If the problem remains, open an [issue](https://github.com/sapsalian/pdf-translator/issues) with the source of the PDF and the page number.

## Known limits

**What is not translated**

- Scanned PDFs are not supported.
- Program code, pseudocode (Algorithm), references, author details, text inside figures and example sentences inside tables stay as they are.

**Layout**

- On pages with tall formulas in most sentences, such as proof appendices of two-column IEEE papers, characters can overlap, and short English text on the same line as a formula can stay untranslated.
- A formula inside a sentence cannot be broken across lines.

**Copying and searching**

- Near formulas with large symbols, invisible characters of the original can remain and show up when you copy or search.
- In Arabic, Hindi and Thai, copied words can come out slightly wrong in some PDF viewers.

**Checks**

- The automatic checks cover layout, missing text, numbers, brackets and formatting marks. They do not catch wrong translations.
