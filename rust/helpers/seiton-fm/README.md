# seiton-fm（Apple Intelligence の補助コマンド）

Rust 版の Seiton-core から Apple Intelligence（Foundation Models、オンデバイスのモデル）を呼ぶための、
Swift 製の小さなコマンドです（#31）。Foundation Models は Swift の API なので、Rust からは直接呼べません。
このコマンドを 1 件ごとに起動し、標準入出力の JSON でやりとりします。

- 必要なもの：macOS 26 以降、Apple Silicon、Apple Intelligence が有効なこと。ビルドには Xcode 26 以降。
- 推論は端末の中だけで行い、外へは何も送りません（Seiton-core はクラウド扱いにしません）。
- 文字だけを渡します。画像（`--images`）は渡しません。

## ビルドと設定

```sh
cd rust/helpers/seiton-fm
swift build -c release
cp .build/release/seiton-fm /usr/local/bin/     # PATH の通った場所へ。または設定の command に絶対パスを書く
seiton-fm --check                              # {"available": true, ...} なら使える
```

要求の `config`（設定の上書き）にプロバイダを足し、`model` に `apple` を指定します。
`command` を省くと、PATH から `seiton-fm` を探します。

```sh
seiton-rs plan --request '{"target": "/Users/me/Downloads", "model": "apple",
  "config": {"providers": {"apple": {"type": "apple", "command": "/usr/local/bin/seiton-fm"}}}}'
```

macOS 以外では、理由を添えてエラーになります。Python 版（`organize.py`）は、このプロバイダに対応していません。

## やりとりの形（版 1）

| 呼び方 | 標準出力 |
|---|---|
| `seiton-fm --version` | `{"version": 1}` |
| `seiton-fm --check` | `{"available": true/false, "reason": "使えない理由", "version": 1}` |
| `seiton-fm`（標準入力に要求） | `{"content": "判定の JSON 文字列", "shots": 使った例の数}` または `{"error": {"code": "unavailable" / "schema" / "generation", "message": "..."}}` |

要求は次の形です。

```json
{"version": 1, "instructions": "システムプロンプト", "shots": [{"user": "問い合わせ文", "assistant": "答えの JSON"}],
 "prompt": "問い合わせ文", "schema": {"type": "object", "properties": {}, "required": []}, "temperature": 0}
```

- 失敗も JSON で返し、終了コードは 0 です。要求が読めないときだけ、終了コード 2 で標準エラーに理由を出します。
- few-shot は、指示の後ろに例として並べます。モデルの文脈に入りきらないときは、例を半分ずつ減らしてやり直します。
- スキーマは Seiton-core が使う範囲（object・enum・string・boolean・number・integer）だけを扱います。

## 確認の状況

CI（macOS 26 のランナー）では、ビルドとやりとりの形だけを確かめています。ランナーでは Apple Intelligence が
使えないため、推論の結果と精度は Mac の実機で確かめる必要があります（未確認）。
