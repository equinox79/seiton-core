//! 理由の文言（`why.*`）が Python 版のカタログと同じ。正解は `tests/golden/messages.json`。

use std::fs;
use std::path::Path;

use seiton_core::messages::why;
use serde_json::Value;

#[test]
fn why_messages_match_python() {
    let p = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../tests/golden/messages.json");
    let v: Value = serde_json::from_str(&fs::read_to_string(p).unwrap()).unwrap();
    let mut n = 0;
    for (lang, msgs) in v.as_object().unwrap() {
        for (key, text) in msgs.as_object().unwrap() {
            // 置換なしで引くと、`{名前}` はそのまま残る（Python のカタログと同じ形）。
            assert_eq!(why(lang, key, &[]), text.as_str().unwrap(), "{lang} {key}");
            n += 1;
        }
    }
    assert!(n >= 34, "why.* の件数が少なすぎる: {n}");
}

#[test]
fn placeholders_are_replaced() {
    assert_eq!(
        why("en", "why.dup", &[("keep", "a/b.txt")]),
        "Exact duplicate (kept: a/b.txt)"
    );
    assert_eq!(
        why("ja", "why.old_installer", &[("days", "90")]),
        "90日以上前のインストーラ（再入手可）"
    );
}
