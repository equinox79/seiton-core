//! メッセージ表（`src/messages.json`。Python 版のカタログから生成）の引き方と置換。
//! 表の内容が Python 版と同じであることは、Python 側のテスト（`test_rules_vectors_are_up_to_date`）が見る。

use seiton_core::messages::{keys, msg, why};

#[test]
fn catalog_has_the_keys_the_pipeline_uses() {
    for lang in ["ja", "en"] {
        let k = keys(lang);
        for need in [
            "why.dup",
            "why.join",
            "why.placeholder_folder",
            "api.not_judged",
            "api.llm_error_reason",
            "api.cloud_sensitive",
            "prompt.name",
            "prompt.tool_desc",
            "llm.cloud_disabled",
        ] {
            assert!(k.iter().any(|x| x == need), "{lang}: {need} が無い");
        }
        assert!(k.len() > 60, "{lang}: 件数が少なすぎる {}", k.len());
        // 引けない鍵は鍵のまま返る（表に無い鍵を黙って空にしない）。
        for key in &k {
            assert_ne!(msg(lang, key, &[]), "", "{lang} {key}");
        }
    }
    assert_eq!(msg("ja", "no.such.key", &[]), "no.such.key");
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
    // ja 以外は英語。
    assert_eq!(msg("fr", "why.empty_folder", &[]), "Empty folder");
}
