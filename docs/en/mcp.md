# MCP server (use it from Claude and other AI)

[Back to README](../../README.en.md) · [Calling it from other software](integration.md)

`seiton mcp` runs a [Model Context Protocol](https://modelcontextprotocol.io/) server over stdio. The SDK is an optional extra (`pip install seiton-core[mcp]`). It exposes **only three tools**; raw operations such as `rename_file` are deliberately not offered.

| Tool | What it does |
|---|---|
| `plan(target?, model?, limit?)` | Builds a plan for one folder and moves nothing. Returns a `plan_id`, counts and the items (review / delete candidates first) |
| `explain(plan_id, path?)` | With `path`: why that item got its theme, destination, new name and action (`reasons`, rule or LLM). Without it: counts and the list of review / delete-candidate items |
| `apply_plan(plan_id, execute?, exclude?)` | A dry run by default (lists the planned moves). `execute: true` moves the files |

## The caller (an AI) is not trusted to be a pass-through
- **The server remembers the plan.** The caller passes only a `plan_id`, so destinations and names cannot be edited. `exclude` can only **remove** files, never add (a path that is not in the plan is an error and nothing happens).
- **Executing needs a dry run first**, with the same `plan_id` and the same `exclude`. A plan is used up once executed; it cannot be executed twice.
- The actual move is the same code as `apply`: sensitive and review items are never moved, destinations stay inside the organized/quarantine folders, size, date and SHA-256 are re-checked, and a log CSV is written so `undo` works. Nothing is deleted.
- **Contents of sensitive files are never returned.** Only metadata (path, size, theme, suggested name, reasons) is.
- **Sending to a cloud LLM is decided by whoever starts the server** (`--allow-cloud`), not by the caller; there is no such argument. With `--read-only`, `apply_plan` is always a dry run.

## Registering
With Claude Code (Claude Desktop and others take the same `command` / `args` under `mcpServers`):
```bash
claude mcp add seiton -- seiton mcp --read-only      # try it read-only first
claude mcp add seiton -- seiton mcp                  # also allow execution (clients normally ask you to approve apply_plan)
```
Tool descriptions and errors are **English only**, as they are written for the calling AI. Stdout carries only the protocol; logs go to stderr. Tool names and arguments are a public contract and are never renamed (additions only).
