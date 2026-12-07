# インストールと動作環境

[README に戻る](../README.md)

## 動作環境
- **Windows**：本命。実機で使っていて、CI（テスト・配布物・exe）もここで通しています。
- **Ubuntu / macOS**：CI でテストが通っています（Python 3.10・3.12）。実機での使い込みはまだです。個人用ファイルと出力は `~/.local/share/seiton-core` に置かれ、既定の対象は `~/Downloads` です。
- Windows 専用のもの：`register_task.ps1`（タスクスケジューラー。他の OS では cron や launchd から `seiton run` を呼びます）、`build_exe.ps1` と `dist\seiton.exe`、確認ページを自動で開く動作、`desktop` プロファイルが守る `.lnk`。
- 本体は Python（3.10 以上）です。例は PowerShell 風ですが、`pip` と `seiton` のコマンドはどの OS でも同じです。

## 準備（初回だけ）
```powershell
cd Seiton-core
pip install -r requirements.txt     # pypdf（PDF の本文）・pypdfium2 と Pillow（画像）
ollama pull qwen3.5:4b              # 既定のモデル
ollama pull qwen3.5:9b              # 比較用（任意）
ollama pull gemma4:e4b              # 比較用（任意）
```
モデル名（タグ）が違うときは `dlorg/data/config.json` の `"models"` を書き換えてください（自分用の上書きは `config.local.json`。[設定](configuration.md)を参照）。

## インストールとテスト
```powershell
pip install .             # 通常のインストール。`seiton` コマンドが使える（既定の設定・プロンプトも同梱）
pip install -e ".[dev]"   # 開発用（編集がそのまま反映される。pytest, jsonschema も入る）
pytest                    # Ollama なしで動く（Mock を使用）
seiton --version
```
既定の設定・プロンプト・評価データは `dlorg/data/` にあり、`pip install .` でも exe でも一緒に配られます。個人用の `*.local.*` は配布物に入りません。

任意の extras：`pip install ".[mcp]"`（[MCP サーバー](mcp.md)）、`pip install ".[magika]"`（[種類の判定](models.md#拡張子で分からないファイルの種類任意)）。

## macOS / Linux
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

## 置き場所
| | git clone して動かす（開発） | `pip install .` / exe |
|---|---|---|
| 出力（`out\`） | リポジトリ直下の `out\` | `%LOCALAPPDATA%\Seiton-core\out` |
| 個人用ファイル（`*.local.*`） | リポジトリ直下 | `%LOCALAPPDATA%\Seiton-core`（中の並びは同じ） |

環境変数 `SEITON_HOME` を設定すると、どちらでも `SEITON_HOME\out` と `SEITON_HOME` 内の個人用ファイルが優先されます（他のソフトから呼ぶときに場所を固定できます）。`--out` を付ければ出力先だけ変えられます。

- Linux / WSL / macOS で `pip install` した場合の出力先は `~/.local/share/seiton-core/out`（`XDG_DATA_HOME` があればその下）です。
- `plan` の最後に、レポート（HTML・CSV）のパスと出力フォルダを表示します。見失ったときはここを見てください。
- 出力には個人のファイル名が全件入ります。カレントフォルダや整理対象の中に出さないよう、既定は上の固定の場所です。
- WSL の出力を Windows のブラウザで開くには、`\\wsl.localhost\<ディストリ名>\home\<ユーザー>\.local\share\seiton-core\out\` を開くか、`wslview <HTMLのパス>` を使います。

## exe（Python なしで使う・Tauri の sidecar などから呼ぶ）
```powershell
.\build_exe.ps1            # dist\seiton.exe（1ファイル、約70MB）を自分の PC で作り、動作確認まで行う
.\build_exe.ps1 -NoTest    # ビルドだけ
```
- ビルド専用の仮想環境（pyinstaller と、pypdf・pypdfium2・Pillow だけ）を `%TEMP%\seiton-build` に作って使います。普段使いの Python に torch などが入っていても、exe は大きくなりません。
- **exe は GitHub Releases で配布します**（タグ `v*` を打つと `release.yml` がビルドして `seiton.exe` と `SHA256SUMS.txt` を添付します）。署名はしていないので、ウイルス対策ソフトに誤検知されることがあります。ハッシュの確認か、上のスクリプトでの自分でのビルドもできます。配布する exe は PyMuPDF（AGPL-3.0）を含みません。
- exe の使い方は `python organize.py` と同じです（`seiton.exe plan --json -` など。終了コードも同じ）。Python は不要です。
- Ollama や外部のLLMサーバーは同梱しません。別に起動しておいてください。
- 個人用の設定は `%LOCALAPPDATA%\Seiton-core`（または `SEITON_HOME`）に置きます。

## ライセンスの注意
本ツールのコードは MIT です。依存は、PDF の本文に pypdf（BSD）、画像の縮小・スキャン PDF の画像化に pypdfium2（Apache-2.0 / BSD）と Pillow（HPND）で、いずれも許容的ライセンスです。[PyMuPDF](https://pymupdf.readthedocs.io/)（AGPL-3.0 または商用）は **任意** で、`pip install pymupdf` で入れると優先して使われます。**PyMuPDF を同梱したものを配布する場合は、AGPL の条件が及びます。** Releases の `seiton.exe` は同梱していません。
