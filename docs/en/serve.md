# Local HTTP API (`seiton serve`)

[Back to README](../../README.en.md) · [Calling it from other software](integration.md)

An optional HTTP alternative to child processes, for apps that cannot call Python (Tauri, C#, ...).
```powershell
seiton serve                       # listens on 127.0.0.1:8765; --port 0 picks a free port
seiton serve --print-openapi       # print the OpenAPI definition (same as schema/openapi.json)
```
On start, **the first line of stdout** is a JSON object with the connection info (`{"url", "token", "pid", "version"}`) for the parent process to read; human-readable messages go to stderr. To fix the token, pass it in the environment variable `SEITON_TOKEN` (16+ characters; it is never put on the command line).
```powershell
curl -H "Authorization: Bearer <token>" http://127.0.0.1:8765/health
curl -H "Authorization: Bearer <token>" -d "{\"targets\":[\"C:/Users/me/Downloads\"],\"model\":\"qwen3.5:4b\"}" http://127.0.0.1:8765/plan   # -> 202 {"job_id": ...}
curl -H "Authorization: Bearer <token>" http://127.0.0.1:8765/jobs/<job_id>                  # when status is done, result.plans holds the plans
curl -H "Authorization: Bearer <token>" -d "{\"job_id\":\"<job_id>\"}" http://127.0.0.1:8765/apply                  # dry run
curl -H "Authorization: Bearer <token>" -d "{\"job_id\":\"<job_id>\",\"execute\":true}" http://127.0.0.1:8765/apply  # actually move
curl -H "Authorization: Bearer <token>" -d "{\"log\":\"apply_log_<time>.csv\"}" http://127.0.0.1:8765/undo
```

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
| `POST /corrections` | Record a correction to one plan entry (`plan` or `job_id`, `path`, `after` = only the changed fields `{"theme", "title", "doc_date", "kind"}`). Settings are not touched ([learning from corrections](configuration.md#learning-from-corrections-seiton-learn)) |
| `POST /shutdown` | Stop the server |
| `GET /openapi.json` | The definition (`schema/openapi.json`) |

Errors are `{"error": {"code", "message"}}`; `code` means what the CLI exit codes mean (1 unexpected, 3 input/settings, 5 cloud send not confirmed).

## Safeguards
Because this API can move files, it is locked down:
- It listens on loopback only; any other address is refused at startup.
- Every request needs the bearer token. Requests with a non-loopback `Host` (DNS rebinding) or any `Origin` header (cross-origin browser requests) are refused even with the token, and no CORS headers are sent, so a web page you have open cannot call it.
- `apply` moves files only with an explicit `execute: true`; `undo` reads only `apply_log_*.csv` inside the output folder.
- Cloud models need `allow_cloud: true` per request (sensitive files are never sent).
- Bodies are limited to 32 MiB, and internal errors never return paths.
