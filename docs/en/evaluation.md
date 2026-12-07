# Evaluation and improving accuracy

[Back to README](../../README.en.md)

## Comparing models
```powershell
seiton compare --gold-only        # score each model against the ground truth (fast)
seiton compare                    # also write a full report per model
```
`compare.html` shows theme accuracy, date accuracy, name similarity, sensitive-file detection and speed. The `mock` row is the baseline of keyword rules without an LLM.

## Making it smarter
1. Look at the mistakes in `compare.html`.
2. Decide how to fix them:
   - A blurry boundary between themes → add guidance to the theme notes in the system prompt.
   - The same kind of mistake again and again → add one example to the few-shot file (**never a file that is also in the ground truth**).
   - Something a keyword decides for sure → add it to `theme_keywords`.
3. Score again with `compare --gold-only` (a changed prompt or few-shot gets its own cache automatically).

Put your own changes in `.local` files ([settings](configuration.md)).

## Growing the evaluation set
Your ground truth lives in `eval/gold.local.jsonl` (never committed). `seiton gold-suggest` proposes candidates for images, scanned PDFs and zips; `seiton gold-suggest --review` opens a review page; and `seiton gold-suggest --adopt` adds the ones you marked `"confirmed": true`. A model's suggestion never enters the ground truth without your confirmation. Only local models are used, and possibly sensitive files are never proposed.

A public, synthetic sample set (35 files with gold answers) lives in [`samples/`](../../samples/README.md): `seiton compare --target samples/en --gold samples/en/gold.jsonl --gold-only` scores a model without any personal files (`--gold` takes the path of the gold data), and the English-locale scores of several local models are tabulated there.
