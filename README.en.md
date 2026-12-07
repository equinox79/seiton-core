# Seiton-core — tidy up a messy pile of files with a small local LLM

<p align="center"><img src="docs/images/eyecatch.en.webp" alt="Seiton-core: messy files in a Downloads folder (IMG_0234.jpg, Download (1).pdf, ...) become dated, descriptive names in tidy folders (Documents / Photos / Invoices)" width="100%"></p>

[日本語](README.md) | English

Seiton-core tidies **any folder where files pile up without order**: Downloads, Desktop, an inbox or a scratch folder. It scans the folder, asks a **small local LLM** (Ollama by default) about the files that plain rules cannot classify, and produces an organizing plan: which folder each file belongs in, a better file name, and what looks safe to delete.

- `plan` **never changes any file.** It only writes a report (HTML / CSV) and a plan JSON.
- `apply` lists what it would do by default (dry run). Files move only with `--execute`, and `undo` puts them back.
- The engine is `dlorg/api.py`; other software should call only that. `organize.py` is a small bundled CLI.
- **The LLM is never involved in deciding what to delete.** Delete candidates come from rules only (exact duplicates by SHA-256, partial downloads, stale installers, empty folders, and so on). Important documents are protected from deletion.

> **Language note.** The file-classification side is fully switchable to English (themes, prompts, few-shot examples, keywords, folder names; see [Language](#language)). The CLI messages (progress, errors, `--help`, skip reasons, the cloud-send confirmation) follow the language too; the HTML reports and CSV headers follow it too. The reasons written into plans (the rule-based ones) follow it as well. The organized folder's name follows the language too (`_整理済み` for `ja`, `_organized` for `en`; the quarantine folder is `_to_delete` in both), and folders made under another language are never scanned again after you switch. The `message` of `serve` API errors follows the server's language too (the `code` is the same). The framing of what is sent to the LLM ("File name:", "Content (beginning):" …, and the schema descriptions) and the `gold-suggest --review` page follow it too. Only the descriptions in the OpenAPI document (`/openapi.json`) are currently **in Japanese**.

## How it works
| Part | What it does |
|---|---|
| Rules (`dlorg/rules.py`) | Duplicates, empty folders, driver folders, stale installers, partial downloads, browser "(1)" copies, date-prefix normalization, protection of important documents |
| LLM (`dlorg/llm.py`) | Only for files the rules cannot decide (meaningless name or unknown theme). One file at a time, it returns `theme / document date / title / is it sensitive` as JSON |
| Knowledge (`dlorg/data/config.json`, `dlorg/data/prompts/`) | Theme list, keyword dictionary, naming rules, few-shot examples |
| Evaluation (`dlorg/data/eval/gold.jsonl`) | Ground truth used to score models. The bundled file is a dummy; build your own from your files |

## Before you use it (please read)
- **This tool moves files. Use it at your own risk.** Before the first `--execute`, back up anything important and read the `apply` dry-run list. `undo` restores files, but not, for example, when another file has since been put in the original place.
- `plan` and the dry run change nothing. The LLM never decides deletions, and delete candidates are moved to `_to_delete`, not erased.
- **Not verified against real services:** OpenAI-compatible servers (LM Studio, llama.cpp, ...) and Claude (cloud) have not been exercised against the real services (the tests substitute the network layer). Check the `plan` output first when you use them.
- **License note:** the code is MIT. The dependencies are permissively licensed: pypdf (BSD) reads PDF text, and pypdfium2 (Apache-2.0 / BSD) with Pillow (HPND) shrink images and render scanned PDFs. [PyMuPDF](https://pymupdf.readthedocs.io/) (AGPL-3.0 or commercial) is **optional**; if you `pip install pymupdf` it is used in preference. **If you distribute a build that bundles PyMuPDF, AGPL terms apply to it.** The released `seiton.exe` does not bundle it.

## Supported platforms
- **Windows**: the main target; used for real, and CI (tests, package, exe) passes here.
- **Ubuntu / macOS**: the test suite passes in CI (Python 3.10 and 3.12); not yet used extensively in practice. Personal files and output live under `~/.local/share/seiton-core`, and the default target is `~/Downloads`.
- Windows-only: `register_task.ps1` (Task Scheduler; elsewhere call `seiton run` from cron or launchd), `build_exe.ps1` / `dist\seiton.exe`, auto-opening the review page, and the `.lnk` protection of the `desktop` profile.
- The tool itself is plain Python (3.10+). The examples below are written in PowerShell style, but the `pip` and `seiton` commands are the same on every OS. **Quick start on macOS / Linux:**
```bash
git clone https://github.com/equinox79/seiton-core && cd seiton-core
python3 -m venv .venv && source .venv/bin/activate # a virtual environment (see the note below)
pip install .                                      # installs the `seiton` command
ollama pull qwen3.5:4b
seiton plan --model qwen3.5:4b --json plan.json    # plan for ~/Downloads; changes nothing
seiton apply plan.json                             # dry run (list only); nothing moves until you add --execute
SEITON_LANGUAGE=en seiton plan --model mock        # how to set an environment variable in bash
```
> **If you see `error: externally-managed-environment`:** Debian, Ubuntu and similar systems block `pip install` into the system Python (PEP 668). Do not use `--break-system-packages`; install inside a virtual environment as above (`python3 -m venv .venv`, then `source .venv/bin/activate`, then `pip install .`). If it says `ensurepip is not available`, run `sudo apt install python3-full python3-venv`. In later sessions, run `source .venv/bin/activate` first.
> If you only want the command, [pipx](https://pipx.pypa.io/) is simpler: `sudo apt install pipx && pipx ensurepath`, then `pipx install .` (with MCP: `pipx install ".[mcp]"`). It creates the virtual environment for you.

## Install
```powershell
pip install .              # installs the `seiton` command (default config and prompts are bundled)
pip install -e ".[dev]"    # for development (adds pytest, jsonschema)
pytest                     # runs without Ollama (uses a mock model)
seiton --version
```
For the local LLM:
```powershell
pip install -r requirements.txt   # pypdf (PDF text), pypdfium2 + Pillow (images)
ollama pull qwen3.5:4b     # or any model listed in "models" of config.json
```

A single-file `dist\seiton.exe` (about 70 MB, no Python needed) is attached to each GitHub Release (pushing a `v*` tag runs `release.yml`, which builds it and attaches `seiton.exe` and `SHA256SUMS.txt`), or you can build it yourself with `.\build_exe.ps1`. The exe is **unsigned**, so antivirus software may flag it; check the hash or build it yourself if in doubt. The distributed exe does not contain PyMuPDF (AGPL). It behaves exactly like `python organize.py`, so it can be used as, for example, a sidecar of a desktop app. Ollama is not bundled.

**Where things live.** When you run from a git clone, output goes to `out\` in the repository and personal files (`*.local.*`) sit in the repository root. With `pip install` or the exe, both live under `%LOCALAPPDATA%\Seiton-core`. Setting the environment variable `SEITON_HOME` overrides both; `--out` overrides the output folder only.

- On Linux / WSL / macOS with `pip install`, output goes to `~/.local/share/seiton-core/out` (under `XDG_DATA_HOME` if set).
- `plan` ends by printing the report paths (HTML/CSV) and the output folder; check there if you lose track.
- Output contains every file name from your folders, so the default is a fixed location rather than the current directory or the target folder.
- To open WSL output in a Windows browser, browse to `\\wsl.localhost\<distro>\home\<user>\.local\share\seiton-core\out\` or use `wslview <html path>`.

## Usage
After `pip install -e .` (or `pip install .`) you can type **`seiton ...`** instead of `python organize.py ...` everywhere below.
```powershell
seiton plan --model qwen3.5:4b                    # plan for the default target (Downloads); writes HTML/CSV into out\
seiton plan --model mock                          # no LLM; keyword rules only (for a quick check)
seiton plan --target "%USERPROFILE%\Downloads" "%USERPROFILE%\Desktop"   # several folders
seiton plan --images                              # also show images / scanned PDFs to the model (slow)
seiton plan --json plan.json                      # also save the plan JSON
seiton plan --verbose                             # also show the file being judged, and every file's decision, destination and reasons
seiton apply plan.json                            # dry run: list what would move
seiton apply plan.json --verbose                  # list every move and skip (normally truncated at 50 / 30)
seiton apply plan.json --execute                  # actually move (writes a log CSV)
seiton undo out\apply_log_<time>.csv              # put everything back
seiton compare --gold-only                        # score models against your ground truth
```
**Always read the dry-run list of `apply` before the first `--execute`.** Files modified in the last 7 days, sensitive files, and "needs review" items are left alone, and anything that changed after the plan was made is skipped automatically.

## Models and providers
`--model` accepts:

| Value | Meaning |
|---|---|
| `qwen3.5:4b` | A plain name is an Ollama model |
| `lmstudio/<model>` | An OpenAI-compatible server (LM Studio, llama.cpp, vLLM) defined under `providers` |
| `claude` | The Anthropic provider with its default model (`claude-haiku-5-5`) |
| `mock` | No LLM; keyword rules only |

Add your own server in `config.local.json`:
```json
{"providers": {"llamacpp": {"type": "openai", "base_url": "http://127.0.0.1:8080/v1", "models": ["my-model"]}}}
```

### File-type detectors for files without a useful extension (optional)
By default a file with no extension, or an unknown one, is categorized as "other". Put `"detectors": ["signature"]` in `config.local.json` to recognize PDFs, images, zips and the like from their first bytes (no dependencies). `"detectors": ["signature", "magika"]` also asks [Magika](https://github.com/google/magika) (`pip install seiton-core[magika]`; it pulls in the ONNX runtime, so it is not part of the core). Detectors are tried in order, and one that is not available is reported once and skipped. Files whose extension already decides the category, and the extension itself, are never changed. Your own detector can be added to `REGISTRY` if it satisfies `dlorg.detect.Detector` (`detect(path) -> ".png" etc. / None`).

### Plugging in your own backend (from Python)
Anything that satisfies the `dlorg.llm.Judge` Protocol can be used as the judge: `health()`, `classify(name, mtime_date, cat, text, image_b64=None)`, `capabilities()`, plus `name` / `label` / `spec` / `is_cloud`. `classify` must not raise on broken JSON; it falls back to the "other" theme and returns `_json_ok=False`.
`capabilities()` returns `Capabilities(structured_output, images, timeout_sec, repair_parse)`. `structured_output` says how far the server can enforce the JSON shape (`json_schema` / `tool` / `json_object` / `none`). An OpenAI-compatible server that rejects `json_schema` is downgraded to `json_object`, then to `none`. Even with `none`, the repair parser (`parse_judgement`) picks the first `{…}` out of output that has extra text around it.

### Safeguards when files leave your machine
A pile of loose files (Downloads and the like) holds personal data and credentials, so **any provider whose host is not loopback is treated as cloud**, with these limits:

- It must be enabled explicitly (`providers.<name>.enabled: true`). The default is local only.
- Files that may be sensitive (theme "Secrets & credentials", card numbers, password words) are **never sent**.
- Images are sent only if `allow_images` is true for that provider.
- The first use prints exactly what will be sent and asks for consent (`--allow-cloud` skips the question for unattended runs; it still never sends sensitive files).
- Cloud requests use the **public** prompts only, never your personal `*.local.*` prompts.
- The API key is read only from an environment variable (`api_key_env`). An `api_key` written in a config file is an error, and error messages redact the key.

## Targets and profiles
- `--target` takes several folders (`plan` and `run`). Without it, `targets` in `config.json` is used (default target: Downloads; any folder works). `%USERPROFILE%` and `~` are expanded.
- A folder named **Desktop** automatically gets the `desktop` profile: shortcuts (`.lnk`, `.url`) are never moved and top-level folders are left untouched, so only loose files on the desktop are organized. Everything else uses `default`.
- Override targets and profiles in `config.local.json`:
  ```json
  {"targets": ["%USERPROFILE%\\Downloads", {"path": "D:\\Inbox", "profile": "desktop"}],
   "profiles": {"desktop": {"keep_ext": [".lnk", ".url", ".psd"], "keep_folders": true}}}
  ```
- With several targets, `plan --json -` prints an array (one plan per target); with one it prints an object.

## Scheduled runs
**Scope**: deciding when to run (schedules, folder watching, at startup) belongs to the host application, not to the core. `seiton run` and `register_task.ps1` are accessories for people using the CLI on its own (the core API, `serve` and MCP have no scheduler).

```powershell
seiton run                                  # plan -> dry run -> HTML report. Never moves files
.\register_task.ps1 -DryRun                 # show what would be registered in Task Scheduler
.\register_task.ps1                         # register a daily 09:00 task (-At, -Target, -Unregister)
```
- **It never moves files on its own.** `run` writes the plan and a dry-run list; you review the report and run `seiton apply "<plan>" --execute` yourself.
- If the LLM is not running or another run is still in progress, it does nothing and records why (exit code 0).
- Results are in `out\`: `latest.html`, `last_run.json` (`schema/run.schema.json`), `run_history.jsonl`, and `runs\<time>\` (the newest 30 are kept).

## Language
Set the language of the classification side in `config.local.json` or with an environment variable:
```json
{"language": "en"}
```
```powershell
$env:SEITON_LANGUAGE = "en"
```
`ja` (default) and `en` are bundled. Choosing `en` switches the **theme list, keyword dictionary, special theme names (`roles`), LLM output kinds (`kinds`), system prompt, few-shot examples, evaluation set, and folder names** (`_organized` instead of `_整理済み`) to English from `dlorg/data/locales/en/`. Your personal files (`prompts/system.local.md`, `config.local.json`, ...) always win over the bundled ones.

To add a language, copy `dlorg/data/locales/en/` to `dlorg/data/locales/<code>/` and translate it. Keep these consistent (the test suite checks them): every theme in `roles`, `theme_keywords`, `rules.never_delete_themes`, the few-shot answers and the evaluation set must be in `themes`, and every `kind` must be in `kinds`.

CLI messages come from `dlorg/messages.py` (add a dictionary there for a new language; a test checks that the keys and placeholders match). If you have a personal `config.local.json` (`themes`, ...), it takes precedence over the English data; to try English cleanly, point `SEITON_HOME` at an empty folder.

**Not translated yet:** the descriptions in the OpenAPI document (`/openapi.json`) are Japanese.

## Local HTTP API (`seiton serve`)
An optional HTTP alternative to child processes, for apps that cannot call Python (Tauri, C#, ...).
```powershell
seiton serve                       # listens on 127.0.0.1:8765; --port 0 picks a free port
seiton serve --print-openapi       # print the OpenAPI definition (same as schema/openapi.json)
```
On start, **the first line of stdout** is a JSON object with the connection info (`{"url", "token", "pid", "version"}`) for the parent process to read; human-readable messages go to stderr. To fix the token, pass it in the environment variable `SEITON_TOKEN` (16+ characters; it is never put on the command line).

| Endpoint | Purpose |
|---|---|
| `GET /health[?model=]` | Liveness; also whether the LLM is reachable |
| `POST /plan` | Start a plan job (202): `targets`, `model`, `images`, `limit`, `allow_cloud`. Jobs run one at a time, in order |
| `POST /classify` | Judge only the chosen files (up to 50) and return a plan right away (200, no job): `target`, `files` (paths relative to `target`), `model`, `images`, `allow_cloud`. The folder is not scanned, so duplicates and old versions are found only among the chosen files. Same sensitive/cloud safeguards as `plan`. From Python: `api.plan_files()` |
| `POST /warmup` | Load the model ahead of time (Ollama), so the first judgement does not wait. Cloud and OpenAI-compatible providers do nothing (`ok: false`) |
| `GET /jobs`, `GET /jobs/<id>` | List jobs / status, progress, result (`result.plans` is one plan per target, `result.exit_code` is 0 or 4). `position` (`target_index`, `done`, `total`, `current`) shows how far the LLM has got. Status is `queued` / `running` / `done` / `error` / `cancelled` |
| `POST /jobs/<id>/cancel` | A queued job becomes `cancelled` at once; a running job stops before its next file and keeps the plan so far in `result.plans` (unjudged files are `review`, `cancelled: true`). 409 for a finished job. A cancelled job's `job_id` cannot be applied (pass the plan itself) |
| `GET /jobs/<id>/events` | Server-Sent Events instead of polling: `progress` (per file) → `target` (a target's plan is ready; `summary`) → `end` (`status`). Resume with `Last-Event-ID`. Closes when the job ends |
| `POST /apply` | Pass `plan` (plan JSON) or `job_id` (+ `index`). **Moves files only with `execute: true`** (dry run otherwise) |
| `POST /undo` | `log` (an `apply_log_*.csv` in the output folder) |
| `POST /shutdown` | Stop the server |
| `GET /openapi.json` | The definition (`schema/openapi.json`) |

Errors are `{"error": {"code", "message"}}`; `code` means what the CLI exit codes mean (1 unexpected, 3 input/settings, 5 cloud send not confirmed).

Because this API can move files, it is locked down: it listens on loopback only (any other address is refused at startup); every request needs the bearer token; requests with a non-loopback `Host` (DNS rebinding) or any `Origin` header (cross-origin browser requests) are refused even with the token, and no CORS headers are sent, so a web page you have open cannot call it; `apply` moves files only with an explicit `execute: true`; `undo` reads only `apply_log_*.csv` inside the output folder; cloud models need `allow_cloud: true` per request (sensitive files are never sent); bodies are limited to 32 MiB and internal errors never return paths.

## Calling it from other software
From Python:
```python
from dlorg import api
plan = api.plan(r"C:\Users\me\Downloads", model="qwen3.5:4b")   # a dict
api.save_plan(plan, "plan.json")
res = api.apply_plan(plan)                    # dry run; api.apply_plan(plan, execute=True) to move
api.undo(res["log"])                          # pass the log of an execute=True run
```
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
From any language, run a child process and read the JSON on stdout (`--json`; human-readable progress goes to stderr):
```powershell
seiton plan --json -
seiton apply plan.json --execute --json
seiton undo out\apply_log_<time>.csv --json
```
The shapes are `schema/plan.schema.json`, `schema/result.schema.json` and `schema/run.schema.json`. Exit codes:

| Code | Meaning |
|---|---|
| 0 | Success (items left alone are not failures) |
| 1 | Partial failure (some moves failed / some files could not be restored), or an unexpected error in `run` |
| 2 | Usage error |
| 3 | Input or settings error (unreadable plan/log/folder, provider misconfigured). With `--json`, stdout gets `{"error": {"code": 3, "message": "..."}}` |
| 4 | Could not reach the LLM (every query failed; the plan is still written) |
| 5 | Sending to a cloud LLM was not confirmed (nothing was sent) |
| 130 | `plan` was interrupted with Ctrl+C. The first press stops after the current file and writes the plan so far (`cancelled: true`); the second quits at once. Unjudged files are `review`, which `apply` leaves alone |

### Compatibility promise (what other software may rely on)
- **`schema_version`**: `1` for plans and for `apply` / `undo` results, `2` for scheduled-run records (`run`). A version the reader does not support is an **input error (exit code 3; `error` under `--json`; an error response from `serve`)**; it is never interpreted silently.
- **When the version is bumped**: only when the meaning or type of an existing field changes, or a field is removed. **Adding** fields or values does not bump it. Readers should ignore fields and values they do not know.
- **Public values are never renamed (additions only)**: `action` (`keep` / `delete_candidate` / `review`), `name_source` (`rule` / `llm`), exit codes, and error `code`s. Human-readable text (`reasons`, `message`, reports) is not a contract and varies with language and version.
- **Plan freshness (the contract with whoever executes)**: each file entry carries the `size` and `modified` (date) at planning time; `sha256` is included for files hashed during duplicate detection. Right before moving, `apply` checks them against the current file and **leaves mismatches alone, returning them in `skipped` with a reason**. Another executor should do the same check, so an old plan never moves a newer file.
- **When the caller moves files itself (the move pairs)**: the `moves` of a dry-run `apply` (CLI `apply --json`, HTTP `POST /apply`, Python `api.plan_moves()`) — `kind` (`organize` / `quarantine`), `src`, `dst`, `size` — is the list of pairs that are safe to move. Out-of-range, overwriting, review, sensitive and stale entries are already removed and listed in `skipped` with a reason. Use this list and the freshness check above when moving with your own undo history.
- **Destination layout**: `apply.dest_template` (per profile: `profiles.<name>.dest_template`) sets the folders inside `_organized`. Default `{year}/{theme}`; available fields `{year}` `{theme}` `{category}` (e.g. `{theme}/{year}`, `{category}`). `..` or absolute paths are config errors (exit code 3). A plan made with a non-default layout carries `dest_template`.
- **Evidence for proposed names (`evidence`)**: entries named by the LLM (`name_source` = `llm`) carry the result of a **code check** of whether the proposed date and words actually appear in the text (`checked`, `date` = `{value, found, offset, excerpt}`, `terms` = per word `{text, found, offset, excerpt}`; `offset` is the character position in the text given to the LLM). Files with no text (images, scans) get `checked: false`. A date not found in the text is also noted in `reasons`. The name itself is not changed, so how to show confidence or ask for review is up to the caller (words are often paraphrased, so a missing word is not added to `reasons`).

### MCP server (use it from Claude and other AI)
`seiton mcp` runs a [Model Context Protocol](https://modelcontextprotocol.io/) server over stdio. The SDK is an optional extra (`pip install seiton-core[mcp]`). It exposes **only three tools**; raw operations such as `rename_file` are deliberately not offered.

| Tool | What it does |
|---|---|
| `plan(target?, model?, limit?)` | Builds a plan for one folder and moves nothing. Returns a `plan_id`, counts and the items (review / delete candidates first) |
| `explain(plan_id, path?)` | With `path`: why that item got its theme, destination, new name and action (`reasons`, rule or LLM). Without it: counts and the list of review / delete-candidate items |
| `apply_plan(plan_id, execute?, exclude?)` | A dry run by default (lists the planned moves). `execute: true` moves the files |

The caller (an AI) is not trusted to be a pass-through:
- **The server remembers the plan.** The caller passes only a `plan_id`, so destinations and names cannot be edited. `exclude` can only **remove** files, never add (a path that is not in the plan is an error and nothing happens).
- **Executing needs a dry run first**, with the same `plan_id` and the same `exclude`. A plan is used up once executed; it cannot be executed twice.
- The actual move is the same code as `apply`: sensitive and review items are never moved, destinations stay inside the organized/quarantine folders, size, date and SHA-256 are re-checked, and a log CSV is written so `undo` works. Nothing is deleted.
- **Contents of sensitive files are never returned.** Only metadata (path, size, theme, suggested name, reasons) is.
- **Sending to a cloud LLM is decided by whoever starts the server** (`--allow-cloud`), not by the caller; there is no such argument. With `--read-only`, `apply_plan` is always a dry run.

Registering with Claude Code (Claude Desktop and others take the same `command` / `args` under `mcpServers`):
```bash
claude mcp add seiton -- seiton mcp --read-only      # try it read-only first
claude mcp add seiton -- seiton mcp                  # also allow execution (clients normally ask you to approve apply_plan)
```
Tool descriptions and errors are **English only**, as they are written for the calling AI. Stdout carries only the protocol; logs go to stderr. Tool names and arguments are a public contract and are never renamed (additions only).

## Your own settings (kept out of git)
Personal files use a `.local` name and are never committed or bundled: `config.local.json` (themes, keywords, providers), `prompts/system.local.md`, `prompts/fewshot.local.jsonl`, `eval/gold.local.jsonl`. To grow your evaluation set, `seiton gold-suggest` proposes candidates for images, scanned PDFs and zips, and `seiton gold-suggest --adopt` adds the ones you marked `"confirmed": true`. A model's suggestion never enters the ground truth without your confirmation. A public, synthetic sample set (35 files with gold answers) lives in [`samples/`](samples/README.md): `seiton compare --target samples/en --gold samples/en/gold.jsonl --gold-only` scores a model without any personal files (`--gold` takes the path of the gold data), and the English-locale scores of several local models are tabulated there.

## License
MIT. See [LICENSE](LICENSE). The required dependencies are permissively licensed; only the optional PyMuPDF is AGPL-3.0 or commercial (see "Before you use it").
