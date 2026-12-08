# Models and providers

[Back to README](../../README.en.md)

`--model` accepts:

| Value | Meaning |
|---|---|
| `qwen3.5:4b` | A plain name is an Ollama model (the default is the first entry of `models` in `config.json`) |
| `lmstudio/<model>` | An OpenAI-compatible server (LM Studio, llama.cpp, vLLM) defined under `providers` |
| `claude` | The Anthropic provider with its default model (`claude-haiku-5-5`) |
| `mock` | No LLM; keyword rules only |

A plan can still be made when Ollama is not installed, not running, or the model is missing: the LLM is checked before querying, and if it is not available only the keyword rules are used (the plan carries `llm_unavailable`; exit code 0). To fail instead (exit code 4), use `--require-llm` or `"llm": {"require": true}` in the settings. See [When the LLM is not available](integration.md#when-the-llm-is-not-available-rules-only).

Add your own server in `config.local.json`:
```json
{"providers": {"llamacpp": {"type": "openai", "base_url": "http://127.0.0.1:8080/v1", "models": ["my-model"]}}}
```

**Turn thinking off for thinking models.** Through an OpenAI-compatible endpoint, models such as qwen3.5 think by default and can use up the whole context on thinking, leaving an **empty answer** (no JSON, so nearly everything ends up in "Other"). Keys in `extra_body` are added to the request as they are:
```json
{"providers": {"ollama-openai": {"type": "openai", "base_url": "http://127.0.0.1:11434/v1", "api_key_env": "",
                                 "models": ["qwen3.5:4b"], "extra_body": {"reasoning_effort": "none"}}}}
```
Verified setup (2026-12-08, Ollama 0.40's OpenAI-compatible endpoint `/v1`, qwen3.5:4b, 79 local ground-truth files):

| Endpoint | Theme | Date | Name similarity | Sec/file |
|---|---|---|---|---|
| Ollama (`--model qwen3.5:4b`) | 93.7% | 84.8% | 0.66 | 1.7 |
| OpenAI-compatible, `reasoning_effort: none` | 93.7% | 83.5% | 0.65 | 1.8 |
| OpenAI-compatible, thinking on (no `extra_body`) | 11.4% | 49.4% | 0.06 | 19.9 |

With Ollama, the plain `--model qwen3.5:4b` (Ollama's own endpoint, which turns thinking off for you) is the simplest.

**Not verified against real services:** LM Studio and llama.cpp servers, and Claude (cloud), have not been exercised against the real services (the tests substitute the network layer); whether LM Studio accepts `reasoning_effort` is also unknown. Check the `plan` output first when you use them.

## Apple Intelligence (Rust port only, macOS)
The Rust port can use Apple Intelligence (Foundation Models, the on-device model) through a provider with `type: "apple"`. It starts a small Swift helper, `seiton-fm` (`rust/helpers/seiton-fm/`), once per file and exchanges JSON over standard input and output. The build and setup steps are in [`rust/helpers/seiton-fm/README.md`](../../rust/helpers/seiton-fm/README.md) (in Japanese).
- Inference stays on the device, so it is not treated as cloud (no consent prompt).
- Only text is passed; images are never sent (`allow_images` is ignored).
- On anything other than macOS it fails with a reason (exit code 3). The Python version does not support it.
- **Not verified:** CI checks only the build and the message format. The results and accuracy on a real Mac have not been checked.

## Safeguards when files leave your machine
A pile of loose files (Downloads and the like) holds personal data and credentials, so **any provider whose host is not loopback is treated as cloud**, with these limits:

- It must be enabled explicitly (`providers.<name>.enabled: true`). The default is local only.
- Files that may be sensitive (theme "Secrets & credentials", card numbers, password words) are **never sent**.
- Images are sent only if `allow_images` is true for that provider.
- The first use prints exactly what will be sent and asks for consent (`--allow-cloud` skips the question for unattended runs; it still never sends sensitive files).
- Cloud requests use the **public** prompts only, never your personal `*.local.*` prompts.
- The API key is read only from an environment variable (`api_key_env`). An `api_key` written in a config file is an error, and error messages redact the key.

## File-type detectors for files without a useful extension (optional)
By default a file with no extension, or an unknown one, is categorized as "other". Put `"detectors": ["signature"]` in `config.local.json` to recognize PDFs, images, zips and the like from their first bytes (no dependencies). `"detectors": ["signature", "magika"]` also asks [Magika](https://github.com/google/magika) (`pip install seiton-core[magika]`; it pulls in the ONNX runtime, so it is not part of the core). Detectors are tried in order, and one that is not available is reported once and skipped. Files whose extension already decides the category, and the extension itself, are never changed. Your own detector can be added to `REGISTRY` if it satisfies `dlorg.detect.Detector` (`detect(path) -> ".png" etc. / None`).

## Plugging in your own backend (from Python)
Anything that satisfies the `dlorg.llm.Judge` Protocol can be used as the judge: `health()`, `classify(name, mtime_date, cat, text, image_b64=None)`, `capabilities()`, plus `name` / `label` / `spec` / `is_cloud`. `classify` must not raise on broken JSON; it falls back to the "other" theme and returns `_json_ok=False`.
`capabilities()` returns `Capabilities(structured_output, images, timeout_sec, repair_parse)`. `structured_output` says how far the server can enforce the JSON shape (`json_schema` / `tool` / `json_object` / `none`). An OpenAI-compatible server that rejects `json_schema` is downgraded to `json_object`, then to `none`. Even with `none`, the repair parser (`parse_judgement`) picks the first `{…}` out of output that has extra text around it.
