# 他のソフトから使う（Python API・子プロセス・互換性の約束）

[README に戻る](../README.md)

公開APIは `dlorg/api.py` だけです。入出力は計画JSONに統一しています。呼び方は次の4つから選べます。

| 呼び方 | 向いている場面 | 説明 |
|---|---|---|
| Python から `dlorg.api` | Python のアプリ | このページ |
| 子プロセス（`seiton ... --json`） | どの言語からでも | このページ |
| ローカル HTTP API（`seiton serve`） | Tauri・C# など、常駐させたいとき | [serve.md](serve.md) |
| MCP サーバー（`seiton mcp`） | Claude など AI から | [mcp.md](mcp.md) |

## Python から
```python
from dlorg import api
plan = api.plan(r"C:\Users\me\Downloads", model="qwen3.5:4b")   # 計画（dict）
api.save_plan(plan, "plan.json")
res = api.apply_plan(plan)                    # 既定は一覧だけ。api.apply_plan(plan, execute=True) で実行
api.undo(res["log"])                          # execute=True のときのログを渡す
```
選んだファイル（数件）だけを判定するときは `api.plan_files(root, files, model=...)` を使います（フォルダ全体を走査しない）。

利用者が提案を直したら、`api.record_correction(plan, path, {"theme": ..., "title": ..., "doc_date": ...})` で記録できます（直した項目だけ。設定は書き換えません。候補づくりと取り込みは [訂正から学ぶ](configuration.md#訂正から学ぶseiton-learn)）。

進捗の表示と中断（GUI など）：
```python
import threading
stop = threading.Event()                              # 別のスレッドから stop.set() で中断できる
plan = api.plan(root, model="qwen3.5:4b", cancel=stop,
                on_progress=lambda done, total, current: print(done, total, current))
if plan["cancelled"]:                                 # 未判定の分（plan["llm_unfinished"] 件）は action が review。apply は動かさない
    ...                                               # 同じ条件で api.plan をやり直すと、判定済みの分はキャッシュで済む
for ev in api.plan_iter(root, model="qwen3.5:4b"):    # 1件ごとに結果を流す版
    if ev["event"] == "progress": ...                 # {"done", "total", "current"}
    else: plan = ev["plan"]                           # 最後に {"event": "done", "plan": ...}
```
判定器（LLM）を自前のものに差し替えるときは [モデルとプロバイダ](models.md#バックエンドを差し替えるpython-から使う場合) を参照してください。

## Python 以外から（子プロセス）
子プロセスで呼び、標準出力のJSONを読みます。
```powershell
python organize.py plan --json -                    # 計画JSONだけを標準出力へ（進捗は標準エラー）
python organize.py apply plan.json --json           # 結果JSON（dry-run）
python organize.py apply plan.json --execute --json # 結果JSON（実行。log を undo に渡す）
python organize.py undo out\apply_log_<日時>.csv --json
```
- `--json` のとき、標準出力にはJSONだけが出ます。進捗や一覧などの人向けの表示は標準エラーです。
- 計画の形は `schema/plan.schema.json`（各項目に `action` = keep / delete_candidate / review、`dest_dir`、`new_name`、`sensitive`、`reasons` など）、`apply` / `undo` の結果は `schema/result.schema.json`、定期実行の記録は `schema/run.schema.json` です。
- Python なしで使うなら、`seiton.exe`（[インストール](install.md#exepython-なしで使うtauri-の-sidecar-などから呼ぶ)）が同じ引数・同じ終了コードで動きます。

### 終了コード

| コード | 意味 |
|---|---|
| 0 | 成功（「見送り」は失敗ではない） |
| 1 | 一部失敗（`apply` で移動に失敗／`undo` で戻せないものがあった。結果JSONの `failed` / `skipped` を見る） |
| 2 | 引数エラー |
| 3 | 入力エラー（計画JSON・ログ・対象フォルダが読めない／形が不正、プロバイダの設定ミス）。`--json` のときは `{"error": {"code": 3, "message": "..."}}` を標準出力に出す |
| 4 | LLM に接続できない（`plan`。問い合わせが全部失敗。計画JSONは出力され、`llm_errors` が `llm_targets` と同数になる）。問い合わせの前の疎通確認で使えないと分かったときは 4 にせず、ルールだけで判定して 0（下の「[LLM を使えないとき](#llm-を使えないときルールだけで判定)」）。`--require-llm` なら従来どおり |
| 5 | クラウドLLMへの送信が確認されていない（何も送っていない。対話端末で確認するか `--allow-cloud`） |
| 130 | `plan` を Ctrl+C で中断した。1回目は、いまの1件が終わったら止まり、そこまでの計画（`cancelled: true`）を書き出す。2回目は即時に終了。未判定の分は `review` で、`apply` は動かさない |

## 互換性の約束（他のソフトが依存してよい範囲）
- **`schema_version`**：計画（`plan`）と結果（`apply` / `undo`）は `1`、定期実行の記録（`run`）は `2`。読む側が対応していない版は **入力エラー（終了コード 3。`--json` では `error`、`serve` ではエラー応答）** になり、黙って解釈することはありません。
- **版を上げるとき**：既存の項目の意味や型を変える／消すときだけ。項目や値を **足すだけなら上げません**。読む側は、知らない項目と知らない値を無視してください。
- **公開契約の値は改名しません（追加のみ）**：`action`（`keep` / `delete_candidate` / `review`）、`name_source`（`rule` / `llm`）、終了コード、エラーの `code`。人向けの文言（`reasons`、`message`、レポート）は契約ではなく、言語や版で変わります。
- **計画の鮮度（実行側との約束）**：各ファイルの項目に、計画時点の `size` と `modified`（日付）が入ります。`sha256` は、重複の判定で計算したものに入ります。`apply` は移動の直前に、これらが今のファイルと合うか確かめ、合わないものは **動かさずに `skipped`（理由つき）で返します**。外部の実行側も同じ照合をしてください（計画を数日置いてから実行しても、古い計画で新しいファイルを動かさないため）。
- **呼び出し側が自分で動かすとき（移動の組）**：`apply`（`execute` なし＝dry-run。CLI は `apply --json`、HTTP は `POST /apply`、Python は `api.plan_moves()`）の `moves`（`kind`＝`organize` / `quarantine`、`src`、`dst`、`size`）が、動かしてよい組の一覧です。範囲外・上書き・要確認・機密・鮮度切れはもう除いてあり、除いたものは `skipped`（理由つき）に入ります。自前の取り消し履歴つきで動かすときも、この一覧と上の鮮度の照合を使ってください。
- **移動先の形**：設定の `apply.dest_template`（プロファイルごとなら `profiles.<名前>.dest_template`）で、`_整理済み` の中の分け方を変えられます。既定は `{year}/{theme}`。使える置き換えは `{year}` `{theme}` `{category}`（例：`{theme}/{year}`、`{category}`）。`..` や絶対パスは設定の誤り（終了コード 3）。既定と違う形で作った計画には `dest_template` が入ります。
- **提案名の根拠（`evidence`）**：LLM が付けた名前（`name_source` が `llm`）の行には、提案の日付と語が本文に実在するかを**コードで照合した結果**が入ります（`checked`、`date`＝`{value, found, offset, excerpt}`、`terms`＝語ごとの `{text, found, offset, excerpt}`。`offset` は LLM に渡した本文の何文字目か）。画像・スキャンなど本文が無いものは `checked: false`。日付が本文に見当たらないときは `reasons` にも書きます。名前は変えないので、確度の表示や「要確認」の扱いは呼び出し側で決めてください（語は言い換えが多いため、見つからなくても理由には書きません）。
- **中身を読めたか（`content`）**：対象直下のファイルの行には、本文の読み取りの結果 `content` が入ります（フォルダの中のファイル・フォルダの行には入りません）。呼び出し側は、これを見て「中身を読めません」などを出せます。詳しくは下の「[中身の読み取り](#中身の読み取り対応形式文字コードocr)」。

## LLM を使えないとき（ルールだけで判定）
ゼロ設定（Ollama を入れていない・起動していない）でも計画を作れるように、`plan`・`run`・`serve`・MCP・Rust 版は、LLM に問い合わせる前に1度だけ疎通を確かめます（Ollama なら `/api/tags` でモデルの有無まで。待ちは `schedule.health_timeout_sec`、既定 3 秒）。使えなければ問い合わせず、**ルール（キーワード）だけで判定**します（#34）。
- 計画に `llm_unavailable`（使えなかった理由）と `llm_offline`（ルールだけで判定した件数）が入ります。使えたときは、どちらも入りません（計画の形は従来と同じ）。該当の行の `reasons` に「LLM を使えなかったため、ルールだけで判定」が入り、HTML レポートの先頭にも注意が出ます。
- キャッシュにある答えは使います（`llm_targets` に数え、`llm_offline` には数えません）。
- 終了コードは 0（CLI は標準エラーに注意を出します）。`run` は対象の記録の `reason` に理由を書き、状態は `ok` です。
- **従来の動き（使えなければエラー）にしたいとき**：CLI は `--require-llm`、設定は `"llm": {"require": true}`。疎通を確かめずに問い合わせ、全部失敗すれば終了コード 4、`run` は何もせず `skipped` になります。
- クラウドは確かめません（確認のために送信先へアクセスしない）。`compare` は常に LLM が要るので、ルールだけの採点にはなりません。
- 精度はルールだけの基準線（`--model mock` 相当）まで下がります。テーマ・名前を LLM で決めるには、Ollama を起動して作り直してください。

## 中身の読み取り（対応形式・文字コード・OCR）
本文の取り出しは core（`dlorg/extract.py`。Rust 版は `extract.rs`）が正です。組み込み先で同じ読み取りを持たず、計画の `content` を使ってください。

| `content.status` | 意味 | 例 |
|---|---|---|
| `text` | 本文を読めた | テキスト・Office・文字のある PDF |
| `listing` | 中身の一覧だけ読んだ | zip（先頭40件の名前） |
| `empty` | 読める形式だが文字が無い | スキャン PDF、空のファイル |
| `image` | 画像。本文は無い | `--images` のときだけ、画像のままモデルに見せる |
| `unsupported` | 中身を読まない形式。名前と拡張子だけで判定 | `.exe`、`.doc`（旧形式）、アプリ固有の形式 |
| `error` | 壊れている（`reason: broken`）／開けない（`reason: io`） | 拡張子と中身が違う docx |
| `unavailable` | 読むためのライブラリが入っていない（`reason` はその名前） | pypdf の無い環境の PDF |

- **読む形式**：テキスト（`.txt .md .csv .json .xml .log .html .htm .ics .vcf .yaml .yml`）、Office（`.docx .xlsx .pptx .xlsm`）、PDF（先頭2ページ）、zip（中身の名前の一覧）。読むのは先頭の `llm.text_chars` 文字（既定 900）だけです。Python からは `extract.formats()` で、いま使える道具（PDF の読み取り・描画、画像の縮小）を含めて一覧を取れます。
- **文字コード**（テキスト形式。`content.encoding` に結果が入る）：BOM 付き UTF-8（`utf-8-sig`）・UTF-16（`utf-16-le` / `utf-16-be`）→ BOM の無い UTF-16（英数字の多いもの）→ UTF-8 → cp932（Shift_JIS）→ どれでもなければ不正なバイトを捨てた UTF-8（`unknown`）。読む量の上限で**末尾の1文字が途中で切れても、それを捨てて読む**ので、切れた UTF-8 を Shift_JIS と取り違えて文字化けすることはありません。
- **OCR は持ちません**。画像とスキャン PDF は、`--images`（API は `images=True`）のときに**画像のまま**、画像を読めるモデルに見せます（スキャン PDF の1ページ目の画像化は extras `images`＝pypdfium2 + Pillow、または PyMuPDF。Rust 版はページを描画せず、1ページ目に貼られたいちばん大きい画像を取り出す：JPEG と、グレー・RGB・CMYK・1ビットの白黒。CCITT・JBIG2・JPEG 2000 の画像は取り出せず、画像なしで判定する）。ローカルの OCR を足すかどうかは未定です。
