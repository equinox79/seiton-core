# モデルとプロバイダ（ローカル／OpenAI互換／Claude）

[README に戻る](../README.md)

`--model` で使うモデルを選びます。既定は Ollama（ローカル）の `qwen3.5:4b` です（`config.json` の `models` の先頭）。

| 指定 | 使うもの |
|---|---|
| `--model qwen3.5:4b` | Ollama |
| `--model lmstudio/モデル名` | OpenAI互換サーバー（LM Studio など。`providers.lmstudio`） |
| `--model claude` | Claude（`providers.claude` の先頭モデル）。`claude/モデル名` で指定も可 |
| `--model mock` | LLMなし（キーワード判定だけ） |

Ollama を入れていない・起動していない・モデルが無いときも、計画は作れます。問い合わせの前に疎通を確かめ、使えなければキーワードのルールだけで判定します（計画に `llm_unavailable`。終了コード 0）。使えないときにエラー（終了コード 4）にするなら `--require-llm` か設定の `"llm": {"require": true}`。詳しくは「[LLM を使えないとき](integration.md#llm-を使えないときルールだけで判定)」。

`providers` は `dlorg/data/config.json`（手元の上書きは `config.local.json`）で定義します。`type` は `ollama` / `openai` / `anthropic` です。
出力のJSON強制は型ごとに変わります（Ollama=`format`、OpenAI互換=`response_format`、Claude=tool use）。OpenAI互換サーバーが `response_format` に対応していなければ、自動で弱い形式に落とします。
llama.cpp や vLLM を使うときは、`providers` に `{"type": "openai", "base_url": "http://127.0.0.1:8080/v1", "models": ["モデル名"]}` のような項目を足します。

**考える（thinking）モデルは、思考を切ってください。** OpenAI互換の口では、qwen3.5 などの思考が既定で入り、思考だけで文脈を使い切って**回答が空**になることがあります（JSON が取れず、ほぼすべて「その他」になる）。`extra_body` に書いた項目は、そのまま要求に足されます。
```json
{"providers": {"ollama-openai": {"type": "openai", "base_url": "http://127.0.0.1:11434/v1", "api_key_env": "",
                                 "models": ["qwen3.5:4b"], "extra_body": {"reasoning_effort": "none"}}}}
```
確認した構成（2026-12-08、Ollama 0.40 の OpenAI互換口 `/v1`、qwen3.5:4b、手元の正解データ 79件）：

| 口 | テーマ | 日付 | 名前の近さ | 秒/件 |
|---|---|---|---|---|
| Ollama（`--model qwen3.5:4b`） | 93.7% | 84.8% | 0.66 | 1.7 |
| OpenAI互換・`reasoning_effort: none` | 93.7% | 83.5% | 0.65 | 1.8 |
| OpenAI互換・思考あり（`extra_body` なし） | 11.4% | 49.4% | 0.06 | 19.9 |

Ollama を使うなら、思考を自動で切る `--model qwen3.5:4b`（Ollama の口）が簡単です。

**未検証のもの：** LM Studio / llama.cpp の OpenAI互換サーバーと Claude（クラウド）は、実サービスでの動作確認をしていません（テストは通信を差し替えたものです）。LM Studio が `reasoning_effort` を受け付けるかも未確認です。使う場合は、まず `plan` の結果を確認してください。

## Apple Intelligence（Rust 版だけ・macOS）
Rust 版では、`type: "apple"` のプロバイダで Apple Intelligence（Foundation Models、オンデバイスのモデル）を使えます。Swift 製の補助コマンド `seiton-fm`（`rust/helpers/seiton-fm/`）を 1 件ごとに起動し、標準入出力の JSON でやりとりします。ビルドと設定の手順は [`rust/helpers/seiton-fm/README.md`](../rust/helpers/seiton-fm/README.md) にあります。
- 端末の中で推論するので、クラウド扱いにしません（同意の確認は要りません）。
- 文字だけを渡し、画像は渡しません（`allow_images` を書いても無効）。
- macOS 以外では、理由を添えたエラーになります（終了コード 3）。Python 版は対応していません。
- **未検証：** CI ではビルドとやりとりの形だけを確かめています。推論の結果と精度は、Mac の実機で確かめていません。

## クラウドに送るときの安全策
雑多に置かれたファイル（ダウンロードなど）には個人情報・認証情報が含まれるため、`127.0.0.1` 以外へ送るプロバイダは**すべてクラウド扱い**で、次の制限がかかります。
- **既定は無効。** `config.local.json` に `{"providers": {"claude": {"enabled": true}}}` を書いたときだけ使えます。
- **機密と判定したファイルは送りません。** 判定はルールだけです（機密キーワード、カード番号のLuhn検査、パスワード語）。`plan` でも `compare` でも同じ出口で止めます。送らなかったものは理由つきで計画に残り、`llm_skipped` に数えます。
- **画像は別スイッチ。** `allow_images: true` のときだけ、`--images` で画像を送ります。
- **初回は送る内容を表示して確認します。** 送信先・モデル・件数・画像の有無を出します。対話端末では y/N を聞き、自動実行では内容を確かめたうえで `--allow-cloud` を付けます。確認の記録は `out/cloud_consent.json` で、送信先・モデル・画像設定が変わるとまた確認します。確認なしでは通信しません（終了コード 5）。
- **個人用のプロンプト・few-shot（`*.local.*`）は送りません。** クラウドには公開用だけを使います。
- **APIキーは環境変数。** `api_key_env` に変数名（例: `ANTHROPIC_API_KEY`）を書きます。設定ファイルに `api_key` を書くとエラーです。

```powershell
$env:ANTHROPIC_API_KEY = "..."
python organize.py plan --model claude                      # 初回は内容を確認される
python organize.py plan --model claude --allow-cloud --json -   # 自動実行向け（機密は送られない）
```
削除の判断にはLLMを使わないので、クラウドを使っても削除候補はルールだけで決まります。
プロバイダの設定ミス（無効・APIキー未設定・`api_key` の直書きなど）は、終了コード 3 です。

## 拡張子で分からないファイルの種類（任意）
拡張子なし・知らない拡張子のファイルは、既定では種類が「その他」になります。`config.local.json` に `"detectors": ["signature"]` と書くと、先頭のバイトから PDF・画像・zip などを見分けます（依存なし）。`"detectors": ["signature", "magika"]` なら、さらに [Magika](https://github.com/google/magika) でも調べます（`pip install seiton-core[magika]`。ONNX ランタイムが入って重いので、本体には入れていません）。先頭から順に試し、使えない検出器は知らせて飛ばします。拡張子で決まるファイルや拡張子そのものは変えません。`dlorg.detect.Detector`（`detect(path) -> ".png" など / None`）を満たせば、自分の検出器も `REGISTRY` に足せます。

## バックエンドを差し替える（Python から使う場合）
判定器は `dlorg.llm.Judge`（Protocol）を満たせば何でも差し込めます。`health()`、`classify(name, mtime_date, cat, text, image_b64=None)`、`capabilities()` と、`name` / `label` / `spec` / `is_cloud` が要ります。`classify` は JSON が崩れても例外にせず、`theme` を「その他」に倒して `_json_ok=False` で返します。
`capabilities()` は `Capabilities(structured_output, images, timeout_sec, repair_parse)` を返します。`structured_output` は、JSON の形をサーバー側でどこまで強制できるかです（`json_schema` / `tool` / `json_object` / `none`）。openai互換サーバーが `json_schema` を断ると `json_object`、それも断ると `none` に下がります。`none` でも、前後に文章が付いた出力から `{…}` を拾い直す修復パース（`parse_judgement`）で受けます。
