# Calling it from other software (Python API, child process, compatibility)

[Back to README](../../README.en.md)

The engine is `dlorg/api.py`; other software should use only that. Plans are the common input and output. Four ways to call it:

| Way | Good for | Where |
|---|---|---|
| `dlorg.api` from Python | Python apps | this page |
| Child process (`seiton ... --json`) | any language | this page |
| Local HTTP API (`seiton serve`) | Tauri, C#, a long-running helper | [serve.md](serve.md) |
| MCP server (`seiton mcp`) | Claude and other AI | [mcp.md](mcp.md) |

## From Python
```python
from dlorg import api
plan = api.plan(r"C:\Users\me\Downloads", model="qwen3.5:4b")   # a dict
api.save_plan(plan, "plan.json")
res = api.apply_plan(plan)                    # dry run; api.apply_plan(plan, execute=True) to move
api.undo(res["log"])                          # pass the log of an execute=True run
```
To judge only a few chosen files without scanning the folder, use `api.plan_files(root, files, model=...)`.

When the user corrects a proposal, record it with `api.record_correction(plan, path, {"theme": ..., "title": ..., "doc_date": ...})` (only the fields that changed; settings are not touched. Building and adopting candidates: [learning from corrections](configuration.md#learning-from-corrections-seiton-learn)).

Progress and cancelling (for a GUI):
```python
import threading
stop = threading.Event()                              # call stop.set() from another thread to cancel
plan = api.plan(root, model="qwen3.5:4b", cancel=stop,
                on_progress=lambda done, total, current: print(done, total, current))
if plan["cancelled"]:                                 # the unjudged ones (plan["llm_unfinished"]) have action "review"; apply leaves them alone
    ...                                               # planning again with the same settings reuses the cache for what is already judged
for ev in api.plan_iter(root, model="qwen3.5:4b"):    # streaming version, one event per file
    if ev["event"] == "progress": ...                 # {"done", "total", "current"}
    else: plan = ev["plan"]                           # finally {"event": "done", "plan": ...}
```
To plug in your own judge (LLM), see [models](models.md#plugging-in-your-own-backend-from-python).

## From any language (child process)
Run a child process and read the JSON on stdout (`--json`; human-readable progress goes to stderr):
```powershell
seiton plan --json -
seiton apply plan.json --json             # dry run
seiton apply plan.json --execute --json
seiton undo out\apply_log_<time>.csv --json
```
The shapes are `schema/plan.schema.json`, `schema/result.schema.json` and `schema/run.schema.json`. Without Python, `seiton.exe` ([install](install.md#the-exe-no-python-needed)) takes the same arguments and returns the same exit codes.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Success (items left alone are not failures) |
| 1 | Partial failure (some moves failed / some files could not be restored), or an unexpected error in `run` |
| 2 | Usage error |
| 3 | Input or settings error (unreadable plan/log/folder, provider misconfigured). With `--json`, stdout gets `{"error": {"code": 3, "message": "..."}}` |
| 4 | Could not reach the LLM (every query failed; the plan is still written). When the check before querying already finds the LLM unavailable, the rules alone are used and the code is 0 (see [When the LLM is not available](#when-the-llm-is-not-available-rules-only)); `--require-llm` keeps the old behaviour |
| 5 | Sending to a cloud LLM was not confirmed (nothing was sent) |
| 130 | `plan` was interrupted with Ctrl+C. The first press stops after the current file and writes the plan so far (`cancelled: true`); the second quits at once. Unjudged files are `review`, which `apply` leaves alone |

## Compatibility promise (what other software may rely on)
- **`schema_version`**: `1` for plans and for `apply` / `undo` results, `2` for scheduled-run records (`run`). A version the reader does not support is an **input error (exit code 3; `error` under `--json`; an error response from `serve`)**; it is never interpreted silently.
- **When the version is bumped**: only when the meaning or type of an existing field changes, or a field is removed. **Adding** fields or values does not bump it. Readers should ignore fields and values they do not know.
- **Public values are never renamed (additions only)**: `action` (`keep` / `delete_candidate` / `review`), `name_source` (`rule` / `llm`), exit codes, and error `code`s. Human-readable text (`reasons`, `message`, reports) is not a contract and varies with language and version.
- **Plan freshness (the contract with whoever executes)**: each file entry carries the `size` and `modified` (date) at planning time; `sha256` is included for files hashed during duplicate detection. Right before moving, `apply` checks them against the current file and **leaves mismatches alone, returning them in `skipped` with a reason**. Another executor should do the same check, so an old plan never moves a newer file.
- **When the caller moves files itself (the move pairs)**: the `moves` of a dry-run `apply` (CLI `apply --json`, HTTP `POST /apply`, Python `api.plan_moves()`) — `kind` (`organize` / `quarantine`), `src`, `dst`, `size` — is the list of pairs that are safe to move. Out-of-range, overwriting, review, sensitive and stale entries are already removed and listed in `skipped` with a reason. Use this list and the freshness check above when moving with your own undo history.
- **Destination layout**: `apply.dest_template` (per profile: `profiles.<name>.dest_template`) sets the folders inside `_organized`. Default `{year}/{theme}`; available fields `{year}` `{theme}` `{category}` (e.g. `{theme}/{year}`, `{category}`). `..` or absolute paths are config errors (exit code 3). A plan made with a non-default layout carries `dest_template`.
- **Evidence for proposed names (`evidence`)**: entries named by the LLM (`name_source` = `llm`) carry the result of a **code check** of whether the proposed date and words actually appear in the text (`checked`, `date` = `{value, found, offset, excerpt}`, `terms` = per word `{text, found, offset, excerpt}`; `offset` is the character position in the text given to the LLM). Files with no text (images, scans) get `checked: false`. A date not found in the text is also noted in `reasons`. The name itself is not changed, so how to show confidence or ask for review is up to the caller (words are often paraphrased, so a missing word is not added to `reasons`).
- **Whether the content could be read (`content`)**: entries for files directly in the target carry `content`, the result of reading their text (files inside subfolders and folder entries do not). Callers can use it to show "the content could not be read". See [Reading content](#reading-content-formats-encodings-ocr) below.

## When the LLM is not available (rules only)
So that a plan can be made with zero setup (Ollama not installed or not running), `plan`, `run`, `serve`, MCP and the Rust version check the LLM once before querying (for Ollama, `/api/tags`, including whether the model is there; the wait is `schedule.health_timeout_sec`, default 3 seconds). If it is not available, nothing is queried and **only the rules (keywords) are used** (#34).
- The plan carries `llm_unavailable` (why) and `llm_offline` (how many files were judged by the rules only). Neither is present when the LLM was available, so such plans look exactly as before. The affected entries get "Judged by the rules only, because the LLM was not available" in `reasons`, and the HTML report shows a notice at the top.
- Cached answers are still used (counted in `llm_targets`, not in `llm_offline`).
- The exit code is 0 (the CLI prints a note to stderr). `run` writes the reason into the target's `reason` and the status stays `ok`.
- **To keep the old behaviour (fail when the LLM is not available)**: `--require-llm` on the CLI, or `"llm": {"require": true}` in the settings. Then nothing is checked, every query is tried, and if all fail the exit code is 4; `run` does nothing and is `skipped`.
- Cloud providers are not checked (no access to the destination just to check). `compare` always needs the LLM, so it never scores a rules-only plan.
- Accuracy drops to the rules-only baseline (like `--model mock`). Start Ollama and plan again to let the LLM decide themes and names.

## Reading content (formats, encodings, OCR)
Text extraction is owned by the core (`dlorg/extract.py`; `extract.rs` in the Rust port). Applications embedding it should use the plan's `content` instead of keeping their own reader.

| `content.status` | Meaning | Examples |
|---|---|---|
| `text` | Text was read | text files, Office, PDFs with text |
| `listing` | Only a list of the contents was read | zip (names of the first 40 entries) |
| `empty` | A readable format with no text | scanned PDFs, empty files |
| `image` | An image; no text | shown to the model as an image only with `--images` |
| `unsupported` | The content is not read; judged by name and extension only | `.exe`, `.doc` (legacy), app-specific formats |
| `error` | Broken (`reason: broken`) or could not be opened (`reason: io`) | a "docx" that is not a zip |
| `unavailable` | The library needed to read it is not installed (`reason` names it) | a PDF without pypdf |

- **Formats read**: text (`.txt .md .csv .json .xml .log .html .htm .ics .vcf .yaml .yml`), Office (`.docx .xlsx .pptx .xlsm`), PDF (first two pages), zip (list of names). Only the first `llm.text_chars` characters (default 900) are read. From Python, `extract.formats()` returns the list, including which tools are available right now (PDF text and rendering, image resizing).
- **Encodings** (text formats; the result is in `content.encoding`): UTF-8 with BOM (`utf-8-sig`) and UTF-16 with BOM (`utf-16-le` / `utf-16-be`), then BOM-less UTF-16 (mostly ASCII text), then UTF-8, then cp932 (Shift_JIS); otherwise UTF-8 with invalid bytes dropped (`unknown`). **If the read limit cuts the last character in half, that character is dropped**, so truncated UTF-8 is never mistaken for Shift_JIS and garbled.
- **There is no OCR.** Images and scanned PDFs are shown **as images** to a model that can read images, only with `--images` (API: `images=True`). Rendering the first page of a scanned PDF needs the `images` extras (pypdfium2 + Pillow) or PyMuPDF. The Rust port does not render the page; it takes the largest image placed on the first page (JPEG, and gray, RGB, CMYK or 1-bit black and white). CCITT, JBIG2 and JPEG 2000 images cannot be taken out, so those files are judged without an image. Whether to add local OCR is undecided.
