# 評価と精度の改善

[README に戻る](../README.md)

## モデルを比べる（compare）
```powershell
# 1) まず採点だけ（正解データ × モデル数。速い）
python organize.py compare --gold-only

# 2) 全件の整理レポートもモデルごとに作る
python organize.py compare
```
- `compare.html` … モデル比較（テーマ正解率・日付正解率・名前の近さ・機密の検出・速度）
- 比較表の `mock` は「LLMを使わずキーワードだけで判定した場合」の基準線です。キーワード辞書は手元のダウンロードフォルダを見て作ったので、テーマ正解率は実力より高めに出ます。

## 賢くする手順
1. `compare.html` で、間違えたファイルの傾向を見る
2. 直し方を決める
   - テーマの境界があいまい → `dlorg/data/prompts/system.md` の「テーマの目安」を足す
   - 同じ種類の間違いが続く → `dlorg/data/prompts/fewshot.jsonl` に例を1件足す（**正解データと同じファイルは入れない**）
   - キーワードで確実に決まるもの → `dlorg/data/config.json` の `theme_keywords` に足す
3. `compare --gold-only` で採点し直す（プロンプトやfew-shotを変えると自動で別キャッシュになるので、消さなくてよい）

自分用に変えるときは、`.local` 付きのファイルに置きます（[設定](configuration.md)）。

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
- 公開してよい合成サンプル（英語・35件・正解つき）は [`samples/`](../samples/README.md) にあります。`seiton compare --target samples/en --gold samples/en/gold.jsonl --gold-only` で、個人のファイルなしに採点できます（`--gold` は正解データのパスを指定します）。ローカルモデルでの英語の採点結果もそこに表で載せています。
- 確認用ページはブラウザの中だけで動き、何も外部へ送りません（画像は `file://` で表示します）。
- 候補のモデルの提案（theme・date・title）は**たたき台**です。必ず人が見て直します。確認なしには正解データに入りません。
- ローカルのモデルだけで動きます（クラウドは使えません）。機密の疑いのあるファイルは候補にしません。
- `--adopt` は、`config.json` の `themes` に無いテーマ（綴り違い）は取り込まずに知らせます。
