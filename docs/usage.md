# 使い方（plan / apply / undo / run）

[README に戻る](../README.md)

`pip install .`（または `pip install -e .`）のあとは、`python organize.py ...` を **`seiton ...`** と書けます。以下の例は `python organize.py` で書いていますが、すべて `seiton` に読み替えられます。

## 計画を作る（plan）
```powershell
# 1モデルだけで全件レポート
python organize.py plan --model qwen3.5:9b

# 意味のない名前の画像・スキャンPDFも、画像としてモデルに見せる（遅い）
python organize.py plan --model qwen3.5:9b --images

# デスクトップを対象にする（複数指定もできる。対象ごとに計画を作る）
python organize.py plan --model qwen3.5:9b --target "%USERPROFILE%\Desktop"
python organize.py plan --model qwen3.5:9b --target "%USERPROFILE%\Downloads" "%USERPROFILE%\Desktop"

# Ollamaなしで動作確認（キーワード判定のみ）
python organize.py plan --model mock

# くわしく表示する（-v / --verbose）：判定中のファイルと、全ファイルの判定・移動先・理由
python organize.py plan --model mock --verbose
python organize.py apply plan.json --verbose        # 移動・見送りの一覧を省略せず全件（通常は50件／30件で省略）

# キーワード辞書の点検（当たり・使われていない語・候補の語。何も動かさない。設定 を参照）
python organize.py rules-check
```
結果は `out\` に出ます（場所は [インストール](install.md#置き場所) を参照）。
- `plan_<対象フォルダ名>_<モデル>.html / .csv` … 全件の提案（判定・テーマ・年・提案フォルダ・提案名・理由）
- `cache_<モデル>_<版>.jsonl` … LLMの回答キャッシュ。同じファイル・同じプロンプトなら2回目から問い合わせない
- `compare.html` … モデル比較（[評価](evaluation.md)）

## 整理を実行する（apply / undo）
```powershell
python organize.py plan --json out\plan.json      # 1) 計画JSONを作る（何も動かさない）
python organize.py apply out\plan.json            # 2) 何をどこへ動かすか一覧だけ表示（dry-run）
python organize.py apply out\plan.json --execute  # 3) 実際に移動
python organize.py undo out\apply_log_<日時>.csv  # 取り消し
```
- 通常のファイル → `<対象フォルダ>\_整理済み\年\テーマ\`（提案名があれば改名）。中の分け方は `apply.dest_template` で変えられます（[他のソフトから使う](integration.md#互換性の約束他のソフトが依存してよい範囲)）
- 削除候補 → `<対象フォルダ>\_to_delete\`（元の相対パスのまま隔離。**完全削除はしません**）
- **動かさないもの**（理由つきで「見送り」と表示）：更新から7日未満、機密の可能性があるもの、要確認、計画の作成後に変更されたもの
- 同名があれば上書きせず連番を付けます。移動の前後でサイズとSHA-256を確認し、`out\apply_log_*.csv` に記録します
- `_整理済み`・`_to_delete` は次回以降の走査から除外されます
- フォルダ名と日数は `dlorg/data/config.json` の `apply` で変えられます
- 「見送り」は失敗ではなく、終了コードは 0 です

**初めて `--execute` するときは、先に `apply`（dry-run）の一覧を必ず確認してください。**

## 対象フォルダとプロファイル
- `--target` には複数のフォルダを指定できます（`plan` / `run`。`compare` は正解データのある1フォルダだけ）。省略すると `config.json` の `targets`（既定: ダウンロード）です。`%USERPROFILE%` や `~` は展開します。
- 対象ごとの扱いは `profiles` で決まります。フォルダ名が **Desktop** のものは自動で `desktop` プロファイルになり、**ショートカット（`.lnk` `.url`）を動かさず、直下のフォルダには触りません**（デスクトップに置いた作業フォルダや空フォルダを動かさないため）。デスクトップ直下のファイルだけが整理の対象です。それ以外のフォルダは `default`（従来どおり）です。
- 個人用の `config.local.json` で、対象とプロファイルを変えられます。
  ```json
  {"targets": ["%USERPROFILE%\\Downloads", {"path": "%USERPROFILE%\\Desktop"}, {"path": "D:\\Inbox", "profile": "desktop"}],
   "profiles": {"desktop": {"keep_ext": [".lnk", ".url", ".psd"], "keep_folders": true}}}
  ```
- 複数の対象では、`plan --json -` は対象の順の**配列**を出します（1つのときは従来どおりオブジェクト）。`--json 出力先` は `plan.Desktop.json` のように対象名を挟みます。出力のファイル名にはフォルダ名を使い、同名なら `_2` を付けます。
- 計画JSONには使ったプロファイルが `profile` として入ります。

## 定期実行（seiton run）
**位置づけ**：いつ・何をきっかけに呼ぶか（定期実行・フォルダ監視・起動時）は、組み込み先のアプリの役目で、コアの機能ではありません。スケジュールの登録はコアに含めていません。`seiton run` は、CLI を単体で使う人が OS のスケジューラーから呼ぶための入口です（コアの API・`serve`・MCP はスケジュールを持ちません）。

```powershell
seiton run                       # plan → dry-run → HTMLレポート。ファイルは動かさない
seiton run --target D:\Inbox --model qwen3.5:4b
seiton run --target "%USERPROFILE%\Downloads" "%USERPROFILE%\Desktop"   # 複数の対象を1つのレポートにまとめる
```
OS のスケジューラーに登録する例（毎日 09:00）：
```powershell
# Windows（タスクスケジューラー）。ログオン中のユーザーとして動く
schtasks /Create /TN Seiton-core /SC DAILY /ST 09:00 /TR "seiton run"
schtasks /Delete /TN Seiton-core /F                # 解除
```
```bash
# macOS / Linux（crontab -e に1行）
0 9 * * * /path/to/.venv/bin/seiton run
```
- **自動では動かしません。** `run` は計画を作って、「動かす予定」の一覧（dry-run）をレポートに残すだけです。確認したら、レポートに書かれた `seiton apply "<計画JSON>"`（まず一覧）→ `--execute` で動かします。
- **LLM が止まっているときは、ルールだけで判定します。** Ollama に接続できない、モデルが無い、のときは問い合わせずにキーワードのルールだけで計画とレポートを作り（終了コード 0）、理由を対象ごとに `out\latest.html` と `out\last_run.json` に残します（[LLM を使えないとき](integration.md#llm-を使えないときルールだけで判定)）。従来どおり何もせずに終えるなら `--require-llm`（設定 `"llm": {"require": true}`）。
- **前の実行がまだ続いているときは何もしません**（`out\run.lock`。6時間たった古いロックは無視します）。理由は `out\run_history.jsonl` に残します（終了コード 0）。
- **結果は `out\` に残ります。** `latest.html`（直近の結果。実行しなかった・エラーのときも理由が出る）、`last_run.json`（`schema/run.schema.json`。対象ごとの結果は `targets`）、`run_history.jsonl`（1回1行の履歴）、`runs\<時刻>\`（その回の `report.html`（全対象）と、対象ごとのフォルダ `<対象名>\`（`plan.json`・全件レポート）。新しい30件だけ残す。`config.json` の `schedule.keep_runs`）。
- 終了コード：0 完了／実行しなかった、1 想定外のエラー（`runs\<時刻>\<対象名>\error.txt`）、3 入力・設定（対象フォルダ、プロバイダ）、4 LLM への問い合わせが全て失敗（レポートは残る）、5 クラウド送信が未確認（無人実行では `--allow-cloud` が要る）。`--json` で `last_run.json` と同じ内容を標準出力に出せます。
- 対象が複数のとき、1つが失敗（フォルダが無いなど）しても残りは続けます。終了コードは、失敗した対象のうち最も大きいものです。
- `seiton` コマンドが PATH に無い場所から呼ばれるときは、`seiton.exe` や仮想環境の `seiton` を絶対パスで書いてください。
- 定期実行での自動移動（確認なしの `--execute`）は入れていません。
