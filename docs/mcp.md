# MCP サーバー（Claude など AI から使う）

[README に戻る](../README.md) ・ [他のソフトから使う](integration.md)

`seiton mcp` は、[Model Context Protocol](https://modelcontextprotocol.io/) のサーバー（標準入出力）として起動します。SDK は任意の extras です（`pip install seiton-core[mcp]`）。公開する道具は **3つだけ** です。`rename_file` のような生の操作は出しません。

| 道具 | 内容 |
|---|---|
| `plan(target?, model?, limit?)` | 1つのフォルダの整理計画を作る（何も動かさない）。`plan_id`・集計・項目（要確認・削除候補が先）を返す |
| `explain(plan_id, path?)` | `path` を指定すると、その項目の根拠（テーマ・移動先・名前案・`reasons`・ルールかLLMか）。省略すると、集計と「要確認／削除候補」の一覧 |
| `apply_plan(plan_id, execute?, exclude?)` | 既定は dry-run（動かす予定の一覧だけ）。`execute: true` で移動する |

## 呼び出し側（AI）を信用しないための決まり
- **計画はサーバーが覚えています。** 呼び出し側は `plan_id` を渡すだけで、移動先や名前は書き換えられません。`exclude` は対象から **外す** 方向にだけ効き、足すことはできません（計画にないパスを渡すとエラーで、何もしません）。
- **実行は、同じ `plan_id`・同じ `exclude` で dry-run を済ませたものだけ**です。実行した計画は使い捨てで、同じ計画を二度は実行できません。
- 実際の移動は `apply` と同じ処理です（機密・要確認は動かさない／移動先は整理済み・隔離フォルダの中だけ／サイズ・日付・SHA-256 の照合／ログCSVつき＝`undo` で戻せる）。削除はしません。
- **機密ファイルの中身は返しません。** 返すのはパス・サイズ・テーマ・名前案・理由などのメタデータだけです。
- **クラウドLLMへの送信は、呼び出し側ではなく起動する人が決めます**（`--allow-cloud`）。道具の引数にはありません。`--read-only` を付けると、`apply_plan` は常に dry-run です。

## 登録
Claude Code に登録する例（Claude Desktop などは `mcpServers` に同じ `command` / `args` を書きます）:
```bash
claude mcp add seiton -- seiton mcp --read-only      # まずは読み取り専用で試す
claude mcp add seiton -- seiton mcp                  # 実行も許す（apply_plan の execute は、クライアントの承認が出るのが普通）
```
道具の説明とエラーは、呼び出し側の AI 向けに **英語固定** です。標準出力はプロトコル専用で、ログは標準エラーに出ます。道具の名前と引数は「公開契約」で、改名しません（追加のみ）。
