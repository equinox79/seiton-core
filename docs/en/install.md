# Installation and platforms

[Back to README](../../README.en.md)

## Supported platforms
- **Windows**: the main target; used for real, and CI (tests, package, exe) passes here.
- **Ubuntu / macOS**: the test suite passes in CI (Python 3.10 and 3.12); not yet used extensively in practice. Personal files and output live under `~/.local/share/seiton-core`, and the default target is `~/Downloads`.
- Windows-only: `register_task.ps1` (Task Scheduler; elsewhere call `seiton run` from cron or launchd), `build_exe.ps1` / `dist\seiton.exe`, auto-opening the review page, and the `.lnk` protection of the `desktop` profile.
- The tool itself is plain Python (3.10+). The examples are written in PowerShell style, but the `pip` and `seiton` commands are the same on every OS.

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
Optional extras: `pip install ".[mcp]"` ([MCP server](mcp.md)), `pip install ".[magika]"` ([file-type detectors](models.md#file-type-detectors-for-files-without-a-useful-extension-optional)).

## macOS / Linux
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

## Where things live
When you run from a git clone, output goes to `out\` in the repository and personal files (`*.local.*`) sit in the repository root. With `pip install` or the exe, both live under `%LOCALAPPDATA%\Seiton-core`. Setting the environment variable `SEITON_HOME` overrides both; `--out` overrides the output folder only.

- On Linux / WSL / macOS with `pip install`, output goes to `~/.local/share/seiton-core/out` (under `XDG_DATA_HOME` if set).
- `plan` ends by printing the report paths (HTML/CSV) and the output folder; check there if you lose track.
- Output contains every file name from your folders, so the default is a fixed location rather than the current directory or the target folder.
- To open WSL output in a Windows browser, browse to `\\wsl.localhost\<distro>\home\<user>\.local\share\seiton-core\out\` or use `wslview <html path>`.

## The exe (no Python needed)
A single-file `dist\seiton.exe` (about 70 MB, no Python needed) is attached to each GitHub Release (pushing a `v*` tag runs `release.yml`, which builds it and attaches `seiton.exe` and `SHA256SUMS.txt`), or you can build it yourself:
```powershell
.\build_exe.ps1            # builds dist\seiton.exe on your PC and smoke-tests it
.\build_exe.ps1 -NoTest    # build only
```
- The build uses a dedicated virtual environment in `%TEMP%\seiton-build` (only pyinstaller, pypdf, pypdfium2 and Pillow), so large packages in your everyday Python do not end up in the exe.
- The exe is **unsigned**, so antivirus software may flag it; check the hash or build it yourself if in doubt. The distributed exe does not contain PyMuPDF (AGPL).
- It behaves exactly like `python organize.py` (same arguments, same exit codes), so it can be used as, for example, a sidecar of a desktop app.
- Ollama and other LLM servers are not bundled; run them separately.
- Personal settings go in `%LOCALAPPDATA%\Seiton-core` (or `SEITON_HOME`).

## License note
The code is MIT. The dependencies are permissively licensed: pypdf (BSD) reads PDF text, and pypdfium2 (Apache-2.0 / BSD) with Pillow (HPND) shrink images and render scanned PDFs. [PyMuPDF](https://pymupdf.readthedocs.io/) (AGPL-3.0 or commercial) is **optional**; if you `pip install pymupdf` it is used in preference. **If you distribute a build that bundles PyMuPDF, AGPL terms apply to it.** The released `seiton.exe` does not bundle it.
