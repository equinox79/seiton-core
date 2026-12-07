# Seiton-core — 雑多に置かれたファイルを整理整頓する（軽量LLM版）

<p align="center"><img src="docs/images/eyecatch.webp" alt="Seiton-core：ダウンロードフォルダに散らかったファイル（IMG_0234.jpg、ダウンロード (1).pdf など）を、日付と内容に沿った名前とフォルダ（Documents / Photos / Invoices）に整理する" width="100%"></p>

日本語 | [English](README.en.md)

ダウンロード、デスクトップ、書類の置き場など、**ファイルが雑多にたまったフォルダ**を、手元の PC で動く小さな LLM（既定は Ollama）で整理します。クラウドには送りません（設定で使うこともできます）。

- **何をするか**：ファイルごとに「どのフォルダへ（`年\テーマ`）」「どんな名前に（`2024-05-12_運動会のお知らせ.pdf` など）」「消してよさそうか」を提案します。
- **安全な順番**：`plan`（提案を作るだけ）→ `apply`（何をどこへ動かすか一覧で確認）→ `apply --execute`（実際に移動）→ 必要なら `undo`（元に戻す）。
- **削除はしません**：消してよさそうなものも `_to_delete` フォルダへ移すだけです。削除候補の判断に LLM は使わず、ルール（完全な重複、ダウンロード途中のファイル、古いインストーラなど）だけで決めます。

## 使う前に（必ず読んでください）
- **ファイルを動かすツールです。自己責任で使ってください。** 初めて `--execute` する前に、大事なフォルダはバックアップを取り、`apply` の一覧（dry-run）を必ず確認してください。
- `undo` で戻せますが、元の場所に別のファイルが置かれた場合などは戻せません。
- 更新から7日未満のもの、機密（パスワード・カード番号など）の可能性があるもの、要確認のものは動かしません。

## 必要なもの
- Windows（本命）。macOS / Ubuntu もテストは通っています（→ [インストール](docs/install.md)）
- Python 3.10 以上
- [Ollama](https://ollama.com/) と、モデル `qwen3.5:4b`（開発に使っている VRAM 8GB の GPU で、1件あたり1〜2秒）

Python を入れたくない場合は、Releases の `seiton.exe` も使えます（→ [インストール](docs/install.md#exepython-なしで使うtauri-の-sidecar-などから呼ぶ)）。

## クイックスタート（Windows / PowerShell）
```powershell
git clone https://github.com/equinox79/seiton-core
cd seiton-core
pip install .                        # `seiton` コマンドが入る
ollama pull qwen3.5:4b               # 既定のモデル

seiton plan --json plan.json         # 1) ダウンロードフォルダの整理案を作る（何も動かさない）
                                     #    最後に表示される HTML レポートをブラウザで開いて確認
seiton apply plan.json               # 2) 何をどこへ動かすか一覧だけ表示（dry-run）
seiton apply plan.json --execute     # 3) 納得したら実際に移動
seiton undo <表示された apply_log_*.csv>   # 元に戻すとき
```
- Ollama なしでまず試すなら `seiton plan --model mock`（キーワードだけで判定）。
- 別のフォルダを整理するなら `--target "%USERPROFILE%\Desktop"` のように指定します。
- 整理されたファイルは `<対象フォルダ>\_整理済み\年\テーマ\` に入ります。

## 仕組み
| 担当 | やること |
|---|---|
| ルール（`dlorg/rules.py`） | 重複・空フォルダ・古いインストーラ・ダウンロード途中のファイルの検出、ブラウザの「(1)」の除去、先頭日付の統一、重要書類の保護 |
| LLM（`dlorg/llm.py`） | ルールで決められないファイル（意味のない名前・テーマ不明）だけを1件ずつ読み、テーマ・文書の日付・名前・機密かを返す |
| 知識（`dlorg/data/`） | テーマ一覧とキーワード辞書、命名規則、LLM への指示と例。自分用の上書きは `*.local.*` に置く |

## ドキュメント
| 知りたいこと | 資料 |
|---|---|
| インストール、macOS / Linux、exe、出力の置き場所 | [docs/install.md](docs/install.md) |
| 使い方（plan / apply / undo）、対象フォルダ、定期実行 | [docs/usage.md](docs/usage.md) |
| モデルの選び方、LM Studio・Claude などの使い方、クラウドの安全策 | [docs/models.md](docs/models.md) |
| 自分用の設定（テーマ・キーワード）、英語への切り替え | [docs/configuration.md](docs/configuration.md) |
| 精度の測り方と上げ方（正解データ・モデル比較） | [docs/evaluation.md](docs/evaluation.md) |
| 他のソフトから呼ぶ（Python API・子プロセス・終了コード・互換性の約束） | [docs/integration.md](docs/integration.md) |
| ローカル HTTP API（`seiton serve`） | [docs/serve.md](docs/serve.md) |
| MCP サーバー（Claude など AI から使う） | [docs/mcp.md](docs/mcp.md) |
| 計画・結果 JSON の形 | [schema/](schema/) |
| 英語の合成サンプルと採点結果 | [samples/](samples/README.md) |

## ライセンス
MIT（[LICENSE](LICENSE)）。必須の依存は許容的ライセンスです。任意の PyMuPDF だけが AGPL-3.0 または商用ライセンスです（→ [インストール](docs/install.md#ライセンスの注意)）。
