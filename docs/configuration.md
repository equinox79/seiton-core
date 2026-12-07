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

## キーワード辞書の書き方（指針と点検）
`theme_keywords` は「テーマ → 正規表現（キーワードを `|` でつなぐ）」です。判定の順は次のとおりです。
1. **ファイル名・パス**に当たれば、そのテーマ（**上に書いたテーマが勝つ**）。
2. 当たらなければ**本文**（対象直下のファイルだけ）で、いちばん多く当たったテーマ。ただし **2語以上**当たったときだけ（機密・認証情報は1語でよい）。
3. それでも決まらなければ、意味の判断は LLM に任せます。

良い辞書にするための指針：
- **確実なものだけ当てる**（適合率を優先）。間違って振り分けるルールは、振り分けないより悪い。広く当てるより、外れない語を選ぶ。
- **ルールと LLM の守備範囲を分ける**。ルールは確実に言えること（拡張子、決まった送り主の名前、完全に一致する語）だけ。意味の判断は LLM に残す。
- **自分のフォルダに実在する語で書く**（「請求書っぽいもの」ではなく「でんき使用量のお知らせ」のように）。
- **狭く始めて広げる**。1テーマ・数語から始め、当たり方を見て足す。
- **足したら採点する**。`compare --gold-only` で前の数値と比べ、下がるなら戻す（[評価](evaluation.md)）。
- 1語だけの短いキーワード（「税」など）は、関係のない名前にも当たりやすいので、下の点検で当たった例を確かめる。

**点検（`seiton rules-check`）**：いまの辞書を対象フォルダの実ファイルに当てて、何も動かさず（LLM も使わず）次を表示します。
```powershell
seiton rules-check                       # 既定の対象（ダウンロード）。--target で変える
seiton rules-check -v                    # 全部表示
seiton rules-check --json > check.json   # 機械可読（標準出力は JSON だけ）
```
- テーマごとの件数（パスで決まる／本文で決まる）と、キーワードごとの当たり（パス・本文の件数と例）
- **どのファイルにも当たらないキーワード**（消してよいか、書き方が違うかを確かめる）
- **パスが複数のテーマに当たるファイル**（上のテーマが勝っている。順番に頼っている箇所）
- **ルールで決まらないファイルの名前によく出る語**（キーワードの候補。2件以上に出る語だけ。そのまま足さず、当たってよいかを確かめてから）

**語だけを足す（`theme_keywords_extra`）**：`config.local.json` の `theme_keywords` にテーマを書くと、そのテーマが**先に**判定されるようになります（順序が変わる）。順序を変えずに語だけ足すときは、こちらを使います。
```json
{"theme_keywords_extra": {"健康・医療": ["整骨院", "接骨"]}}
```
各テーマの正規表現の末尾に `|整骨院|接骨` としてつなぎます（語は正規表現。辞書に無いテーマの分は使いません）。下の `learn --adopt` もここに書きます。

## 訂正から学ぶ（seiton learn）
提案への訂正を記録し、そこから**候補**を作ります。設定を黙って書き換えることはなく、人が確認したものだけを個人用の設定に書きます。
```powershell
# 1. 訂正を記録（計画の1行について、正しいテーマ・題・日付）。learn\corrections.local.jsonl に足す
seiton learn --record out\plan.json --path "町内会_回覧板.pdf" --theme "住まい・管理組合" --title "回覧板"
# 2. 候補を作る（learn\candidates.local.jsonl。confirmed: false）。--target は正解データのファイルがあるフォルダ
seiton learn
# 3. candidates を開いて、正しいものを "confirmed": true にする
# 4. 取り込む（confirmed のものだけ）。そのあと compare --gold-only で採点して前と比べる
seiton learn --adopt
```
- **キーワードの候補**：テーマを直したファイルの名前の語（もう辞書に当たる語・意味のない名前の語は除く。訂正どうしで行き先が食い違う語も除く）。正解データでルールだけの判定を足す前と比べ、**正解が減るもの（`broken`）は取り込みません**。取り込み先は `theme_keywords_extra`。
- **few-shot の候補**：本文のある訂正を、LLM への問い合わせの例にします。取り込み先は `prompts/fewshot.local.jsonl`（無ければ同梱の例を写してから足します。プロンプトの版が変わり、LLM のキャッシュも切り替わります）。**正解データにあるファイルは入れません**（採点が甘くなるため）。
- 機密（計画で `sensitive`、または訂正後のテーマが機密）は、本文を記録せず、few-shot の候補にもしません。記録・候補は個人用（`*.local.*`）で、git にも配布物にも入りません。
- 他のソフトからは `api.record_correction(plan, path, {"theme": ...})` で記録できます（[他のソフトから使う](integration.md#python-から)）。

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
