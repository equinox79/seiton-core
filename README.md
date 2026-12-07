# Seiton-core — 雑多に置かれたファイルを整理整頓する（軽量LLM版）

<p align="center"><img src="docs/images/eyecatch.webp" alt="Seiton-core：ダウンロードフォルダに散らかったファイル（IMG_0234.jpg、ダウンロード (1).pdf など）を、日付と内容に沿った名前とフォルダ（Documents / Photos / Invoices）に整理する" width="100%"></p>

日本語 | [English](README.en.md)

ダウンロード、デスクトップ、書類の置き場など、**雑多にファイルが置かれたフォルダ**を、ローカルのLLM（Ollama）で整理整頓します。フォルダごとの整理計画を作り、確認してから実行します（既定の対象はダウンロードで、`--target` や設定で好きなフォルダを指定できます）。

- `plan` は**ファイルを一切変更しません**。提案をレポートと計画JSONにするだけです。
- `apply` も既定は一覧表示だけです。`--execute` を付けたときだけ移動します（`undo` で戻せます）。
- エンジンは `dlorg/api.py`。他のソフトからはここだけを使います。`organize.py` は付属の簡易CLIです。

## 仕組み
| 担当 | やること |
|---|---|
| ルール（`dlorg/rules.py`） | 完全重複（SHA-256）、空フォルダ、ドライバ展開フォルダ、古いインストーラ、ダウンロード途中のファイル、ブラウザの「(1)」、先頭日付の統一、Notion書き出しのUUID除去、重要書類の保護 |
| LLM（`dlorg/llm.py`） | ルールでは決められないファイル（意味のない名前・テーマ不明）だけを1件ずつ判定し、`テーマ / 文書の日付 / 名前 / 機密か` をJSONで返す |
| 知識（`dlorg/data/config.json`、`dlorg/data/prompts/`） | テーマ一覧とキーワード辞書、命名規則、few-shot例 |
| 評価（`dlorg/data/eval/gold.jsonl`） | 正解データ。モデルの採点に使う。同梱はダミーなので、自分のファイルで作る（下の「自分用の設定」） |

**削除の判断にはLLMを関わらせていません。** 削除候補はルールだけで決めます。

## 動作環境
- **Windows**：本命。実機で使っていて、CI（テスト・配布物・exe）もここで通しています。
- **Ubuntu / macOS**：CI でテストが通っています（Python 3.10・3.12）。実機での使い込みはまだです。個人用ファイルと出力は `~/.local/share/seiton-core` に置かれ、既定の対象は `~/Downloads` です。
- Windows 専用のもの：`register_task.ps1`（タスクスケジューラー。他の OS では cron や launchd から `seiton run` を呼びます）、`build_exe.ps1` と `dist\seiton.exe`、確認ページを自動で開く動作、`desktop` プロファイルが守る `.lnk`。
- 本体は Python（3.10 以上）です。以下の例は PowerShell 風ですが、`pip` と `seiton` のコマンドはどの OS でも同じです。**macOS / Linux の最短手順：**
```bash
git clone https://github.com/equinox79/seiton-core && cd seiton-core
python3 -m venv .venv && source .venv/bin/activate # 仮想環境（下の注を参照）
pip install .                                      # `seiton` コマンドが入る
ollama pull qwen3.5:4b
seiton plan --model qwen3.5:4b --json plan.json    # ~/Downloads の計画。何も動かさない
seiton apply plan.json                             # dry-run（一覧だけ）。--execute を付けるまで動かさない
SEITON_LANGUAGE=en seiton plan --model mock        # 環境変数の指定は bash ではこの形
```
> **`error: externally-managed-environment` と出たら：** Debian / Ubuntu などは、システムの Python への直接の `pip install` を止めています（PEP 668）。`--break-system-packages` は使わず、上のように仮想環境（`python3 -m venv .venv` と `source .venv/bin/activate`）の中で `pip install .` してください。`ensurepip is not available` と出たら `sudo apt install python3-full python3-venv` が要ります。次回からは、先に `source .venv/bin/activate` を実行します。
> コマンドとして使うだけなら [pipx](https://pipx.pypa.io/) が手軽です: `sudo apt install pipx && pipx ensurepath`、そのあと `pipx install .`（MCP も使うなら `pipx install ".[mcp]"`）。仮想環境は自動で作られます。

## 使う前に（必ず読んでください）
- **ファイルを動かすツールです。自己責任で使ってください。** 初めて `--execute` する前に、大事なフォルダはバックアップを取り、`apply` の dry-run の一覧を必ず確認してください。`undo` で戻せますが、元の場所に別のファイルが置かれた場合などは戻せません。
- `plan` と dry-run のあいだは何も動かしません。削除の判断に LLM は使わず、削除候補も完全削除ではなく `_to_delete` への移動です。
- **未検証のもの：** LM Studio / llama.cpp などの OpenAI互換サーバーと Claude（クラウド）は、実サービスでの動作確認をしていません（テストは通信を差し替えたものです）。使う場合は、まず `plan` の結果を確認してください。
- **ライセンスの注意：** 本ツールのコードは MIT です。依存は、PDF の本文に pypdf（BSD）、画像の縮小・スキャン PDF の画像化に pypdfium2（Apache-2.0 / BSD）と Pillow（HPND）で、いずれも許容的ライセンスです。[PyMuPDF](https://pymupdf.readthedocs.io/)（AGPL-3.0 または商用）は **任意** で、`pip install pymupdf` で入れると優先して使われます。**PyMuPDF を同梱したものを配布する場合は、AGPL の条件が及びます。** Releases の `seiton.exe` は同梱していません。

## 準備（初回だけ）
```powershell
cd Seiton-core
pip install -r requirements.txt     # pypdf（PDF の本文）・pypdfium2 と Pillow（画像）
ollama pull qwen3.5:9b
ollama pull qwen3.5:4b
ollama pull gemma4:e4b
```
モデル名（タグ）が違うときは `dlorg/data/config.json` の `"models"` を書き換えてください（自分用の上書きは `config.local.json`。下の「自分用の設定」）。

## インストールとテスト
```powershell
pip install .             # 通常のインストール。`seiton` コマンドが使える（既定の設定・プロンプトも同梱）
pip install -e ".[dev]"   # 開発用（編集がそのまま反映される。pytest, jsonschema も入る）
pytest                    # Ollama なしで動く（Mock を使用）
seiton --version
```
既定の設定・プロンプト・評価データは `dlorg/data/` にあり、`pip install .` でも exe でも一緒に配られます。個人用の `*.local.*` は配布物に入りません。

### 置き場所
| | git clone して動かす（開発） | `pip install .` / exe |
|---|---|---|
| 出力（`out\`） | リポジトリ直下の `out\` | `%LOCALAPPDATA%\Seiton-core\out` |
| 個人用ファイル（`*.local.*`） | リポジトリ直下 | `%LOCALAPPDATA%\Seiton-core`（中の並びは同じ） |

環境変数 `SEITON_HOME` を設定すると、どちらでも `SEITON_HOME\out` と `SEITON_HOME` 内の個人用ファイルが優先されます（他のソフトから呼ぶときに場所を固定できます）。`--out` を付ければ出力先だけ変えられます。

- Linux / WSL / macOS で `pip install` した場合の出力先は `~/.local/share/seiton-core/out`（`XDG_DATA_HOME` があればその下）です。
- `plan` の最後に、レポート（HTML・CSV）のパスと出力フォルダを表示します。見失ったときはここを見てください。
- 出力には個人のファイル名が全件入ります。カレントフォルダや整理対象の中に出さないよう、既定は上の固定の場所です。
- WSL の出力を Windows のブラウザで開くには、`\\wsl.localhost\<ディストリ名>\home\<ユーザー>\.local\share\seiton-core\out\` を開くか、`wslview <HTMLのパス>` を使います。

### exe にする（Tauri の sidecar などから呼ぶ）
```powershell
.\build_exe.ps1            # dist\seiton.exe（1ファイル、約70MB）を自分の PC で作り、動作確認まで行う
.\build_exe.ps1 -NoTest    # ビルドだけ
```
- ビルド専用の仮想環境（pyinstaller と、pypdf・pypdfium2・Pillow だけ）を `%TEMP%\seiton-build` に作って使います。普段使いの Python に torch などが入っていても、exe は大きくなりません。
- **exe は GitHub Releases で配布します**（タグ `v*` を打つと `release.yml` がビルドして `seiton.exe` と `SHA256SUMS.txt` を添付します）。署名はしていないので、ウイルス対策ソフトに誤検知されることがあります。ハッシュの確認か、上のスクリプトでの自分でのビルドもできます。配布する exe は PyMuPDF（AGPL-3.0）を含みません。
- exe の使い方は `python organize.py` と同じです（`seiton.exe plan --json -` など。終了コードも同じ）。Python は不要です。
- Ollama や外部のLLMサーバーは同梱しません。別に起動しておいてください。
- 個人用の設定は `%LOCALAPPDATA%\Seiton-core`（または `SEITON_HOME`）に置きます。

## 使い方
`pip install -e .`（または `pip install .`）のあとは、`python organize.py ...` を **`seiton ...`** と書けます（例: `seiton plan --model mock`、`seiton apply plan.json`）。以下の例は `python organize.py` で書いていますが、すべて `seiton` に読み替えられます。
```powershell
# 1) まず採点だけ（正解データ72件 × モデル数。速い）
python organize.py compare --gold-only

# 2) 全件の整理レポートもモデルごとに作る
python organize.py compare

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
```
結果は `out\` に出ます。
- `compare.html` … モデル比較（テーマ正解率・日付正解率・名前の近さ・機密の検出・速度）
- `plan_<対象フォルダ名>_<モデル>.html / .csv` … 全件の提案（判定・テーマ・年・提案フォルダ・提案名・理由）
- `cache_<モデル>_<版>.jsonl` … LLMの回答キャッシュ。同じファイル・同じプロンプトなら2回目から問い合わせない

比較表の `mock` は「LLMを使わずキーワードだけで判定した場合」の基準線です。
キーワード辞書はこのダウンロードフォルダを見て作ったので、テーマ正解率は実力より高めに出ます。

## モデルとプロバイダ（ローカル／OpenAI互換／Claude）
`--model` で使うモデルを選びます。既定は Ollama（ローカル）です。

| 指定 | 使うもの |
|---|---|
| `--model qwen3.5:4b` | Ollama（これまでどおり） |
| `--model lmstudio/モデル名` | OpenAI互換サーバー（LM Studio など。`providers.lmstudio`） |
| `--model claude` | Claude（`providers.claude` の先頭モデル）。`claude/モデル名` で指定も可 |
| `--model mock` | LLMなし（キーワード判定だけ） |

`providers` は `dlorg/data/config.json`（手元の上書きは `config.local.json`）で定義します。`type` は `ollama` / `openai` / `anthropic` です。
出力のJSON強制は型ごとに変わります（Ollama=`format`、OpenAI互換=`response_format`、Claude=tool use）。OpenAI互換サーバーが `response_format` に対応していなければ、自動で弱い形式に落とします。
llama.cpp や vLLM を使うときは、`providers` に `{"type": "openai", "base_url": "http://127.0.0.1:8080/v1", "models": ["モデル名"]}` のような項目を足します。

### クラウドに送るときの安全策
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

### 拡張子で分からないファイルの種類（任意）
拡張子なし・知らない拡張子のファイルは、既定では種類が「その他」になります。`config.local.json` に `"detectors": ["signature"]` と書くと、先頭のバイトから PDF・画像・zip などを見分けます（依存なし）。`"detectors": ["signature", "magika"]` なら、さらに [Magika](https://github.com/google/magika) でも調べます（`pip install seiton-core[magika]`。ONNX ランタイムが入って重いので、本体には入れていません）。先頭から順に試し、使えない検出器は知らせて飛ばします。拡張子で決まるファイルや拡張子そのものは変えません。`dlorg.detect.Detector`（`detect(path) -> ".png" など / None`）を満たせば、自分の検出器も `REGISTRY` に足せます。

### バックエンドを差し替える（Python から使う場合）
判定器は `dlorg.llm.Judge`（Protocol）を満たせば何でも差し込めます。`health()`、`classify(name, mtime_date, cat, text, image_b64=None)`、`capabilities()` と、`name` / `label` / `spec` / `is_cloud` が要ります。`classify` は JSON が崩れても例外にせず、`theme` を「その他」に倒して `_json_ok=False` で返します。
`capabilities()` は `Capabilities(structured_output, images, timeout_sec, repair_parse)` を返します。`structured_output` は、JSON の形をサーバー側でどこまで強制できるかです（`json_schema` / `tool` / `json_object` / `none`）。openai互換サーバーが `json_schema` を断ると `json_object`、それも断ると `none` に下がります。`none` でも、前後に文章が付いた出力から `{…}` を拾い直す修復パース（`parse_judgement`）で受けます。

## 自分用の設定（公開しない部分）
同梱の `dlorg/data/` の `config.json`・`prompts/`・`eval/gold.jsonl` は一般的な既定とダミーです。自分の書類名・固有名詞・テーマを入れるときは、`.local` 付きのファイルに置きます。`*.local.*` は `.gitignore` で除外され、配布物にも入らず、**あれば既定より優先して読み込まれます**。置く場所は上の「置き場所」の表のとおりです（clone 時はリポジトリ直下）。

| 既定（公開） | 自分用（手元のみ） | 上書きの仕方 |
|---|---|---|
| `dlorg/data/config.json` | `config.local.json` | 書いた項目だけ上書き。`theme_keywords` は**書いたテーマが先に判定される**（上から順に優先） |
| `dlorg/data/prompts/system.md` | `prompts/system.local.md` | ファイルごと差し替え |
| `dlorg/data/prompts/fewshot.jsonl` | `prompts/fewshot.local.jsonl` | ファイルごと差し替え |
| `dlorg/data/eval/gold.jsonl` | `eval/gold.local.jsonl` | ファイルごと差し替え |

## 賢くする手順
1. `compare.html` で、間違えたファイルの傾向を見る
2. 直し方を決める
   - テーマの境界があいまい → `dlorg/data/prompts/system.md` の「テーマの目安」を足す
   - 同じ種類の間違いが続く → `dlorg/data/prompts/fewshot.jsonl` に例を1件足す（**正解データと同じファイルは入れない**）
   - キーワードで確実に決まるもの → `dlorg/data/config.json` の `theme_keywords` に足す
3. `compare --gold-only` で採点し直す（プロンプトやfew-shotを変えると自動で別キャッシュになるので、消さなくてよい）

## 整理を実行する（apply / undo）
```powershell
python organize.py plan --json out\plan.json      # 1) 計画JSONを作る（何も動かさない）
python organize.py apply out\plan.json            # 2) 何をどこへ動かすか一覧だけ表示（dry-run）
python organize.py apply out\plan.json --execute  # 3) 実際に移動
python organize.py undo out\apply_log_<日時>.csv  # 取り消し
```
- 通常のファイル → `<対象フォルダ>\_整理済み\年\テーマ\`（提案名があれば改名）
- 削除候補 → `<対象フォルダ>\_to_delete\`（元の相対パスのまま隔離。**完全削除はしません**）
- **動かさないもの**（理由つきで「見送り」と表示）：更新から7日未満、機密の可能性があるもの、要確認、計画の作成後に変更されたもの
- 同名があれば上書きせず連番を付けます。移動の前後でサイズとSHA-256を確認し、`out\apply_log_*.csv` に記録します
- `_整理済み`・`_to_delete` は次回以降の走査から除外されます
- フォルダ名と日数は `dlorg/data/config.json` の `apply` で変えられます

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

## 言語（日本語／英語）
分類側（テーマ・プロンプト・few-shot・キーワード・フォルダ名）は、日本語（既定）と英語を切り替えられます。
```json
{"language": "en"}
```
`config.local.json` に書くか、環境変数 `SEITON_LANGUAGE=en` で指定します。`en` にすると、**テーマ一覧、キーワード辞書、特別扱いするテーマ名（`roles`）、LLM が返す種類（`kinds`）、システムプロンプト、few-shot、評価セット、フォルダ名（`_organized`）** が `dlorg/data/locales/en/` の英語版になります。個人用の `*.local.*`（`prompts/system.local.md` など）は、言語に関係なく同梱のものより優先されます。
- コードが特別扱いするテーマ名（写真・IT・機密・その他、`kind` の「写真」）は `config.json` の `roles` に出してあり、言語ごとに変えられます。
- 言語を足すには、`dlorg/data/locales/en/` を `locales/<コード>/` にコピーして翻訳します。`roles`・`theme_keywords`・`rules.never_delete_themes`・few-shot・評価セットのテーマが `themes` に含まれること、`kind` が `kinds` に含まれることが必要です（テストが確認します）。
- `en` にすると **CLI のメッセージ**（進捗・エラー・`--help`・見送り理由・クラウド送信の確認）と、**HTML レポート・CSV の見出し**（plan・run・compare）も英語になります（`dlorg/messages.py`。言語を足すときは、ここに辞書を足します）。整理済みフォルダの名前も言語で変わります（`ja` は `_整理済み`、`en` は `_organized`。隔離は共通の `_to_delete`）。言語を切り替えても、別の言語で作られた整理済み・隔離フォルダは走査の対象外です。計画に書かれる「理由」（`reasons`）も言語に従います（ルールが決める分。LLM が返す名前・テーマは、モデルと言語データしだいです）。`serve` の API エラーの `message` も、サーバーの言語設定に従います（`code` は同じ）。LLM に渡す問い合わせ文の枠組み（「ファイル名:」「本文（冒頭）:」など。スキーマの説明も）と、`gold-suggest --review` の確認ページも、`language` に従います（日本語の文面は従来と同じです）。**OpenAPI の説明文（`/openapi.json`）だけは日本語のまま** です。
- 手元に個人用の `config.local.json`（`themes` など）があると、それが英語版より優先されます。英語で試すときは、環境変数 `SEITON_HOME` を空のフォルダにして、リポジトリ直下の個人用ファイルも外してください。

## 定期実行（タスクスケジューラー）
**位置づけ**：いつ・何をきっかけに呼ぶか（定期実行・フォルダ監視・起動時）は、本来は組み込み先のアプリの役目で、コアの機能ではありません。`seiton run` と `register_task.ps1` は、CLI を単体で使う人向けの付属品です（コアの API・`serve`・MCP はスケジュールを持ちません）。

```powershell
seiton run                       # plan → dry-run → HTMLレポート。ファイルは動かさない
seiton run --target D:\Inbox --model qwen3.5:4b
seiton run --target "%USERPROFILE%\Downloads" "%USERPROFILE%\Desktop"   # 複数の対象を1つのレポートにまとめる
.\register_task.ps1 -DryRun      # タスクスケジューラーに登録する内容を表示するだけ
.\register_task.ps1              # 毎日 09:00 に登録（-At 21:30 -Target ... -Unregister）
```
- **自動では動かしません。** `run` は計画を作って、「動かす予定」の一覧（dry-run）をレポートに残すだけです。確認したら、レポートに書かれた `seiton apply "<計画JSON>"`（まず一覧）→ `--execute` で動かします。
- **LLM が止まっているときは何もしません。** Ollama に接続できない、モデルが無い、のときは計画も作らず終了し（終了コード 0）、理由を `out\latest.html` と `out\last_run.json` に残します。前の実行がまだ続いているときも同じです（`out\run.lock`。6時間たった古いロックは無視します）。
- **結果は `out\` に残ります。** `latest.html`（直近の結果。実行しなかった・エラーのときも理由が出る）、`last_run.json`（`schema/run.schema.json`。対象ごとの結果は `targets`）、`run_history.jsonl`（1回1行の履歴）、`runs\<時刻>\`（その回の `report.html`（全対象）と、対象ごとのフォルダ `<対象名>\`（`plan.json`・全件レポート）。新しい30件だけ残す。`config.json` の `schedule.keep_runs`）。
- 終了コード：0 完了／実行しなかった、1 想定外のエラー（`runs\<時刻>\<対象名>\error.txt`）、3 入力・設定（対象フォルダ、プロバイダ）、4 LLM への問い合わせが全て失敗（レポートは残る）、5 クラウド送信が未確認（無人実行では `--allow-cloud` が要る）。`--json` で `last_run.json` と同じ内容を標準出力に出せます。
- 対象が複数のとき、1つが失敗（フォルダが無いなど）しても残りは続けます。終了コードは、失敗した対象のうち最も大きいものです。
- 登録スクリプトは、ログオン中のユーザーとして動かします（パスワードを預けません）。実行時にコンソールが一瞬開きます。`dist\seiton.exe` があればそれを、無ければ `python organize.py` を呼びます。登録せずに試すには `-DryRun`、すぐ動かすには `Start-ScheduledTask -TaskName Seiton-core` です。

## 評価セット（正解データ）を増やす
モデルや指示を変えたときの採点（`compare --gold-only`）は、手元の正解データで行います。正解データは個人のファイルに基づくので、`eval\gold.local.jsonl`（git に入りません）に置きます。画像・スキャンPDF・zip の正解が少ないときは、候補を作って確認します。
```powershell
seiton gold-suggest --per-kind 10        # 正解に無い画像・スキャンPDF・zip を、モデルの提案つきで候補にする
seiton gold-suggest --review             # 確認用ページ（out\gold_review.html）を開く。サムネイル・ファイルへのリンク・直せる欄つき
#   → 直して「正しい」を付け、「確認結果をダウンロード」で gold.candidates.reviewed.jsonl を保存
seiton gold-suggest --adopt --from gold.candidates.reviewed.jsonl   # 「正しい」のものだけを gold.local.jsonl に追記する
#   （ページを使わず eval\gold.candidates.local.jsonl を直接直して "confirmed": true にし、`seiton gold-suggest --adopt` でもよい）
seiton compare --gold-only               # 採点し直す
```
- 公開してよい合成サンプル（英語・35件・正解つき）は [`samples/`](samples/README.md) にあります。`seiton compare --target samples/en --gold samples/en/gold.jsonl --gold-only` で、個人のファイルなしに採点できます（`--gold` は正解データのパスを指定します）。ローカルモデルでの英語の採点結果もそこに表で載せています。
- 確認用ページはブラウザの中だけで動き、何も外部へ送りません（画像は `file://` で表示します）。
- 候補のモデルの提案（theme・date・title）は**たたき台**です。必ず人が見て直します。確認なしには正解データに入りません。
- ローカルのモデルだけで動きます（クラウドは使えません）。機密の疑いのあるファイルは候補にしません。
- `--adopt` は、`config.json` の `themes` に無いテーマ（綴り違い）は取り込まずに知らせます。

## ローカルHTTP API（`seiton serve`）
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
| `POST /shutdown` | 終了 |
| `GET /openapi.json` | 定義（`schema/openapi.json`） |

エラーは `{"error": {"code", "message"}}`（`code` は CLI の終了コードと同じ意味: 1 想定外／3 入力・設定／5 クラウド送信が未確認）です。

**ファイルを動かせる API なので、次の守りを入れています。**
- ループバック（127.0.0.1 など）でしか待ち受けません。それ以外のアドレスは起動時に拒否します。
- 全リクエストにトークンが要ります。`Host` がループバック以外のもの（DNS rebinding）と、`Origin` ヘッダのあるもの（ブラウザからの別オリジン）は、トークンがあっても拒否します。CORS のヘッダは出しません。つまり、開いているWebページから勝手に呼ぶことはできません。
- `apply` は `execute: true` と明示したときだけ動かします。`undo` が読めるのは出力フォルダ内の `apply_log_*.csv` だけです。
- クラウドのモデルは、リクエストごとに `allow_cloud: true` を付けたときだけ使えます（付けないとジョブが code 5 で失敗し、何も送りません。機密は常に送られません）。
- リクエストの大きさは 32 MiB までです。想定外のエラーでも、パスなどの詳細は返しません。

## 他のソフトから使う
Pythonから：
```python
from dlorg import api
plan = api.plan(r"C:\Users\me\Downloads", model="qwen3.5:4b")   # 計画（dict）
api.save_plan(plan, "plan.json")
res = api.apply_plan(plan)                    # 既定は一覧だけ。api.apply_plan(plan, execute=True) で実行
api.undo(res["log"])                          # execute=True のときのログを渡す
```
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
Python以外から：子プロセスで呼び、標準出力のJSONを読みます。
```powershell
python organize.py plan --json -                    # 計画JSONだけを標準出力へ（進捗は標準エラー）
python organize.py apply plan.json --json           # 結果JSON（dry-run）
python organize.py apply plan.json --execute --json # 結果JSON（実行。log を undo に渡す）
python organize.py undo out\apply_log_<日時>.csv --json
```
- `--json` のとき、標準出力にはJSONだけが出ます。進捗や一覧などの人向けの表示は標準エラーです。
- 計画の形は `schema/plan.schema.json`（各項目に `action` = keep / delete_candidate / review、`dest_dir`、`new_name`、`sensitive`、`reasons` など）、`apply` / `undo` の結果は `schema/result.schema.json` です。
- 終了コード：

| コード | 意味 |
|---|---|
| 0 | 成功 |
| 1 | 一部失敗（`apply` で移動に失敗／`undo` で戻せないものがあった。結果JSONの `failed` / `skipped` を見る） |
| 2 | 引数エラー |
| 3 | 入力エラー（計画JSON・ログ・対象フォルダが読めない／形が不正）。`--json` のときは `{"error": {"code": 3, "message": "..."}}` を標準出力に出す |
| 4 | LLM に接続できない（`plan`。問い合わせが全部失敗。計画JSONは出力され、`llm_errors` が `llm_targets` と同数になる） |
| 5 | クラウドLLMへの送信が確認されていない（何も送っていない。対話端末で確認するか `--allow-cloud`） |
| 130 | `plan` を Ctrl+C で中断した。1回目は、いまの1件が終わったら止まり、そこまでの計画（`cancelled: true`）を書き出す。2回目は即時に終了。未判定の分は `review` で、`apply` は動かさない |

### 互換性の約束（他のソフトが依存してよい範囲）
- **`schema_version`**：計画（`plan`）と結果（`apply` / `undo`）は `1`、定期実行の記録（`run`）は `2`。読む側が対応していない版は **入力エラー（終了コード 3。`--json` では `error`、`serve` ではエラー応答）** になり、黙って解釈することはありません。
- **版を上げるとき**：既存の項目の意味や型を変える／消すときだけ。項目や値を **足すだけなら上げません**。読む側は、知らない項目と知らない値を無視してください。
- **公開契約の値は改名しません（追加のみ）**：`action`（`keep` / `delete_candidate` / `review`）、`name_source`（`rule` / `llm`）、終了コード、エラーの `code`。人向けの文言（`reasons`、`message`、レポート）は契約ではなく、言語や版で変わります。
- **計画の鮮度（実行側との約束）**：各ファイルの項目に、計画時点の `size` と `modified`（日付）が入ります。`sha256` は、重複の判定で計算したものに入ります。`apply` は移動の直前に、これらが今のファイルと合うか確かめ、合わないものは **動かさずに `skipped`（理由つき）で返します**。外部の実行側も同じ照合をしてください（計画を数日置いてから実行しても、古い計画で新しいファイルを動かさないため）。
- **呼び出し側が自分で動かすとき（移動の組）**：`apply`（`execute` なし＝dry-run。CLI は `apply --json`、HTTP は `POST /apply`、Python は `api.plan_moves()`）の `moves`（`kind`＝`organize` / `quarantine`、`src`、`dst`、`size`）が、動かしてよい組の一覧です。範囲外・上書き・要確認・機密・鮮度切れはもう除いてあり、除いたものは `skipped`（理由つき）に入ります。自前の取り消し履歴つきで動かすときも、この一覧と上の鮮度の照合を使ってください。
- **移動先の形**：設定の `apply.dest_template`（プロファイルごとなら `profiles.<名前>.dest_template`）で、`_整理済み` の中の分け方を変えられます。既定は `{year}/{theme}`。使える置き換えは `{year}` `{theme}` `{category}`（例：`{theme}/{year}`、`{category}`）。`..` や絶対パスは設定の誤り（終了コード 3）。既定と違う形で作った計画には `dest_template` が入ります。
- **提案名の根拠（`evidence`）**：LLM が付けた名前（`name_source` が `llm`）の行には、提案の日付と語が本文に実在するかを**コードで照合した結果**が入ります（`checked`、`date`＝`{value, found, offset, excerpt}`、`terms`＝語ごとの `{text, found, offset, excerpt}`。`offset` は LLM に渡した本文の何文字目か）。画像・スキャンなど本文が無いものは `checked: false`。日付が本文に見当たらないときは `reasons` にも書きます。名前は変えないので、確度の表示や「要確認」の扱いは呼び出し側で決めてください（語は言い換えが多いため、見つからなくても理由には書きません）。

### MCP サーバー（Claude など AI から使う）
`seiton mcp` は、[Model Context Protocol](https://modelcontextprotocol.io/) のサーバー（標準入出力）として起動します。SDK は任意の extras です（`pip install seiton-core[mcp]`）。公開する道具は **3つだけ** です。`rename_file` のような生の操作は出しません。

| 道具 | 内容 |
|---|---|
| `plan(target?, model?, limit?)` | 1つのフォルダの整理計画を作る（何も動かさない）。`plan_id`・集計・項目（要確認・削除候補が先）を返す |
| `explain(plan_id, path?)` | `path` を指定すると、その項目の根拠（テーマ・移動先・名前案・`reasons`・ルールかLLMか）。省略すると、集計と「要確認／削除候補」の一覧 |
| `apply_plan(plan_id, execute?, exclude?)` | 既定は dry-run（動かす予定の一覧だけ）。`execute: true` で移動する |

呼び出し側（AI）を信用して素通りさせないための決まりです。
- **計画はサーバーが覚えています。** 呼び出し側は `plan_id` を渡すだけで、移動先や名前は書き換えられません。`exclude` は対象から **外す** 方向にだけ効き、足すことはできません（計画にないパスを渡すとエラーで、何もしません）。
- **実行は、同じ `plan_id`・同じ `exclude` で dry-run を済ませたものだけ**です。実行した計画は使い捨てで、同じ計画を二度は実行できません。
- 実際の移動は `apply` と同じ処理です（機密・要確認は動かさない／移動先は整理済み・隔離フォルダの中だけ／サイズ・日付・SHA-256 の照合／ログCSVつき＝`undo` で戻せる）。削除はしません。
- **機密ファイルの中身は返しません。** 返すのはパス・サイズ・テーマ・名前案・理由などのメタデータだけです。
- **クラウドLLMへの送信は、呼び出し側ではなく起動する人が決めます**（`--allow-cloud`）。道具の引数にはありません。`--read-only` を付けると、`apply_plan` は常に dry-run です。

Claude Code に登録する例（Claude Desktop などは `mcpServers` に同じ `command` / `args` を書きます）:
```bash
claude mcp add seiton -- seiton mcp --read-only      # まずは読み取り専用で試す
claude mcp add seiton -- seiton mcp                  # 実行も許す（apply_plan の execute は、クライアントの承認が出るのが普通）
```
道具の説明とエラーは、呼び出し側の AI 向けに **英語固定** です。標準出力はプロトコル専用で、ログは標準エラーに出ます。道具の名前と引数は「公開契約」で、改名しません（追加のみ）。

プロバイダの設定ミス（無効・APIキー未設定・`api_key` の直書きなど）は、コード 3 です。

「見送り」（更新7日未満・機密・要確認など）は失敗ではなく、終了コードは 0 です。

公開APIは `dlorg/api.py` だけです。入出力は計画JSONに統一しています。

## 今後（未実装）
- 定期実行での自動移動（今は計画とレポートまで。確認なしで `--execute` する運用は入れていない）

## ライセンス
MIT（[LICENSE](LICENSE)）。必須の依存は許容的ライセンスです。任意の PyMuPDF だけが AGPL-3.0 または商用ライセンスです（上の「使う前に」を参照）。
