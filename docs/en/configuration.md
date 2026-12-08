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

## Writing the keyword dictionary (guidelines and checking)
`theme_keywords` maps a theme to a regular expression (keywords joined with `|`). The order of judgment:
1. If the **file name or path** matches, that theme wins (**themes listed earlier win**).
2. Otherwise the **text** (files directly in the target only): the theme with the most matches, but only with **two or more** matches (one is enough for the sensitive theme).
3. If still undecided, the meaning is left to the LLM.

Guidelines for a good dictionary:
- **Match only what is certain** (precision first). A rule that files things wrongly is worse than no rule. Prefer words that never miss over broad ones.
- **Split the work between rules and the LLM.** Rules are for what is certain (extensions, fixed sender names, exact words); leave judging meaning to the LLM.
- **Use words that really appear in your folders** (e.g. the exact title of your electricity bill, not "invoice-like things").
- **Start narrow and widen.** Begin with one theme and a few words; add more after seeing what they match.
- **Score after adding.** Compare `compare --gold-only` with the previous numbers and revert if it drops ([evaluation](evaluation.md)).
- Very short keywords match unrelated names easily; check their examples with the checker below.

**Checking (`seiton rules-check`)**: applies the current dictionary to the files in a folder and shows the following, moving nothing and using no LLM.
```powershell
seiton rules-check                       # the default target (Downloads); change it with --target
seiton rules-check -v                    # show everything
seiton rules-check --json > check.json   # machine-readable (stdout is only JSON)
```
- Per theme, how many files are decided by path and by text; per keyword, its hits (path and text counts, with examples)
- **Keywords that match no file** (check whether to remove them or whether they are written wrongly)
- **Files whose path matches more than one theme** (the earlier theme wins; these depend on the order)
- **Words common in the names of files the rules do not decide** (keyword candidates; only words in two or more files. Do not add them blindly; check that they should match)

**Adding words only (`theme_keywords_extra`)**: writing a theme into `theme_keywords` in `config.local.json` makes that theme be checked **first** (it changes the order). To add words without changing the order, use this instead:
```json
{"theme_keywords_extra": {"Health & medical": ["chiropractor", "physio"]}}
```
The words are appended to the end of each theme's regular expression as `|chiropractor|physio` (they are regular expressions; themes not in the dictionary are ignored). `learn --adopt` below writes here too.

## Learning from corrections (seiton learn)
Record corrections to proposals and build **candidates** from them. Settings are never changed silently; only what a person confirmed is written into your own settings.
```powershell
# 1. Record a correction (the right theme / title / date for one plan entry); appended to learn\corrections.local.jsonl
seiton learn --record out\plan.json --path "neighborhood_circular.pdf" --theme "Home & housing" --title "circular"
# 2. Build candidates (learn\candidates.local.jsonl, confirmed: false). --target is the folder holding the ground-truth files
seiton learn
# 3. Open the candidates and set "confirmed": true on the right ones
# 4. Adopt (confirmed ones only), then score with compare --gold-only and compare with before
seiton learn --adopt
```
- **Keyword candidates**: words in the names of files whose theme was corrected (words that already match the dictionary, meaningless-name words, and words that corrections send to different themes are left out). The rules-only judgment on the ground truth is compared before and after adding the word; **words that make answers wrong (`broken`) are not adopted**. They are written to `theme_keywords_extra`.
- **Few-shot candidates**: corrections with text become examples in the LLM prompt, written to `prompts/fewshot.local.jsonl` (if it does not exist, the bundled examples are copied first; the prompt version changes, so the LLM cache switches too). **Files in the ground truth are never added** (that would inflate the score).
- Sensitive files (marked `sensitive` in the plan, or corrected to the sensitive theme) have no text recorded and never become few-shot candidates. Records and candidates are personal (`*.local.*`) and never committed or bundled.
- From other software, record with `api.record_correction(plan, path, {"theme": ...})` ([integration](integration.md#from-python)).

## Natural-language rules (rules_text)
Judgments with fuzzy boundaries that keywords cannot settle can be given to the LLM as written rules, in `config.local.json`:
```json
{"rules_text": ["Neighborhood association papers go to \"Home & housing\"",
                "For receipts, use the payment date in the file name, not the issue date"]}
```
- The rules are appended to the end of the system prompt as a bulleted list under a heading, which tells the model to follow them when they conflict with the instructions above.
- **Which to use**: put what can be said for certain (fixed words, sender names) in the [keyword dictionary](#writing-the-keyword-dictionary-guidelines-and-checking), and judgments that need meaning in natural-language rules. Keywords are decided before the LLM, so they win over rules.
- Changing the rules changes the prompt version, so the LLM cache switches too. With no rules, the prompt does not change at all.
- **They are never sent to cloud models** (same as personal prompts); they apply to local models only.
- They have no effect on `--model mock` (keyword rules only).
- After adding rules, score with `compare --gold-only` and compare with before. Small models may miss instructions when the rules get long; keep them short, one per line.
- The Rust port handles them the same way.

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
