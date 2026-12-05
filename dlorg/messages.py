"""CLI・API が人に見せるメッセージの日本語／英語。`tr("キー", 値=...)` で引く。

言語は設定の `language`（環境変数 SEITON_LANGUAGE。api.load_config が `set_language` で反映）。
カタログに無い言語は英語、その言語に無いキーは英語（無ければ日本語）で出す。言語を足すときは、下に辞書を足して CATALOGS に登録する
（キーと {置換名} が日本語と一致していることは tests/test_messages.py が確かめる）。

対象：CLI の表示・エラー・--help、plan / apply / undo の進捗と見送り理由、クラウド送信の確認、プロバイダの設定エラー。
対象外（日本語のまま）：HTMLレポート、`serve` の API エラー、ルールが書く計画の `reasons`、LLM に渡すプロンプトの枠。
"""
from __future__ import annotations

JA = {
    # ---- organize.py: 表示 ----
    "cli.allow_cloud_note": "  --allow-cloud が指定されたため、確認なしで送信を許可します",
    "cli.confirm_send": "  送信してよいですか？ [y/N] ",
    "cli.plan_out": "[4/4] 出力: {path}",
    "cli.gold_file": "正解データ: {path}",
    "cli.gold_count": "正解データ {n} 件（このフォルダに実在するもの）",
    "cli.not_sent": "  {k:3}/{n} 送らず {path}：{why}",
    "cli.error_item": "  {k:3}/{n} エラー {err}",
    "cli.skip_model": "  → 最初の3件が続けて失敗したので、このモデルは飛ばします（ollama list でモデル名を確認）",
    "cli.compare_report": "\n比較レポート: {path}",
    "cli.compare_row": "  {m:20} テーマ {theme:5.1f}%  日付 {date:5.1f}%  名前 {title:.2f}  {sec:.1f}秒/件  エラー {errors}件",
    "cli.plan_unreadable": "計画JSONを読めません: {path}（{ex}）",
    "cli.error_prefix": "エラー: {message}",
    "cli.plan_malformed": "計画JSONの形が不正です: {path}（{err}）",
    "cli.kind_quarantine": "隔離",
    "cli.kind_move": "移動",
    "cli.more": "  … 他 {n} 件",
    "cli.apply_summary": "\n対象 {moves} 件 ／ 見送り {skipped} 件",
    "cli.skipped_line": "  見送り {path}：{reason}",
    "cli.moved_summary": "移動 {moved} 件 ／ 失敗 {failed} 件 ／ ログ: {log}",
    "cli.dry_run": "（dry-run：何も動かしていません。実行するには --execute）",
    "cli.log_unreadable": "ログを読めません: {path}（{ex}）",
    "cli.undo_skipped": "  戻せず {path}：{reason}",
    "cli.restored": "戻した {n} 件",
    "cli.listening": "待ち受け中: {url}（Ctrl+C か POST /shutdown で終了）。全リクエストに Authorization: Bearer <token> が要ります",
    "cli.stopped": "終了しました",
    "cli.review_page": "確認用ページ（{n}件）: {path}",
    "cli.file_not_found": "ファイルが見つかりません: {path}",
    "cli.cands_unreadable": "候補を読めません: {ex}",
    "cli.not_adopted": "  取り込まず {path}：{reason}",
    "cli.adopted": "正解データに追記 {adopted} 件 ／ 候補に残り {remaining} 件 ／ {gold}",
    "cli.folder_missing": "対象フォルダが見つかりません: {path}",
    "cli.candidates": "候補 {written} 件（{by_kind}）／ 除外 {skipped} 件 ／ 対象になりうるファイル {available}",
    "cli.candidates_hint": "確認用: {path}\n  内容を直し、正しいものを \"confirmed\": true にしてから `gold-suggest --adopt`",
    "cli.run_result": "結果: {status}",
    "cli.run_result_reason": "（{reason}）",
    "cli.report": "レポート: {path}",
    "cli.list_sep": "、",
    "cli.target_header": "=== {label}（{path}／{profile}）===",
    "cli.plan_json": "      計画JSON: {path}",
    "cli.llm_unreachable": "エラー: LLM({model}) に接続できません（問い合わせ {n} 件が全て失敗。Ollama の起動とモデル名を確認）",
    # ---- organize.py: --help ----
    "help.run": "定期実行用: plan → dry-run → HTMLレポート。ファイルは動かさない",
    "help.compare_target": "正解データがあるフォルダ（1つ。既定: ダウンロード）",
    "help.target": "整理対象フォルダ（複数可）。省略すると config.json の targets（既定: ダウンロード）。"
                   "名前が Desktop のフォルダは、ショートカットと直下のフォルダを動かさない設定（profiles.desktop）になる",
    "help.out": "出力先（既定: 環境変数 SEITON_HOME\\out、clone 時は直下の out、インストール時は %%LOCALAPPDATA%%\\Seiton-core\\out）",
    "help.images": "意味のない名前の画像・スキャンPDFも画像としてLLMに見せる（遅い）",
    "help.limit": "LLMに送る件数の上限（お試し用）",
    "help.allow_cloud": "クラウドLLMへ送る内容を表示したうえで、対話の確認を省く（自動実行用。機密は送られない）",
    "help.run_model": "plan と同じ（Ollama のモデル名／プロバイダ名/モデル名／mock）",
    "help.json_stdout": "結果を標準出力にJSONだけで出す（表示は標準エラー）",
    "help.plan_model": "Ollama のモデル名、プロバイダ名/モデル名（lmstudio/xxx）、プロバイダ名（claude）、mock",
    "help.plan_json": "計画JSONの書き出し先（schema/plan.schema.json）。- なら標準出力にJSONだけを出す（進捗は標準エラー）",
    "help.models": "比較するモデル（mock = LLMなしのキーワード判定。基準線として毎回入れる）",
    "help.gold_only": "採点だけして全件レポートは作らない",
    "help.gs": "評価セットに足す正解の候補（画像・スキャンPDF・zip）をモデルの提案つきで作る／確認済みを取り込む",
    "help.gs_target": "候補を探すフォルダ（1つ。既定: ダウンロード）",
    "help.gs_model": "提案に使うローカルのモデル（クラウドは不可）",
    "help.gs_kinds": "候補にする種類",
    "help.gs_per_kind": "種類ごとの件数（既定 10）",
    "help.gs_adopt": "候補のうち confirmed: true のものを正解データ（gold.local.jsonl）に追記する",
    "help.gs_from": "--adopt と使う。確認用ページからダウンロードした JSONL を候補として取り込む",
    "help.gs_review": "候補を確認するためのHTMLページを作って開く（ブラウザの中だけで動く）",
    "help.serve": "他のソフトから使うローカルHTTP API（127.0.0.1 だけで待ち受ける。トークン認証）",
    "help.host": "待ち受けるアドレス（ループバックのみ。既定 127.0.0.1）",
    "help.port": "ポート（既定 8765。0 なら空いているポートを選ぶ）",
    "help.verbose": "リクエストを標準エラーに出す",
    "help.print_openapi": "OpenAPI の定義を標準出力に出して終わる",
    "help.apply": "計画JSONを実行する（既定は一覧表示だけ。--execute で実際に移動）",
    "help.apply_plan": "plan --json で作った計画JSON",
    "help.execute": "実際にファイルを移動する",
    "help.undo": "apply のログCSVを元に戻す",
    # ---- api.py ----
    "api.lang_missing": "language \"{lang}\" の同梱データがありません（dlorg/data/locales/{lang}/）。使えるのは ja と {others}",
    "api.profile_undefined": "profiles.{name} が定義されていません（対象 {root}）",
    "api.cloud_sensitive": "機密の可能性があるためクラウドLLMには送らない",
    "api.disc_title": "クラウドLLMへの送信確認",
    "api.disc_dest": "  送信先    : {provider}（{type}） {host}　モデル: {model}",
    "api.disc_sends": "  送るもの  : ファイル名・更新日・種類、本文の冒頭 {text_chars} 文字（取り出せたものだけ）",
    "api.disc_prompt": "  プロンプト: {prompts}（個人用の few-shot は送らない）",
    "api.disc_images_yes": "  画像      : 送る（allow_images）。画像は本文より漏れ方が大きい",
    "api.disc_images_no": "  画像      : 送らない",
    "api.disc_count": "  件数      : {files} 件を送る（うち画像 {images} 件）／ 機密の可能性があり送らない {blocked} 件",
    "api.disc_key": "  APIキー   : 環境変数 {env}（設定ファイルには書かない）",
    "api.disc_none": "（なし）",
    "api.disc_note": "  ※ 削除の判断にLLMは使いません。送った内容は先方に保存される場合があります。",
    "api.consented": "      クラウドLLM: {provider} → {host}（確認済み。{files} 件を送る／機密 {blocked} 件は送らない）",
    "api.consent_required": "クラウドLLM（{provider} → {host}）への送信が確認されていません。"
                            "対話端末で実行して確認するか、内容を確かめたうえで --allow-cloud を付けてください",
    "api.scanning": "[1/4] 走査中: {root}",
    "api.nfiles": "      {n} ファイル",
    "api.extracting": "[2/4] 本文の取り出し",
    "api.querying": "[3/4] LLM({model}) に問い合わせ: {n} 件",
    "api.no_images": "      画像は送りません（providers の allow_images が false）",
    "api.llm_error_reason": "LLMエラー: {err}",
    "api.skip_review": "要確認のため動かさない",
    "api.skip_sensitive": "機密の可能性：自動では動かさない（安全な場所へ手で移す）",
    "api.skip_outside": "対象フォルダの外を指しているため無視",
    "api.skip_missing": "ファイルが見つからない",
    "api.skip_changed": "計画の作成後に変更されている（計画を作り直す）",
    "api.skip_recent": "更新から{days}日未満（作業中の可能性）",
    "api.skip_badname": "提案ファイル名に使えない文字（パス区切りなど）が含まれている",
    "api.skip_outbox": "移動先が整理済み／隔離フォルダの外になるため無視",
    "api.undo_gone": "移動先に見つからない",
    "api.undo_occupied": "元の場所に別のファイルがある",
    "api.undo_changed": "移動後に内容が変わっている",
    "api.undone": "      {done}/{total} 件を元に戻した",
    "api.plan_not_object": "計画は JSON のオブジェクトである必要があります",
    "api.plan_version": "未対応の計画バージョン: {version}",
    "api.plan_fields": "root（文字列）と entries（配列）が必要",
    # ---- runner.py ----
    "runner.busy": "前回の実行がまだ続いている（out/run.lock）",
    "runner.sep": " ／ ",
    "runner.llm_down": "LLM が使えないため、何もせず終了します: {why}",
    "runner.no_folder": "対象フォルダが見つからない: {root}",
    "runner.llm_failed": "LLM への問い合わせが全て失敗した（{n} 件）。名前・テーマの提案が不完全",
    # ---- llm.py ----
    "llm.not_confirmed": "{name} への送信が確認されていません（api.authorize を通すこと）",
    "llm.ollama_down": "Ollama に接続できない（{url}）: {err}",
    "llm.model_missing": "モデル {model} が Ollama に無い（ollama pull {model}）",
    "llm.server_down": "{name} に接続できない（{url}）: {err}",
    "llm.no_default_model": "プロバイダ {name} の既定モデルがありません。--model {name}/<モデル名> と指定してください",
    "llm.api_key_in_config": "providers.{name} に api_key が書かれています。設定ファイルにキーを書かず、"
                             "api_key_env に環境変数名を指定してください",
    "llm.bad_type": "providers.{name}.type が不正です（{typ}。ollama / openai / anthropic のどれか）",
    "llm.need_base_url": "providers.{name}.base_url が必要です",
    "llm.cloud_disabled": "プロバイダ {name} は外部（{host}）へファイルの情報を送ります。"
                          "使うには config.local.json の providers.{name}.enabled を true にしてください",
    "llm.key_env_unset": "環境変数 {env} にAPIキーが設定されていません（providers.{name}.api_key_env）",
    "llm.key_env_required": "providers.{name}.api_key_env（APIキーを入れた環境変数名）が必要です",
    "llm.prompts_public": "公開用のみ",
    "llm.prompts_personal": "個人用を含む（ローカルのみ）",
    # ---- goldsuggest.py ----
    "gs.cloud_refused": "gold-suggest はローカルのモデルだけで使えます（個人のファイルをクラウドへ送らないため）",
    "gs.cannot_suggest": "      提案できず: {why}",
    "gs.no_images": "画像を見ない設定",
    "gs.sensitive_excluded": "      機密の疑いがあるため候補から外した",
    "gs.bad_candidate": "候補の形が不正です（各行に path が必要）",
    "gs.theme_unknown": "テーマ「{theme}」は config の themes にありません",
}

EN = {
    "cli.allow_cloud_note": "  --allow-cloud was given, so sending is allowed without asking",
    "cli.confirm_send": "  Send these? [y/N] ",
    "cli.plan_out": "[4/4] Output: {path}",
    "cli.gold_file": "Ground truth: {path}",
    "cli.gold_count": "Ground truth: {n} items (those that exist in this folder)",
    "cli.not_sent": "  {k:3}/{n} not sent {path}: {why}",
    "cli.error_item": "  {k:3}/{n} error {err}",
    "cli.skip_model": "  -> The first 3 queries failed in a row, so this model is skipped (check the name with `ollama list`)",
    "cli.compare_report": "\nComparison report: {path}",
    "cli.compare_row": "  {m:20} theme {theme:5.1f}%  date {date:5.1f}%  title {title:.2f}  {sec:.1f}s/item  errors {errors}",
    "cli.plan_unreadable": "Cannot read the plan JSON: {path} ({ex})",
    "cli.error_prefix": "Error: {message}",
    "cli.plan_malformed": "The plan JSON is malformed: {path} ({err})",
    "cli.kind_quarantine": "quarantine",
    "cli.kind_move": "move",
    "cli.more": "  ... and {n} more",
    "cli.apply_summary": "\n{moves} to move / {skipped} skipped",
    "cli.skipped_line": "  skipped {path}: {reason}",
    "cli.moved_summary": "moved {moved} / failed {failed} / log: {log}",
    "cli.dry_run": "(dry run: nothing was moved. Add --execute to actually move files)",
    "cli.log_unreadable": "Cannot read the log: {path} ({ex})",
    "cli.undo_skipped": "  not restored {path}: {reason}",
    "cli.restored": "restored {n}",
    "cli.listening": "Listening on {url} (stop with Ctrl+C or POST /shutdown). Every request needs Authorization: Bearer <token>",
    "cli.stopped": "Stopped",
    "cli.review_page": "Review page ({n} items): {path}",
    "cli.file_not_found": "File not found: {path}",
    "cli.cands_unreadable": "Cannot read the candidates: {ex}",
    "cli.not_adopted": "  not adopted {path}: {reason}",
    "cli.adopted": "added to ground truth: {adopted} / candidates remaining: {remaining} / {gold}",
    "cli.folder_missing": "Target folder not found: {path}",
    "cli.candidates": "{written} candidates ({by_kind}) / {skipped} excluded / {available} eligible file(s)",
    "cli.candidates_hint": "To review: {path}\n  Fix the content, set \"confirmed\": true on the correct ones, then run `gold-suggest --adopt`",
    "cli.run_result": "Result: {status}",
    "cli.run_result_reason": " ({reason})",
    "cli.report": "Report: {path}",
    "cli.list_sep": ", ",
    "cli.target_header": "=== {label} ({path} / {profile}) ===",
    "cli.plan_json": "      Plan JSON: {path}",
    "cli.llm_unreachable": "Error: cannot reach the LLM ({model}) (all {n} queries failed; check that Ollama is running and the model name)",
    "help.run": "For scheduled runs: plan -> dry run -> HTML report. Never moves files",
    "help.compare_target": "Folder that has the ground-truth files (one; default: Downloads)",
    "help.target": "Folders to organize (several allowed). Defaults to targets in config.json (default: Downloads). "
                   "A folder named Desktop gets the profile that leaves shortcuts and top-level folders alone (profiles.desktop)",
    "help.out": "Output folder (default: SEITON_HOME\\out; out\\ in the repository for a clone; %%LOCALAPPDATA%%\\Seiton-core\\out when installed)",
    "help.images": "Also show images and scanned PDFs with meaningless names to the LLM as images (slow)",
    "help.limit": "Maximum number of files sent to the LLM (for trial runs)",
    "help.allow_cloud": "Show what will be sent to a cloud LLM, then skip the interactive confirmation (for unattended runs; sensitive files are never sent)",
    "help.run_model": "Same as for plan (Ollama model name / provider/model / mock)",
    "help.json_stdout": "Print only the result JSON to stdout (messages go to stderr)",
    "help.plan_model": "Ollama model name, provider/model (lmstudio/xxx), provider name (claude), or mock",
    "help.plan_json": "Where to write the plan JSON (schema/plan.schema.json). With -, print only the JSON to stdout (progress goes to stderr)",
    "help.models": "Models to compare (mock = keyword rules without an LLM; always included as a baseline)",
    "help.gold_only": "Only score; do not build the full report",
    "help.gs": "Build ground-truth candidates (images, scanned PDFs, zips) with model suggestions / adopt the confirmed ones",
    "help.gs_target": "Folder to look for candidates in (one; default: Downloads)",
    "help.gs_model": "Local model used for suggestions (cloud models are refused)",
    "help.gs_kinds": "Kinds to propose",
    "help.gs_per_kind": "Number per kind (default 10)",
    "help.gs_adopt": "Append the candidates marked confirmed: true to the ground truth (gold.local.jsonl)",
    "help.gs_from": "Use with --adopt. Read the JSONL downloaded from the review page as the candidates",
    "help.gs_review": "Build and open an HTML page for reviewing the candidates (runs only inside the browser)",
    "help.serve": "Local HTTP API for other software (listens on 127.0.0.1 only; token auth)",
    "help.host": "Address to listen on (loopback only; default 127.0.0.1)",
    "help.port": "Port (default 8765; 0 picks a free port)",
    "help.verbose": "Log requests to stderr",
    "help.print_openapi": "Print the OpenAPI definition to stdout and exit",
    "help.apply": "Apply a plan JSON (by default only lists what would happen; --execute actually moves files)",
    "help.apply_plan": "Plan JSON made with plan --json",
    "help.execute": "Actually move the files",
    "help.undo": "Undo an apply, using its log CSV",
    "api.lang_missing": "No bundled data for language \"{lang}\" (dlorg/data/locales/{lang}/). Available: ja, {others}",
    "api.profile_undefined": "profiles.{name} is not defined (target {root})",
    "api.cloud_sensitive": "Not sent to a cloud LLM because it may be sensitive",
    "api.disc_title": "Confirm sending to a cloud LLM",
    "api.disc_dest": "  Destination : {provider} ({type}) {host}  model: {model}",
    "api.disc_sends": "  Sends       : file name, modified date, kind, and the first {text_chars} characters of the text (only when extractable)",
    "api.disc_prompt": "  Prompt      : {prompts} (personal few-shot examples are not sent)",
    "api.disc_images_yes": "  Images      : sent (allow_images). Images leak more than text",
    "api.disc_images_no": "  Images      : not sent",
    "api.disc_count": "  Count       : {files} file(s) will be sent ({images} of them images) / {blocked} not sent because they may be sensitive",
    "api.disc_key": "  API key     : environment variable {env} (never written in config files)",
    "api.disc_none": "(none)",
    "api.disc_note": "  Note: the LLM never decides deletions. Data you send may be stored by the provider.",
    "api.consented": "      Cloud LLM: {provider} -> {host} (already confirmed; sending {files}, withholding {blocked} sensitive)",
    "api.consent_required": "Sending to the cloud LLM ({provider} -> {host}) has not been confirmed. "
                            "Run in an interactive terminal to confirm, or review the contents and add --allow-cloud",
    "api.scanning": "[1/4] Scanning: {root}",
    "api.nfiles": "      {n} file(s)",
    "api.extracting": "[2/4] Extracting text",
    "api.querying": "[3/4] Querying the LLM ({model}): {n} file(s)",
    "api.no_images": "      Images are not sent (allow_images is false for this provider)",
    "api.llm_error_reason": "LLM error: {err}",
    "api.skip_review": "Needs review, so it is left alone",
    "api.skip_sensitive": "Possibly sensitive: never moved automatically (move it by hand to a safe place)",
    "api.skip_outside": "Ignored: it points outside the target folder",
    "api.skip_missing": "File not found",
    "api.skip_changed": "Changed after the plan was made (make the plan again)",
    "api.skip_recent": "Modified less than {days} days ago (may be in use)",
    "api.skip_badname": "The proposed file name contains characters that cannot be used (such as path separators)",
    "api.skip_outbox": "Ignored: the destination would be outside the organized / quarantine folder",
    "api.undo_gone": "Not found at the destination",
    "api.undo_occupied": "Another file is at the original location",
    "api.undo_changed": "The content changed after the move",
    "api.undone": "      {done}/{total} restored",
    "api.plan_not_object": "The plan must be a JSON object",
    "api.plan_version": "Unsupported plan version: {version}",
    "api.plan_fields": "root (string) and entries (array) are required",
    "runner.busy": "The previous run is still in progress (out/run.lock)",
    "runner.sep": " / ",
    "runner.llm_down": "The LLM is not available, so nothing was done: {why}",
    "runner.no_folder": "Target folder not found: {root}",
    "runner.llm_failed": "Every LLM query failed ({n} file(s)). Name and theme suggestions are incomplete",
    "llm.not_confirmed": "Sending to {name} has not been confirmed (go through api.authorize)",
    "llm.ollama_down": "Cannot connect to Ollama ({url}): {err}",
    "llm.model_missing": "Model {model} is not in Ollama (ollama pull {model})",
    "llm.server_down": "Cannot connect to {name} ({url}): {err}",
    "llm.no_default_model": "Provider {name} has no default model. Specify --model {name}/<model>",
    "llm.api_key_in_config": "providers.{name} has an api_key. Do not write keys in config files; "
                             "name an environment variable in api_key_env instead",
    "llm.bad_type": "providers.{name}.type is invalid ({typ}; must be ollama, openai or anthropic)",
    "llm.need_base_url": "providers.{name}.base_url is required",
    "llm.cloud_disabled": "Provider {name} sends file information outside this machine ({host}). "
                          "To use it, set providers.{name}.enabled to true in config.local.json",
    "llm.key_env_unset": "The environment variable {env} holds no API key (providers.{name}.api_key_env)",
    "llm.key_env_required": "providers.{name}.api_key_env (the name of the environment variable holding the API key) is required",
    "llm.prompts_public": "public only",
    "llm.prompts_personal": "includes personal prompts (local only)",
    "gs.cloud_refused": "gold-suggest works only with local models (so personal files are never sent to the cloud)",
    "gs.cannot_suggest": "      could not suggest: {why}",
    "gs.no_images": "images are not being viewed (setting)",
    "gs.sensitive_excluded": "      dropped from the candidates because it may be sensitive",
    "gs.bad_candidate": "Malformed candidate (every row needs a path)",
    "gs.theme_unknown": "Theme \"{theme}\" is not in themes of the config",
    # --help の説明。波かっこを含むので format しない。日本語は organize.py の docstring が正本（ここには置かない）
    "cli.description": """Tidy a messy pile of files (Downloads by default, but any folder works). plan / compare change nothing; apply moves files only with --execute.
The engine is dlorg/api.py; this is the small bundled CLI.

  python organize.py plan --model qwen3.5:9b          ... organizing report for every file, with one model
  python organize.py plan --json plan.json            ... also write the plan JSON (for other software)
  python organize.py compare                          ... score every model in config.json + full reports
  python organize.py compare --gold-only              ... scoring only (fast)
  python organize.py apply plan.json [--execute]      ... apply a plan (by default only lists what would happen)
  python organize.py undo out\\apply_log_*.csv         ... undo
  python organize.py plan --model mock                ... smoke test without Ollama
  python organize.py run                              ... for scheduled runs: plan -> dry run -> HTML report (moves nothing)
  python organize.py plan --target D:/Inbox C:/Users/me/Desktop   ... several targets (one plan each)

Calling from other software (machine-readable):
  plan --json -        ... print only the plan JSON to stdout (progress goes to stderr); an array in target order for several targets
  apply PLAN --json    ... print only the result JSON to stdout (schema/result.schema.json)
  run --json           ... print only the run result JSON to stdout (schema/run.schema.json; same as out/last_run.json)
  undo LOG --json      ... same

Exit codes:
  0 success   1 partial failure (some moves failed in apply / some files could not be restored in undo)
  2 usage error   3 input error (plan, log or target folder unreadable / invalid)
  4 cannot reach the LLM (plan; every query failed; the plan JSON is still written)
  5 sending to a cloud LLM was not confirmed (confirm in a terminal or pass --allow-cloud; nothing was sent)
With --json, an input error prints {"error": {"code": 3, "message": "..."}} to stdout.

Choosing a model (--model): qwen3.5:4b (Ollama) / lmstudio/<model> (providers in config.json) / claude (default model)
  Providers that send data outside this machine, such as Claude, need providers.<name>.enabled=true. Files judged
  sensitive are never sent; images are sent only with allow_images=true; the first use asks you to confirm
  what will be sent. API keys come from environment variables (api_key_env).
""",
}

CATALOGS = {"ja": JA, "en": EN}
_lang = "ja"


def set_language(lang: str | None) -> None:
    global _lang
    _lang = lang or "ja"


def language() -> str:
    return _lang


def tr(key: str, **kw) -> str:
    """メッセージを引く。値を渡したときだけ format する（波かっこを含む説明文のため）。"""
    s = (CATALOGS.get(_lang) or EN).get(key)
    if s is None:
        s = EN.get(key)
    if s is None:
        s = JA[key]
    return s.format(**kw) if kw else s
