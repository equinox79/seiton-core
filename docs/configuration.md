# 設定（自分用の設定・言語）

[README に戻る](../README.md)

## 自分用の設定（公開しない部分）
同梱の `dlorg/data/` の `config.json`・`prompts/`・`eval/gold.jsonl` は一般的な既定とダミーです。自分の書類名・固有名詞・テーマを入れるときは、`.local` 付きのファイルに置きます。`*.local.*` は `.gitignore` で除外され、配布物にも入らず、**あれば既定より優先して読み込まれます**。置く場所は [インストール](install.md#置き場所) の表のとおりです（clone 時はリポジトリ直下）。

| 既定（公開） | 自分用（手元のみ） | 上書きの仕方 |
|---|---|---|
| `dlorg/data/config.json` | `config.local.json` | 書いた項目だけ上書き。`theme_keywords` は**書いたテーマが先に判定される**（上から順に優先） |
| `dlorg/data/prompts/system.md` | `prompts/system.local.md` | ファイルごと差し替え |
| `dlorg/data/prompts/fewshot.jsonl` | `prompts/fewshot.local.jsonl` | ファイルごと差し替え |
| `dlorg/data/eval/gold.jsonl` | `eval/gold.local.jsonl` | ファイルごと差し替え |

`config.local.json` で変えられる主なもの：
- `models`（使うモデルの一覧。先頭が既定）、`providers`（[モデルとプロバイダ](models.md)）
- `themes`・`theme_keywords`（テーマとキーワード辞書）
- `targets`・`profiles`（[対象フォルダとプロファイル](usage.md#対象フォルダとプロファイル)）
- `apply`（整理済みフォルダの名前・見送る日数・`dest_template`）
- `language`（下記）、`detectors`（[種類の判定](models.md#拡張子で分からないファイルの種類任意)）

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
