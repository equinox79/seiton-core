# 固定の正解データ（golden）

Python 版の `mock` モデルが出す計画 JSON を「正解の見本」として固定したものです（issue #29：Rust 版などが同じ入力で同じ計画を出すことの確認用）。

- `cases/<名前>.json`：1 ケース = 1 ファイル。言語に依存しません。
- Python 版のテスト：`tests/test_golden.py`（保存済みと一致するか）。
- 書き直し：`python -m tests.golden.generate`（`--check` で差分だけ確認）。挙動を意図して変えたときだけ書き直し、差分をレビューします。

## ケースの形

```json
{
  "name": "ja_basic", "description": "...", "language": "ja", "model": "mock",
  "files": [{"path": "sub/a.txt", "text": "本文", "mtime": 1709640000},
            {"path": "setup.exe", "base64": "...", "mtime": 1709640000}],
  "dirs": ["空フォルダの相対パス"],
  "expected": { "...計画JSON（schema/plan.schema.json）..." }
}
```

## 別の実装が確かめること

1. 空のフォルダに、`files` と `dirs` のとおりにファイルを作る（`path` は `/` 区切り。内容は `text`＝UTF-8 か `base64`。更新時刻は `mtime`＝UNIX 秒）。
2. 設定は**同梱の公開データだけ**（`dlorg/data/config.json`、`language` のロケール）。個人用の `*.local.*` は読まない。
3. `model` が `mock`（キーワード判定のみ。LLM を使わない）で計画を作る。
4. 出力が `expected` と一致するか比べる。比べるのは **`entries`・`summary`・その他のトップ階層の項目すべて**。除くのは次の 4 つだけ：`generated_at`・`seconds`・`root`・`prompt_version`（`tests/golden/util.py` の `VOLATILE`）。
5. `entries` の順序も一致させる（パスの昇順）。

## 注意

- これは「Python 版がいまこう出す」の記録で、**正しさの保証ではありません**。正しさ（精度）は `eval/gold.jsonl` と `samples/en/gold.jsonl` の採点で測ります。
- `mtime` は 2024-03-05 12:00 UTC を基準にしています（どのタイムゾーンでも日付が同じ・90 日より十分古い）。「更新が新しい」ことに依存するケース（`apply` の 7 日ルールなど）は、現在時刻に左右されるので、まだ含めていません。
- 中身を読む必要のあるバイナリ（PDF・画像・Office）は含めていません。本文の取り出しは別の部品で、移植の順番も後です。
- `en_samples` は `samples/en/` の合成サンプルから作ります。そのファイルを変えたら、書き直しが必要です。
