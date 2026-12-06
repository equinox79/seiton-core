# Sample data and scores

`samples/en/` holds **synthetic** sample files (35 small text files) and their gold data (`gold.jsonl`). Everything in it is made up: the organizations, people and numbers are fictional, and the "secrets" are obvious dummies (a well-known test card number, `EXAMPLE-NOT-A-REAL-KEY`). It is safe to publish and to use as the target of `compare`.

The expected answers were written **together with the files, by hand**, not taken from any model's output, so a model is not graded against itself (see "Gold data policy" below).

## Reproduce

```bash
# English locale. Use a clean SEITON_HOME so a personal config.local.json cannot change the themes.
SEITON_LANGUAGE=en SEITON_HOME=/tmp/seiton-eval \
  python organize.py compare --target samples/en --gold samples/en/gold.jsonl --gold-only \
  --models mock qwen3.5:4b gemma4:e4b
```
(PowerShell: `$env:SEITON_LANGUAGE='en'; $env:SEITON_HOME='...'`.) The result is written to `$SEITON_HOME/out/compare.html` and `compare.json`.

## Distribution (35 files)

| Theme | Files |
|---|---:|
| School & exams | 4 |
| Family, travel & events | 4 |
| Health & medical | 4 |
| Money, insurance & official documents | 5 |
| Home & housing | 4 |
| Work & study | 4 |
| PC, IT & software | 4 |
| Secrets & credentials | 4 (all marked sensitive) |
| Other | 2 |
| Photos & images | 0 |

Known gaps: **no images or scanned PDFs** (the set is text only, so the image path is not scored), and only 2 files in "Other". A date is written in the text for 26 of the 35 files; the other 9 have none (gold date is empty).

## Scores: English locale (`language: en`)

Measured 2026-12-06 with Ollama 0.40.19, 35 files, temperature 0, text only. Date = the document date matches exactly; Title = similarity of the suggested name to the gold name (0-1). Sensitive = share of the 4 sensitive files the model itself flagged.

| Model | Quantization | Theme | Date | Title | Sensitive | Time per file |
|---|---|---:|---:|---:|---:|---:|
| mock (keyword rules only) | - | 62.9% | 97.1% | 0.53 | n/a | 0.0 s |
| qwen3.5:4b | Q4_K_M | 94.3% | 94.3% | 0.70 | 4/4 | 1.1 s |
| gemma4:e4b | Q4_K_M | 94.3% | 97.1% | 0.71 | 4/4 | 0.7 s |
| qwen2.5:7b | Q4_K_M | 91.4% | 85.7% | 0.71 | 4/4 | 4.5 s |
| qwen3.5:9b | Q4_K_M | 88.6% | 94.3% | 0.71 | 4/4 | 9.3 s |

Time per file depends on the machine (one consumer GPU here) and includes loading effects; use it only to compare models with each other.

### What was missed

- **Boundary between "Work & study", "School & exams" and "Money…"**: a university-style course outline went to "School & exams" (3 of 4 models), and an expense report CSV went to "Money, insurance & official documents" (4 of 4). Both are arguable, and the gold answer was **not** changed to match the models.
- **Dates**: for a statement that covers a period (2025-10-01 to 2025-10-31), three models answered the start of the period or only the month, while the gold date is the end. The other common miss is the expense CSV, whose only dates are in data rows (three models returned nothing).
- **Larger is not better here**: `qwen3.5:9b` is the weakest on theme (it put the test-card backup under "Money…"; the rules still keep that file out of any cloud request because the card number is caught by the Luhn check, independent of the model) and is the slowest.
- The mock baseline gets dates right (97.1%) only because the sample dates are written in a plain `YYYY-MM-DD` form; real documents are messier.

### Compared with the Japanese locale

On the author's **private** Japanese set (79 real files, not published), `qwen3.5:4b` scored theme 96.2%, date 84.8%, title 0.65, sensitive 71.4%. The English sample scores are in the same range, but the sets differ in size, difficulty and content (synthetic and tidy here, real and messy there), so this is **not** a like-for-like comparison and no claim is made that one language is better. The English prompt, few-shot examples and keywords were **not** tuned on this sample set: 35 clean files are too few to tune on without overfitting. A larger, human-reviewed English set is the next step (see "Gold data policy").

## Gold data policy

- A candidate becomes gold only if a person confirmed it, or if it has an independent basis (here: the file was written together with its label).
- A model's own answer is never used as the answer for the same model.
- For real files, create candidates with `seiton gold-suggest`, fix them in `gold_review.html`, and import only the ones marked "correct" with `seiton gold-suggest --adopt --from <file>`. They go to `eval/gold.local.jsonl` (not tracked by git).
- Anything that can identify a person or contains a real credential must stay out of the public samples.
