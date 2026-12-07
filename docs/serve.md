# ローカルHTTP API（`seiton serve`）

[README に戻る](../README.md) ・ [他のソフトから使う](integration.md)

Python を呼べないアプリ（Tauri・C# など）から、子プロセスの JSON ではなく HTTP で使いたいとき用です（任意）。
```powershell
seiton serve                       # 127.0.0.1:8765 で待ち受ける。--port 0 なら空いているポート
seiton serve --print-openapi       # OpenAPI の定義だけを出す（schema/openapi.json と同じ）
```
起動すると、**標準出力の1行目**に接続情報の JSON（`{"url", "token", "pid", "version"}`）が出ます。親プロセスはこれを読んで接続します（人向けの表示は標準エラー）。トークンを固定したいときは、環境変数 `SEITON_TOKEN`（16文字以上）で渡します（コマンドラインには出さない）。
```powershell
curl -H "Authorization: Bearer <token>" http://127.0.0.1:8765/health
curl -H "Authorization: Bearer <token>" -d "{\"targets\":[\"C:/Users/me/Downloads\"],\"model\":\"qwen3.5:4b\"}" http://127.0.0.1:8765/plan   # → 202 {"job_id": ...}
curl -H "Authorization: Bearer <token>" http://127.0.0.1:8765/jobs/<job_id>                  # status が done なら result.plans に計画
curl -H "Authorization: Bearer <token>" -d "{\"job_id\":\"<job_id>\"}" http://127.0.0.1:8765/apply                  # dry-run
curl -H "Authorization: Bearer <token>" -d "{\"job_id\":\"<job_id>\",\"execute\":true}" http://127.0.0.1:8765/apply  # 実際に移動
curl -H "Authorization: Bearer <token>" -d "{\"log\":\"apply_log_<日時>.csv\"}" http://127.0.0.1:8765/undo
```
| エンドポイント | 内容 |
|---|---|
| `GET /health[?model=]` | 動作確認。LLM に接続できるかも返す |
| `POST /plan` | 計画を作るジョブを開始（202）。`targets`・`model`・`images`・`limit`・`allow_cloud`。ジョブは1本ずつ順に実行 |
| `POST /classify` | 選んだファイル（最大 50 件）だけを、その場で判定して計画を返す（200。ジョブにしない）。`target`・`files`（`target` からの相対パス）・`model`・`images`・`allow_cloud`。フォルダ全体は走査しないので、重複・旧版の判定は選んだ中だけ。機密・クラウドの安全策は `plan` と同じ。Python からは `api.plan_files()` |
| `POST /warmup` | モデルを先に読み込む（Ollama。最初の判定の待ちを先に済ませる）。クラウド・OpenAI 互換は何もせず `ok: false` |
| `GET /jobs` / `GET /jobs/<id>` | ジョブの一覧／状態・進捗・結果（`result.plans` は対象の順の計画JSON、`result.exit_code` は 0 か 4）。`position`（`target_index`・`done`・`total`・`current`）で LLM の進み具合が分かる。状態は `queued` / `running` / `done` / `error` / `cancelled` |
| `POST /jobs/<id>/cancel` | 待機中のジョブはすぐ `cancelled`、実行中のものは次の1件の前で止まり、そこまでの計画が `result.plans` に残る（未判定の分は `review`、`cancelled: true`）。終わったジョブは 409。中断したジョブの `job_id` では `apply` できない（計画を直接渡す） |
| `GET /jobs/<id>/events` | 進み具合を Server-Sent Events で受け取る（ポーリングの代わり）。`progress`（1件ごと）→ `target`（対象1つの計画ができた。`summary`）→ `end`（`status`）。`Last-Event-ID` で続きから。ジョブが終わると閉じる |
| `POST /apply` | `plan`（計画JSON）か `job_id`（＋`index`）で渡す。**`execute: true` のときだけ移動**（既定は dry-run） |
| `POST /undo` | `log`（出力フォルダの `apply_log_*.csv`） |
| `POST /corrections` | 計画の1行への訂正を記録する（`plan` か `job_id`、`path`、`after`＝直した項目だけ `{"theme", "title", "doc_date", "kind"}`）。設定は書き換えない（[訂正から学ぶ](configuration.md#訂正から学ぶseiton-learn)） |
| `POST /shutdown` | 終了 |
| `GET /openapi.json` | 定義（`schema/openapi.json`） |

エラーは `{"error": {"code", "message"}}`（`code` は CLI の終了コードと同じ意味: 1 想定外／3 入力・設定／5 クラウド送信が未確認）です。

## 守り
ファイルを動かせる API なので、次の守りを入れています。
- ループバック（127.0.0.1 など）でしか待ち受けません。それ以外のアドレスは起動時に拒否します。
- 全リクエストにトークンが要ります。`Host` がループバック以外のもの（DNS rebinding）と、`Origin` ヘッダのあるもの（ブラウザからの別オリジン）は、トークンがあっても拒否します。CORS のヘッダは出しません。つまり、開いているWebページから勝手に呼ぶことはできません。
- `apply` は `execute: true` と明示したときだけ動かします。`undo` が読めるのは出力フォルダ内の `apply_log_*.csv` だけです。
- クラウドのモデルは、リクエストごとに `allow_cloud: true` を付けたときだけ使えます（付けないとジョブが code 5 で失敗し、何も送りません。機密は常に送られません）。
- リクエストの大きさは 32 MiB までです。想定外のエラーでも、パスなどの詳細は返しません。
