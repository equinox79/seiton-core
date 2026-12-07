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
| 4 | Could not reach the LLM (every query failed; the plan is still written) |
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
