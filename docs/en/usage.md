# Usage (plan / apply / undo / run)

[Back to README](../../README.en.md)

After `pip install .` (or `pip install -e .`) you can type **`seiton ...`** instead of `python organize.py ...`.

## Commands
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
seiton compare --gold-only                        # score models against your ground truth (see evaluation.md)
seiton rules-check                                # check the keyword dictionary against your files; moves nothing (see configuration.md)
```
Output goes to `out\` (see [Where things live](install.md#where-things-live)):
- `plan_<target>_<model>.html / .csv`: every proposal (decision, theme, year, destination, new name, reasons)
- `cache_<model>_<version>.jsonl`: the LLM answer cache; the same file with the same prompt is not asked again

## Applying and undoing
- Regular files go to `<target>\_organized\<year>\<theme>\` (renamed if a new name was proposed). The layout inside can be changed with `apply.dest_template` (see [integration](integration.md#compatibility-promise-what-other-software-may-rely-on)).
- Delete candidates go to `<target>\_to_delete\` with their relative path. **Nothing is deleted.**
- **Left alone** (shown as skipped, with a reason): files modified in the last 7 days, possibly sensitive files, "needs review" items, and anything that changed after the plan was made.
- Existing files are never overwritten (a number is appended). Size and SHA-256 are checked before and after each move, and everything is recorded in `out\apply_log_*.csv`.
- `_organized` and `_to_delete` are excluded from later scans.
- Folder names and the number of days are in the `apply` section of `dlorg/data/config.json`.
- Skipped items are not failures; the exit code stays 0.

**Always read the dry-run list of `apply` before the first `--execute`.**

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
**Scope**: deciding when to run (schedules, folder watching, at startup) belongs to the host application, not to the core, and the core does not register schedules. `seiton run` is the entry point for people using the CLI on its own to call from their OS scheduler (the core API, `serve` and MCP have no scheduler).

```powershell
seiton run                                  # plan -> dry run -> HTML report. Never moves files
seiton run --target "%USERPROFILE%\Downloads" "%USERPROFILE%\Desktop"   # several targets in one report
```
Registering it with the OS scheduler (daily at 09:00):
```powershell
# Windows (Task Scheduler); runs as the logged-on user
schtasks /Create /TN Seiton-core /SC DAILY /ST 09:00 /TR "seiton run"
schtasks /Delete /TN Seiton-core /F                # remove
```
```bash
# macOS / Linux (one line in crontab -e)
0 9 * * * /path/to/.venv/bin/seiton run
```
If `seiton` is not on the scheduler's PATH, use the absolute path of `seiton.exe` or of the virtual environment's `seiton`.
- **It never moves files on its own.** `run` writes the plan and a dry-run list; you review the report and run `seiton apply "<plan>" --execute` yourself.
- If the LLM is not running (or the model is missing), it judges by the keyword rules only, still writes the plan and the report (exit code 0), and records why per target ([When the LLM is not available](integration.md#when-the-llm-is-not-available-rules-only)). Use `--require-llm` (or `"llm": {"require": true}`) to do nothing instead, as before.
- If another run is still in progress, it does nothing and records why in `run_history.jsonl` (exit code 0).
- Results are in `out\`: `latest.html`, `last_run.json` (`schema/run.schema.json`), `run_history.jsonl`, and `runs\<time>\` (the newest 30 are kept).
