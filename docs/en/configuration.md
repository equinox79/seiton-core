# Settings (your own settings, language)

[Back to README](../../README.en.md)

## Your own settings (kept out of git)
Personal files use a `.local` name and are never committed or bundled, and they **take precedence over the bundled defaults** when present. Where they live is described in [Where things live](install.md#where-things-live).

| Bundled default | Your own (local only) | How it overrides |
|---|---|---|
| `dlorg/data/config.json` | `config.local.json` | Only the keys you write. Themes you list in `theme_keywords` are **checked first** (earlier entries win) |
| `dlorg/data/prompts/system.md` | `prompts/system.local.md` | Replaces the whole file |
| `dlorg/data/prompts/fewshot.jsonl` | `prompts/fewshot.local.jsonl` | Replaces the whole file |
| `dlorg/data/eval/gold.jsonl` | `eval/gold.local.jsonl` | Replaces the whole file |

Common things to change in `config.local.json`: `models` (the first is the default), `providers` ([models](models.md)), `themes` and `theme_keywords`, `targets` and `profiles` ([usage](usage.md#targets-and-profiles)), `apply`, `language` (below) and `detectors`.

## Language
Set the language of the classification side in `config.local.json` or with an environment variable:
```json
{"language": "en"}
```
```powershell
$env:SEITON_LANGUAGE = "en"
```
`ja` (default) and `en` are bundled. Choosing `en` switches the **theme list, keyword dictionary, special theme names (`roles`), LLM output kinds (`kinds`), system prompt, few-shot examples, evaluation set, and folder names** (`_organized` instead of `_整理済み`) to English from `dlorg/data/locales/en/`. Your personal files (`prompts/system.local.md`, `config.local.json`, ...) always win over the bundled ones.

What else follows the language: the CLI messages (progress, errors, `--help`, skip reasons, the cloud-send confirmation), the HTML reports and CSV headers, the rule-based reasons written into plans, the `message` of `serve` API errors (the `code` is the same), the framing of what is sent to the LLM ("File name:", "Content (beginning):" …, and the schema descriptions), and the `gold-suggest --review` page. Folders made under another language are never scanned again after you switch.

To add a language, copy `dlorg/data/locales/en/` to `dlorg/data/locales/<code>/` and translate it. Keep these consistent (the test suite checks them): every theme in `roles`, `theme_keywords`, `rules.never_delete_themes`, the few-shot answers and the evaluation set must be in `themes`, and every `kind` must be in `kinds`.

CLI messages come from `dlorg/messages.py` (add a dictionary there for a new language; a test checks that the keys and placeholders match). If you have a personal `config.local.json` (`themes`, ...), it takes precedence over the English data; to try English cleanly, point `SEITON_HOME` at an empty folder.

**Not translated yet:** the descriptions in the OpenAPI document (`/openapi.json`) are Japanese.
