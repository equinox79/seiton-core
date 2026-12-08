# Seiton-core（旧 dl-organizer）— 引き継ぎメモ（Claude Code 用）

**雑多に置かれたファイルを整理整頓する**ツール（ダウンロード・デスクトップ・書類置き場など、対象のフォルダは問わない。既定の対象がダウンロードなだけ）。**ローカルの軽量LLM（Ollama）で**整理する。
claude.ai のチャットで設計・評価し、Claude Code で `apply` / API 化 / テストまで進めた。

## 目的とゴール
- 最終ゴール：実行（定期実行）すると、指定したフォルダ（ダウンロード・デスクトップなど）が勝手にきれいになる。
- **既定はローカルの軽量LLMで動くこと**。賢さはプロンプト・few-shot・ルール・評価セットで補う。
- **目指す形（合意済み）**：
  1. **他のソフト・言語（Rust / Tauri / C# / Python など）から呼びやすい**。境界は「計画JSON」。
  2. **様々なローカルモデルに対応**（Ollama、OpenAI互換サーバー＝LM Studio / llama.cpp / vLLM など）。
  3. **設定すれば Claude API などクラウドも使える**（ただし下の「クラウドLLMの安全策」を守る）。
  4. このリポジトリ単体でも、付属の簡易CLIで使える。
- 現状：`plan`（計画JSON・HTML・CSV）、`apply`（既定は一覧のみ／`--execute` で移動）、`undo` まで実装済み。`plan --json -` / `apply --json` / `undo --json` と終了コードも定義済み。`--model` は `providers`（ollama / openai互換 / anthropic）で選ぶ。クラウドの安全策も実装済み。テスト464件（Rust 版の golden 照合を含む。ほかに skip 3）。LLM の提案名には本文との照合結果 `evidence` が付く（#25）。対象直下のファイルの行には中身を読めたか `content`（status：text / listing / empty / image / unsupported / error / unavailable。テキストは `encoding` も）が付く（#27。文字コードは BOM・UTF-16・末尾で切れた1文字を捨てる。OCR は持たない）（CI は Windows / Ubuntu / macOS × Python 3.10・3.12 で通る。package / exe は Windows のみ）。`serve`（ローカルHTTP API。トークン認証・Host/Origin検査・apply は execute:true 明示）も実装済み。言語の設定化（`language: ja|en`、`roles`・`kinds`、`dlorg/data/locales/en/`）と英語 README も実装済み。複数の対象（`--target` 複数／`config.targets`）と対象ごとのプロファイル（`desktop` はショートカットと直下のフォルダを動かさない）も実装済み。`run`（定期実行：plan → dry-run → HTMLレポート。**ファイルは動かさない**）も実装済み。配布（`pip install .` / `dist\seiton.exe`）も対応済み。
- GitHub：`equinox79/seiton-core`（Private）。MIT。CI は Windows / Ubuntu / macOS × Python 3.10・3.12 で `pytest`（package / exe は Windows のみ）。

## 実行環境
- Windows が本命（開発・利用環境。GPU は VRAM 8GB 級）。Python 3.10以上（開発は3.12）。Ubuntu / macOS は CI でテストが通る。
- Ollama：既定モデルは `qwen3.5:4b`（`dlorg/data/config.json` の `models` の先頭）。比較用に `qwen3.5:9b`、`gemma4:e4b`。
- インストール：開発は `pip install -e ".[dev]"`、通常は `pip install .`（`seiton` コマンド＝`python organize.py`）。`pytest` は Ollama なしで動く。
- **配布**：公開データ（`config.json`・`prompts/`・`eval/gold.jsonl`）は **`dlorg/data/`（パッケージ内）** にあり、wheel と exe に同梱される。exe は `.\build_exe.ps1`（`dist\seiton.exe`、約70MB）。**ビルドは専用venv（`%TEMP%\seiton-build`）で行う**（普段のPythonに torch 等が入っていると exe が数GBになり、F: が埋まる）。

## 使い方
```powershell
python organize.py plan --json out\plan.json     # 整理計画（何も動かさない）。HTML/CSVは out\ に出る
python organize.py apply out\plan.json           # 何をどこへ動かすか一覧だけ（dry-run）
python organize.py apply out\plan.json --execute # 実際に移動
python organize.py undo out\apply_log_<日時>.csv # 取り消し
python organize.py plan --images                 # 意味のない名前の画像・スキャンPDFも画像としてLLMに見せる
python organize.py plan --model mock             # Ollamaなし（キーワード判定のみ。基準線）
python organize.py compare --gold-only           # 正解データで採点（モデル比較）
python -m pytest -q                              # テスト
```
他のソフトから：`from dlorg import api` → `api.plan()` / `api.plan_files()`（選んだ数件だけ。`serve` は `POST /classify`、#24）/ `api.apply_plan()` / `api.undo()`。計画の形は `schema/plan.schema.json`、`apply` / `undo` の結果は `schema/result.schema.json`。
子プロセスで呼ぶなら `--json`（`plan` は `--json -`）。**標準出力はJSONだけ、進捗・表示は標準エラー**。終了コード：0 成功／1 一部失敗（apply の移動失敗・undo で戻せないもの。「見送り」は失敗ではない）／2 引数／3 入力エラー（`--json` のときは `{"error": {"code", "message"}}`）／4 LLM に接続できない（`plan`。全問い合わせが失敗。計画JSONは出る。**#34 以降、問い合わせ前の疎通確認（`api.llm_unavailable`）で使えないと分かれば、問い合わせずにルールだけで判定して 0**＝計画に `llm_unavailable`・`llm_offline`、キャッシュの答えは使う。`--require-llm`／設定 `llm.require` で従来どおり。クラウドと compare は確かめない。Rust 版も同じ＝`Classifier::unavailable`・`Answer::Offline`）／5 クラウド送信が未確認（何も送っていない）。プロバイダの設定ミスは 3。`main()` は終了コードを返す。

## 構成
| ファイル | 役割 |
|---|---|
| `dlorg/api.py` | **公開API（他のソフトはここだけ使う）**：`plan` / `plan_items` / `to_plan` / `save_plan` / `load_plan` / `plan_moves` / `apply_plan` / `undo`、設定読み込み（`load_config`、`.local` の重ね合わせ）、LLM問い合わせとキャッシュ |
| `dlorg/server.py` | `seiton serve`：ローカルHTTP API。plan はジョブ（1本ずつ順に実行）。`openapi_spec()` が定義の元（`schema/openapi.json` と一致させる） |
| `dlorg/mcp_server.py` | `seiton mcp`：MCP サーバー（標準入出力。SDK は任意の extras `[mcp]`、mcp 2.x の `MCPServer`）。道具は **plan / explain / apply_plan の3つだけ**（生の操作は出さない・増やすなら #21 の方針を確認）。`Service`（SDK 不要・テストはここ）＋`build_server`。計画は plan_id でサーバーが保持（書き換え不可）、exclude は減らす方向だけ、実行は同じ exclude の dry-run 後のみ・使い捨て、`--read-only`、クラウドは起動時の `--allow-cloud`（呼び出し側は決められない）。道具の説明・エラーは英語固定。標準出力はプロトコル専用 |
| `dlorg/runner.py` | 定期実行 `run`（対象ごとに計画。1つが失敗しても続け、終了コードは最大）：LLM が止まっていてもルールだけで計画する（理由は対象の `reason`。`llm.require` が真なら従来どおり疎通確認（`Client.health()`）で `skipped`）→ plan → dry-run → `out/latest.html`・`last_run.json`・`runs/<時刻>/`。ロック（`out/run.lock`）と古い結果の整理。例外は投げず記録に残す。`schema/run.schema.json` |
| `organize.py` | 付属の簡易CLI（plan / compare / apply / undo）と採点。ロジックは持たず `api` を呼ぶ |
| `dlorg/paths.py` | 置き場所の解決。公開データは `dlorg/data/`（`public()`）、個人用 `*.local.*` は `SEITON_HOME` → リポジトリ直下（clone 時）→ `%LOCALAPPDATA%\Seiton-core` の順に探す（`resolve()` / `local_file()`）。出力の既定は `out_dir()` |
| `dlorg/messages.py` | CLI・API が人に見せるメッセージの日本語／英語カタログ（`tr()`）。新しい表示文は、ここにキーを足して日英両方を書く |
| `dlorg/rules.py` | LLMを使わない部分：走査、SHA-256重複、削除候補、テーマのキーワード判定、改名の正規化、機密判定（Luhn付きカード番号）、`finalize` |
| `dlorg/api.py` の進捗・中断 | `plan(on_progress=, cancel=)`・`plan_iter()`。中断した計画は `cancelled: true`、未判定の分は `review`（apply は動かさない）。本体は `_plan_steps`（ジェネレータ）。`serve` のジョブ中断と CLI の Ctrl+C（1回目＝いまの1件のあとで止める、2回目＝即時。終了コード 130）も対応済み |
| `dlorg/extract.py` | 中身の取り出し（`read()` が本文と `content` を返す。`text_of()` は本文だけ。`formats()` が対応形式の一覧。PDFの本文は pypdf。画像の縮小・PDF1ページ目のPNG化は pypdfium2 + Pillow（extras `images`）。PyMuPDF は任意で、入っていれば優先。Office XML、テキスト、zipの中身一覧）。無いライブラリの分は判定を省く |
| `dlorg/llm.py` | プロバイダ：`Ollama`（`format`=JSONスキーマ、`think:false`、温度0）／`OpenAICompat`（`response_format`。json_schema→json_object→なし と落とす）／`Anthropic`（tool use を `tool_choice` で強制）／`Mock`。`resolve` / `make_client` が `--model` を解決。クラウドは同意まで通信しない |
| `dlorg/report.py` | CSV と 1枚HTML（フィルタ付き）、run の結果HTML、モデル比較HTML。見出し・ラベルは `messages.py` の `rp.*`（行のキー・判定の値 `判定`/`削除候補` などは内部名で日本語のまま） |
| `schema/plan.schema.json` | 計画JSONの契約（言語非依存） |
| `schema/result.schema.json` | `apply` / `undo` の結果JSONと、入力エラー（`error`）の契約 |
| `dlorg/rulecheck.py` | `seiton rules-check`（#22）：キーワード辞書の点検。読み取りのみ・LLM なし。キーワード（`theme_keywords` を外側の `|` で分けたもの。先頭の `(?i)` は各語に付け直す）ごとの当たり、当たらない語、パスが複数テーマに当たるファイル、ルールで決まらないファイル名に多い語（候補）。判定は `rules.keyword_theme` と同じ |
| `dlorg/learn.py` | `seiton learn`（#19）：訂正から学ぶ。`api.record_correction` が `learn/corrections.local.jsonl` に記録 → `suggest` がキーワード・few-shot の候補（`learn/candidates.local.jsonl`、confirmed: false。キーワードは gold でルールだけの判定を比べ `broken` を出す）→ `adopt` が confirmed だけ書く（キーワード＝`config.local.json` の `theme_keywords_extra`、few-shot＝`prompts/fewshot.local.jsonl`、無ければ同梱を写してから）。gold にあるファイルは few-shot にしない・broken>0 は取り込まない・機密は本文を記録しない。`theme_keywords_extra` は `load_config`（`learn.apply_extra`）と Rust の `Config::load` が、テーマの順を変えずに末尾へ `\|語` でつなぐ。記録は `serve` の `POST /corrections` からもできる（MCP には足さない＝#21）。**自然言語ルール**は設定の `rules_text`（文字列か並び）：`llm.user_rules` / `with_rules` がシステムプロンプトの末尾に見出し（`llm.rules_heading`。`prompt.*` にしないのは en の版を変えないため）付きの箇条書きで足し、`prompt_version` にも含める（空なら従来と一字も同じ）。クラウド（`public_prompts`）には送らない。Rust は `Prompts::with_rules`（golden で照合）。訂正からルールの候補を作る機能は無い |
| `dlorg/data/config.json` | 公開用の既定：テーマ（10種）、キーワード辞書（**上から順に優先**）、機密パターン、意味のない名前のパターン、ルールの閾値、`apply` の設定 |
| `dlorg/data/prompts/system.md` / `fewshot.jsonl` | LLMへの指示とfew-shot（公開用は一般化済み）。**few-shotに評価セットと同じファイルを入れないこと** |
| `dlorg/data/locales/<言語>/` | 言語別の同梱データ（`config.json` はテーマ・roles・kinds・apply・rules.never_delete_themes・theme_keywords の上書き、`prompts/`、`eval/gold.jsonl`）。`paths.public/resolve(..., lang=)` が引く。個人用 `*.local.*` が常に優先 |
| `dlorg/goldsuggest.py` | 評価セット拡充の補助：候補づくり（`suggest`。クラウドのモデルは拒否、機密は除外）と取り込み（`adopt`。確認済み・既知のテーマのみ）。`SEITON_HOME` があればその中だけを読み書きする（テストが実データに触れないため） |
| `dlorg/data/eval/gold.jsonl` | 公開用のダミー（3件）。実データは `eval/gold.local.jsonl`（リポジトリ直下） |
| `seiton.spec` / `build_exe.ps1` | PyInstaller の設定とビルド・動作確認スクリプト（`.ps1` は UTF-8 BOM 付き。Windows PowerShell 5.1 でも動かすため。BOM を外さない） |
| `tests/` | rules / apply・undo / 計画JSON・スキーマ / CLI（`--json`・終了コード）／providers・クラウド安全策（`test_providers.py`）のテスト。公開用 `dlorg/data/config.json` だけを読む（`.local` に依存しない） |

## 個人の中身は `*.local.*` に置く（git 管理外）
**場所はリポジトリ直下のまま**（`dlorg/data/` には置かない。置くと wheel / exe に入りかねない。`test_no_personal_files_inside_the_package_data` が見張っている）。
`config.local.json`（`themes` と `theme_keywords`。手元は趣味のテーマを1つ足した11種）、`prompts/system.local.md`、`prompts/fewshot.local.jsonl`、`eval/gold.local.jsonl`。`documents` プロファイルの `exclude_folders` も手元で足している（`profiles.documents.exclude_folders`。**リストは上書きされるので、公開側の全件＋手元の分を書く**。公開側が増えたら手元にも反映する）。
読み込みは `.local` 優先。`config.local.json` は**書いた項目だけ上書き**し、辞書は再帰的に重ねる。
**キー順は「個人用のキー → 公開側の残り」**（`api._merge`）。`theme_keywords` は順序が優先順位なので、ここを崩すと採点が落ちる（過去に個人用の追加テーマが後ろに回って mock が 80.6%→77.8% に下がった）。
**`*.local.*` と `out/` をコミットしない。**

## 決定事項（ユーザーと合意済み）
- **フォルダ分けは「年＼テーマ」**。公開用の既定は10種（学校・受験／家族・旅行・行事／健康・医療／お金・保険・公的書類／住まい・管理組合／仕事・学習／PC・IT・ソフト／機密・認証情報／写真・画像／その他）。手元はこれに趣味のテーマを1つ足した11種。
- **ファイル名は `YYYY-MM-DD_内容.ext`**（日付が本文に無ければ日付なし）。
- **改名するのは意味のない名前だけ**（ハッシュ名・UUID・download・無題・Scan… など。`meaningless_name_pattern`）。読める名前はテーマだけ判定し、名前は変えない。
- **ファイル名に使う日付**：案内・要項・日程表 → 開催日（期間なら初日）／請求・領収・通知・証明・申込 → 発行日／議事録・メモ・資料 → 会議の日・書いた日。ダウンロード日は使わない。
- **写真の書き出しzip（Photos-001…、AmazonPhotos…）は名前を変えない。**
- **削除の判断にLLMを使わない**（ルールのみ：完全重複、ダウンロード途中、旧版／90日超のインストーラ、ドライバ展開フォルダ、保存Webページの付属、空フォルダ）。重要書類テーマは削除候補から外す。
- **`apply` の仕様**：
  - 移動先は `<対象フォルダ>\_整理済み\年\テーマ\`（中の分け方は `apply.dest_template`／`profiles.<名前>.dest_template` で変えられる。既定 `{year}/{theme}`。#26。Rust 版も同じ）（提案名があれば改名）。削除候補は `<対象フォルダ>\_to_delete\`（元の相対パス。**完全削除はしない**）。設定は `dlorg/data/config.json` の `apply`。
  - 動かさない（「見送り」と理由を表示）：更新7日未満、機密（`sensitive`）、要確認、計画の作成後に変更されたファイル、ファイル名にパス区切りなどを含む提案。
  - 移動先は必ず `_整理済み` / `_to_delete` の中（計画JSONが外部ツール製でも範囲を越えさせない）。同名は上書きせず連番。移動前後でサイズ・SHA-256 を確認。
  - `out\apply_log_*.csv`（元パス・新パス・SHA-256）を書き、`undo` で戻す。元の場所に別ファイルがある／移動後に内容が変わっている場合は戻さず報告。
  - `_整理済み` と `_to_delete` は次回以降の走査から除外。
- dry-run が既定。ファイルを変更する機能は明示フラグ（`--execute`）でのみ動かす。

## クラウドLLM（Claude API など）の安全策（実装済み。変更するときも必ず守る）
雑多に置かれたファイル（ダウンロードなど）には個人情報・認証情報が含まれる。クラウドに送ると本文・画像が外部に出る。
- **既定は常にローカル**。クラウドは `providers.<名>.enabled=true` にしたときだけ使う。`127.0.0.1` 以外へ送るものは種類を問わずクラウド扱い（`llm.make_client`）。
- **機密と判定したファイルは送らない**。判定はルールだけ（`api.cloud_guard`：テーマ＝機密・認証情報、Luhn、パスワード語）。**出口は `api.ask()` の1か所**で、plan も compare もここを通る。新しい呼び出し経路を作るときも `ask()` を使い、直接 `classify` を呼ばない。送らなかった件数は `llm_skipped`。
- **画像は別スイッチ**（`allow_images`、既定 false）。
- **初回は「何が送られるか」を表示して確認**（`api.authorize` / `format_disclosure`）。記録は `out/cloud_consent.json`（送信先・モデル・画像・文字数・プロンプトが変わると再確認）。**確認なしでは `classify` が `ConsentRequired` を投げる**（`ask()` はこれを握りつぶさない）。CLI は対話の y/N、自動実行は `--allow-cloud`、どちらも無ければ終了コード 5。
- **個人用の `*.local.*` のプロンプト・few-shot は送らない**（`paths.public`、クラウドは `public_prompts`）。キャッシュ名もそれに合わせる。
- APIキーは環境変数（`api_key_env`）。設定に `api_key` があればエラー。エラー文にキーが混ざらないよう伏せる（`llm._post_json`）。
- 注意：クラウドの実モデル（Claude）での動作・精度は未検証。テストは通信を差し替えて、送信形式と安全策だけを確認している。

## 評価の推移（実データ72件。手元の `eval/gold.local.jsonl`）
| 時点 | モデル | テーマ | 日付 | 名前の近さ | 機密の検出 | 秒/件 |
|---|---|---|---|---|---|---|
| 初回 | qwen3.5:4b | 76%（採点基準修正後 90%） | 68% | 0.61 | 4/7 | 2.7 |
| プロンプト改善1 | qwen3.5:9b | 94% | 74% | 0.62 | 4/7 | 5.1 |
| 〃 | qwen3.5:4b | 94% | 78% | 0.63 | 4/7 | 1.1 |
| 〃 | gemma4:e4b | 90% | 74% | 0.63 | 6/7 | 1.0 |
| 日付方針の統一後 | **qwen3.5:4b** | **96%** | **83%** | 0.62 | 5/7 | 1.1 |
| 基準線 | mock | 81% | 61% | 0.25 | 0/7 | — |
| 2026-12-05 再採点（79件＝72＋`gold-suggest` で足した画像6・スキャンPDF1の計7） | qwen3.5:4b | 96.2% | 84.8% | 0.65 | 未集計 | 2.0 |
| 〃 | mock | 75.9% | 60.8% | 0.24 | — | 0.0 |
| 2026-12-08 キャッシュなしで再問い合わせ（79件。Ollama 0.40） | qwen3.5:4b | 93.7% | 84.8% | 0.66 | 未集計 | 1.7 |
| 〃（OpenAI互換口 `/v1`・`extra_body: {"reasoning_effort": "none"}`） | qwen3.5:4b | 93.7% | 83.5% | 0.65 | 未集計 | 1.8 |
| 〃（OpenAI互換口・思考あり） | qwen3.5:4b | 11.4% | 49.4% | 0.06 | — | 19.9 |

結論：**qwen3.5:4b を既定**（9Bと精度同等で5倍速い）。gemmaは機密検出が良いが画像に弱い。
2026-12-08：OpenAI互換の口は実サーバー（Ollama の `/v1`）で確認済み。**思考モデルは `extra_body` で思考を切らないと、思考だけで文脈（4096）を使い切り回答が空になる**（`finish_reason: length`）。キャッシュなしの 4b が 96.2%→93.7%（2件差）になったのは、#27 の読み取りの変更が原因ではない（正解データのファイル 78件で、#27 の前後の本文は同一）。12-05 はキャッシュ込みの値なので、Ollama の版の違いか揺らぎ。
再採点（2026-12-05）：*.local.* 分離のあとの実モデル（qwen3.5:4b）の数値は、分離前（96% / 83%）とほぼ同じ → 分離で精度は落ちていない。
**注意：足した7件は、モデル自身の提案を人が確認して採用したもので、4b は7件すべて正解になる（独立した正解ではない）。** したがって 72→79 件での数値の変化は、モデルの実力の変化を表さない。画像・スキャンの精度を測るには、**モデルの提案を使わずに人が付けた正解**（提案と違う、または提案を見ずに付けたもの）を足す必要がある。候補の残り23件は、人が直したものだけを足すこと。
mock の回答はキャッシュしない。実モデルのキャッシュは `out\cache_<model>_<プロンプト版>.jsonl`（設定を変えた検証は新しい `--out` で）。

## 既知の課題
- 本文に無い名称を作る幻覚が少し残る（実在の大会名を別の大会名にしてしまう、など）。名前は「提案」として扱う。
- OCRの読み違い（固有名詞の1文字違い、など）。
- 書類の写真が `kind=写真` と判定され、テーマが「写真・画像」のまま残ることがある。
- 機密の誤検出：本文に "password" の語があるだけの資料（技術資料のPDFなど）。
- 「その他」に残るもの：アプリ固有形式（.xcf .af .dzvc .aly など）、中身の読めないファイル。
- 画像判定（`--images`）は評価セットに正解が少なく、精度を十分に測れていない。
- 濁点が分解形（NFD）のファイル名がある。照合は NFC 正規化で対応済み。
- Windows が本命（パス・フォルダ名・日本語のテーマ）。Ubuntu / macOS は CI でテストが通るだけで、実機の使い込みは未了。
- 整理対象の既定は `~/Downloads`（Windows では `%USERPROFILE%\Downloads`）。走査時に自分自身のフォルダと `_整理済み`・`_to_delete` を除外する。

## 次のタスク（優先順）
（1. LICENSE と CI、2. JSON出力の整理、3. `providers` は完了。公開範囲は Private のまま。Public 前の点検は 2026-12-05 に実施：履歴・追跡ファイルに個人情報・秘密なし、CLAUDE.md は一般化済み。PyMuPDF（AGPL-3.0）は必須依存から外し、任意にした（#6。必須は pypdf＝BSD。pypdfium2・Pillow は extras `images`）。切り替えはユーザーが行う。**2026-12-07：履歴に残っていた個人のテーマ名を `git filter-repo` で置換し、master と v0.1.0 を force push 済み**（退避は手元の `%TEMP%\seiton-before-rewrite.bundle`。GitHub 上は古いコミットが SHA 指定でまだ取れるため、Public にする前にサポートへキャッシュ削除を依頼するか、新規リポジトリにする）。他の clone は `git fetch && git reset --hard origin/master` で合わせ直す。）
3 の残り：実モデルでの確認（LM Studio / llama.cpp で `lmstudio/…`、Claude で `claude`）。`compare --gold-only --models claude` で採点し、qwen3.5:4b と比べる。クラウドで compare するときは、機密の正解データは送られず採点から外れる（`skipped`）。
（4. `serve` は完了：`dlorg/server.py`（標準ライブラリのみ）。守り＝ループバックのみ・全リクエストにトークン・Host/Origin 検査・CORS なし・execute:true 明示・undo は出力フォルダの apply_log_*.csv のみ・クラウドは allow_cloud 明示。`schema/openapi.json` は `serve --print-openapi` で再生成（テストが最新か確認）。ジョブの中断（`POST /jobs/<id>/cancel`、状態 `cancelled`、`position` で進捗）は実装済み（#20）。SSE（`GET /jobs/<id>/events`）とモデルの事前読み込み（`POST /warmup`）も実装済み（#23）。Tauri からの実利用は未確認。）
（6. 定期実行 は完了：**ユーザーと合意済みの方針＝レポートだけ。自動で `--execute` はしない**（CLAUDE.md の「dry-run を見せて合意を取る」を守る）。自動移動を入れるなら、上限件数・対象テーマ・undo ログの扱いを決めてから、明示のフラグで。**スケジュールの登録はコアに持たない**（#18。組み込み先のアプリが決める。コアの API・serve・MCP に定期実行を足さない）。登録用の `register_task.ps1` は 2026-12-07 にユーザーの判断で削除した（未使用だった。単体利用の人は `schtasks` / cron から `seiton run` を呼ぶ。手順は `docs/usage.md`）。）
（5. 配布 は完了：`pip install .` と `dist\seiton.exe`。Tauri の sidecar での実利用は未確認。署名なしの exe はウイルス対策ソフトに誤検知されることがある。**exe は GitHub Releases で配布する（2026-12-07 にユーザーが方針変更）**：`.github/workflows/release.yml`（タグ `v*` の push で `build_exe.ps1` → `seiton.exe` と `SHA256SUMS.txt` を Release に添付。手動実行はビルドと Artifacts のみ）。CI の exe ジョブはビルドと動作確認だけ。署名なし（誤検知の注意を Release 本文と `docs/install.md` に記載）。既定のビルドは PyMuPDF を含まない＝AGPL は及ばない。**初回リリース v0.1.0 は 2026-12-07 に公開済み**（workflow_dispatch で事前確認 → タグ push。リポジトリが Private のため Release も非公開）。）
（7. デスクトップ対応 は完了：`--target` 複数・`config.targets`・`profiles`。`api.resolve_targets` / `target_options`、`rules.scan(keep_ext, keep_folders)`。`run` の記録は schema_version 2（`targets` 配列）。実機のデスクトップでの確認は未了。）
8. **評価セットの拡充**（道具は実装済み・**正解の確認は人の作業**）：`gold-suggest` が、正解データに無い画像・スキャンPDF・zip の候補を、ローカルモデルの提案つきで `eval/gold.candidates.local.jsonl` に書く（`confirmed: false`）。人が直して `confirmed: true` にし、`gold-suggest --adopt` で `gold.local.jsonl` に追記する。**モデルの提案を確認なしに正解へ入れない**（採点が自己採点になるため）。手元の正解は 72件中 PDF 56・画像 2・zip 0・スキャン 0 なので、まずここを埋める（対象になりうるのは画像746・スキャン56・zip143）。間違いを見つけたら同じ要領で足して再採点。取り込み後は `compare --gold-only` で数値を取り直し、上の「評価の推移」に追記する。
（9. 英語README・言語の設定化 は完了：`README.en.md`、`config.language`（環境変数 `SEITON_LANGUAGE`）、`config.roles`（コードが特別扱うテーマ名）、`config.kinds`、`unsure_title_pattern`、`dlorg/data/locales/<言語>/`。ロケールは `api.load_config` で重ねる（`theme_keywords` だけ置換、他は深く重ねる）。**CLI のメッセージは `dlorg/messages.py`（`tr("キー", 値=...)`。ja/en の辞書。言語は `load_config` が設定。キーと{置換名}の一致は `tests/test_messages.py` が確認。日本語の文言は変えない＝同意記録の指紋（`prompts` の文字列）と既存テストが依存）で英語対応済み（HTMLレポート・CSV見出しを含む）。計画の `reasons`（rules.py の `why.*`）と `serve` のエラー `message`（`srv.*`。言語はサーバーのグローバル設定。リクエストごとの切替は未対応）も対応済み。LLMへの問い合わせ文の枠組み（`prompt.*`。`tr_in(lang, ...)` でクライアントの `cfg["language"]` から選ぶ。ja は一字も変えない＝キャッシュ・同意の指紋。ja 以外は `prompt_version` に含める）と gold の確認ページ（`gr.*`）も対応済み。残り：OpenAPI の説明文は日本語固定**。英語の実モデルでの採点も未了。）

## Rust 版（`rust/`、issue #29・#30–#33。Python 版が基準）
- 構成：`crates/core`（走査・ルール・本文取り出し・LLM プロバイダ・クラウドの安全策・apply/undo・`api`＝JSON 入出力）、`crates/ffi`（cdylib。C ABI は `seiton_call(command, request_json)` / `seiton_free`。進捗・中断つきは `seiton_call_ex(command, request_json, on_progress, user_data)`：plan で1件ごとに `{"done","total","current"}` を渡し、0 以外が返ると次の1件の前で止める＝`cancelled: true`。core 側は `api::call_ctl`）、`crates/cli`（`seiton-rs`）。
- **合格条件は golden（`tests/golden/`）**：Python 版が出した計画・ルール関数の入出力・LLM への送信内容・apply/undo の結果と Rust 版が一致すること。Python 側の挙動を変えたら `python -m tests.golden.generate` / `gen_rules` / `gen_llm` / `gen_apply` で書き直して差分をレビュー（pytest が最新かを確認する）。golden は公開データだけ（個人用 `*.local.*` を混ぜない）。
- 安全策は Python 版と同じ：apply は `execute: true` の明示だけ、クラウドは `allow_cloud` の明示と初回同意、機密は送らない、`api_key` の設定はエラー。
- スキャン PDF の1ページ目（`--images`）は、描画せずに貼られた画像を取り出す（`extract::pdf_page_png_b64`。JPEG・Flate／圧縮なしの 8 ビット グレー/RGB/CMYK・1 ビット白黒。CCITT・JBIG2・JPX は `None`＝画像なしで判定）。Python 版の描画とはピクセルが一致しないので golden では照合しない。
- ARM64：CI の `rust-arm64` ジョブが x64 ランナーでクロスビルドし（ring 用にランナーの LLVM の clang）、PE のマシン種別を確かめて成果物に上げる。手元には clang が無いのでビルドできない。
- Apple Intelligence（#31）：`type: "apple"` のプロバイダ（Rust 版だけ。Python 版は未対応＝`bad_type`）。Swift 製の補助コマンド `rust/helpers/seiton-fm/`（Foundation Models。macOS 26・Apple Silicon）を1件ごとに起動し、標準入出力の JSON（版 1。形は同 README）でやりとりする。オンデバイスなのでクラウド扱いにしない・画像は渡さない・macOS 以外は `llm.apple_not_macos`（`make_client_on` で OS を差し替えてテスト）。few-shot は指示の後ろに例として並べ、文脈に入らなければ半分ずつ減らす。CI の `apple-helper` ジョブ（macos-26）はビルドとやりとりの形だけ。
- 未了：Apple Intelligence の実機での推論・精度の確認、ARM64 の実機確認、`release.yml` への組み込み（Release は Python 版の exe のまま）。
- ビルド：`cd rust; cargo test --locked`（CI の rust ジョブは fmt / clippy / DLL の呼び出し確認も行う）。F: の空きが少ないときは `CARGO_PROFILE_DEV_DEBUG=0` `CARGO_PROFILE_TEST_DEBUG=0` でデバッグ情報を切る（PDB エラー LNK1318 の原因は容量不足だった）。

## 作業時の注意
- **文書の置き場**（2026-12-07 に分割）：`README.md` / `README.en.md` は初学者向けの入口だけ（概要・注意・クイックスタート・資料への案内）。詳細は `docs/`（日本語）と `docs/en/`（英語）に、同じファイル名で置く：`install` / `usage` / `models` / `configuration` / `evaluation` / `integration`（API・終了コード・互換性の約束）/ `serve` / `mcp`。機能を足したら該当の docs を日英両方直し、README には詳細を足さない。
- 雑多に置かれたファイルには個人情報・認証情報が含まれる。中身を外部に送る処理を、上の安全策なしに追加しない（既定のOllamaは localhost のみ）。
- 実ファイルの移動・削除を伴う変更は、必ず dry-run の結果をユーザーに見せて合意を取ってから。実フォルダで `--execute` する前に `apply`（dry-run）の一覧を確認する。
- プロンプトや few-shot を変えたら `compare --gold-only` で採点し、前の数値と比べる（キャッシュはプロンプト版ごとに自動で分かれる）。
- ファイルを動かす処理を変えたら `tests/test_apply.py` を必ず通す（パス脱出・上書き・undo のテストがある）。
