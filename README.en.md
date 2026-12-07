# Seiton-core — tidy up a messy pile of files with a small local LLM

<p align="center"><img src="docs/images/eyecatch.en.webp" alt="Seiton-core: messy files in a Downloads folder (IMG_0234.jpg, Download (1).pdf, ...) become dated, descriptive names in tidy folders (Documents / Photos / Invoices)" width="100%"></p>

[日本語](README.md) | English

Seiton-core tidies **any folder where files pile up without order**: Downloads, Desktop, an inbox or a scratch folder. It uses a **small LLM running on your own PC** (Ollama by default); nothing is sent to the cloud unless you set it up.

- **What it does**: for each file it proposes a folder (`<year>\<theme>`), a better name (e.g. `2024-05-12_Sports-day-notice.pdf`), and whether it looks safe to delete.
- **A safe order of steps**: `plan` (proposals only) → `apply` (a list of what would move where) → `apply --execute` (actually move) → `undo` if needed.
- **Nothing is deleted**: delete candidates are only moved to a `_to_delete` folder. They are chosen by rules alone (exact duplicates, partial downloads, stale installers, ...); the LLM never decides deletions.

## Before you use it (please read)
- **This tool moves files. Use it at your own risk.** Before the first `--execute`, back up anything important and read the `apply` dry-run list.
- `undo` restores files, but not, for example, when another file has since been put in the original place.
- Files modified in the last 7 days, possibly sensitive files (passwords, card numbers, ...) and "needs review" items are never moved.

## What you need
- Windows (main target). The tests also pass on macOS / Ubuntu (→ [installation](docs/en/install.md))
- Python 3.10+
- [Ollama](https://ollama.com/) with the model `qwen3.5:4b` (1–2 seconds per file on the 8 GB VRAM GPU used for development)

If you would rather not install Python, use `seiton.exe` from the Releases (→ [installation](docs/en/install.md#the-exe-no-python-needed)).

## Quick start (Windows / PowerShell)
```powershell
git clone https://github.com/equinox79/seiton-core
cd seiton-core
pip install .                        # installs the `seiton` command
ollama pull qwen3.5:4b               # the default model
$env:SEITON_LANGUAGE = "en"          # English themes, folder names and messages (default: Japanese)

seiton plan --json plan.json         # 1) plan for your Downloads folder (changes nothing)
                                     #    open the HTML report printed at the end
seiton apply plan.json               # 2) list what would move where (dry run)
seiton apply plan.json --execute     # 3) actually move, once you are happy
seiton undo <the apply_log_*.csv shown>   # to put everything back
```
- To try it without Ollama: `seiton plan --model mock` (keyword rules only).
- To tidy another folder: `--target "%USERPROFILE%\Desktop"`.
- Organized files go to `<target>\_organized\<year>\<theme>\`.

## How it works
| Part | What it does |
|---|---|
| Rules (`dlorg/rules.py`) | Duplicates, empty folders, stale installers, partial downloads, browser "(1)" copies, date-prefix normalization, protection of important documents |
| LLM (`dlorg/llm.py`) | Only for files the rules cannot decide (meaningless name or unknown theme). One file at a time, it returns theme, document date, title and whether it is sensitive |
| Knowledge (`dlorg/data/`) | Theme list, keyword dictionary, naming rules, prompts and examples. Your own overrides go in `*.local.*` files |

## Documentation
| To learn about | Read |
|---|---|
| Installing, macOS / Linux, the exe, where output goes | [docs/en/install.md](docs/en/install.md) |
| Usage (plan / apply / undo), target folders, scheduled runs | [docs/en/usage.md](docs/en/usage.md) |
| Choosing a model, LM Studio / Claude, cloud safeguards | [docs/en/models.md](docs/en/models.md) |
| Your own settings (themes, keywords), language | [docs/en/configuration.md](docs/en/configuration.md) |
| Measuring and improving accuracy | [docs/en/evaluation.md](docs/en/evaluation.md) |
| Calling it from other software (Python API, child process, exit codes, compatibility) | [docs/en/integration.md](docs/en/integration.md) |
| Local HTTP API (`seiton serve`) | [docs/en/serve.md](docs/en/serve.md) |
| MCP server (use it from Claude and other AI) | [docs/en/mcp.md](docs/en/mcp.md) |
| Plan and result JSON shapes | [schema/](schema/) |
| Synthetic English samples and scores | [samples/](samples/README.md) |

## License
MIT. See [LICENSE](LICENSE). The required dependencies are permissively licensed; only the optional PyMuPDF is AGPL-3.0 or commercial (→ [installation](docs/en/install.md#license-note)).
