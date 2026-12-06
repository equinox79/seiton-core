//! 人に見せる文言・LLM への問い合わせ文の枠組み（`dlorg/messages.py`）。日本語と英語。
//!
//! 表は `messages.json`（`tests/golden/gen_rules.py` が Python 版のカタログから生成。手で書き換えない。
//! 古くなると Python 側のテスト `test_rules_vectors_are_up_to_date` が落ちる）。
//! 入っているのは `why.*`（計画の理由）・`api.*`・`prompt.*`（問い合わせ文）・`llm.*`（プロバイダの設定エラー）。

use std::sync::OnceLock;

use serde_json::Value;

fn catalog() -> &'static Value {
    static C: OnceLock<Value> = OnceLock::new();
    C.get_or_init(|| {
        serde_json::from_str(include_str!("messages.json")).expect("messages.json is valid")
    })
}

/// 文言を引く。`args` は `{名前}` の置換。`ja` 以外は英語。知らない鍵は鍵をそのまま返す。
pub fn msg(lang: &str, key: &str, args: &[(&str, &str)]) -> String {
    let lang = if lang == "ja" { "ja" } else { "en" };
    let Some(text) = catalog()[lang][key].as_str() else {
        return key.to_string();
    };
    let mut s = text.to_string();
    for (name, value) in args {
        s = s.replace(&format!("{{{name}}}"), value);
    }
    s
}

/// 理由の文を作る（[`msg`] の別名）。
pub fn why(lang: &str, key: &str, args: &[(&str, &str)]) -> String {
    msg(lang, key, args)
}

/// 表にある鍵（テスト用）。
pub fn keys(lang: &str) -> Vec<String> {
    let lang = if lang == "ja" { "ja" } else { "en" };
    catalog()[lang]
        .as_object()
        .map(|m| m.keys().cloned().collect())
        .unwrap_or_default()
}
