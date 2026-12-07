//! 設定の読み込みと、設定の正規表現（Python 書式）の適合テスト。
//! 正解は `tests/golden/config/<言語>.json`（Python 版が読み込んだ設定）と `<言語>.vectors.json`（入出力）。

use std::fs;
use std::path::Path;

use seiton_core::rules::{keyword_theme, Category};
use seiton_core::Config;
use serde_json::Value;

fn read(rel: &str) -> Value {
    let p = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../tests/golden/config")
        .join(rel);
    serde_json::from_str(&fs::read_to_string(p).unwrap()).unwrap()
}

fn s(v: &Value) -> &str {
    v.as_str().unwrap()
}

fn keys(v: &Value) -> Vec<&str> {
    v.as_object().unwrap().keys().map(String::as_str).collect()
}

#[test]
fn loaded_config_equals_python() {
    for lang in ["ja", "en"] {
        let want = read(&format!("{lang}.json"));
        let got = Config::bundled(lang).unwrap();
        assert_eq!(got.value, want, "{lang}: 読み込んだ設定が違う");
        // theme_keywords は順序が優先順位なので、順序も同じであること。
        assert_eq!(
            keys(&got.value["theme_keywords"]),
            keys(&want["theme_keywords"]),
            "{lang}: theme_keywords の順序"
        );
        assert_eq!(
            got.theme_names().collect::<Vec<_>>(),
            keys(&want["theme_keywords"]),
            "{lang}"
        );
    }
}

#[test]
fn unknown_language_is_an_error() {
    assert!(Config::bundled("fr").is_err());
}

#[test]
fn bad_regex_is_an_error() {
    let mut v = Config::bundled("ja").unwrap().value;
    v["theme_keywords"]["壊れた"] = Value::String("(".into());
    assert!(Config::from_value(v).is_err());
}

#[test]
fn local_overrides_come_first_like_python() {
    // 個人用の追加テーマは、公開側より先に判定される（api._merge のキー順）。
    let local: Value = serde_json::json!({"theme_keywords": {"趣味": "ハンドリング"}});
    let cfg = Config::load("ja", Some(&local)).unwrap();
    assert_eq!(cfg.theme_names().next(), Some("趣味"));
    assert_eq!(
        keyword_theme(
            &cfg,
            "ハンドリング練習.txt",
            "ハンドリング練習.txt",
            Category::Text,
            ""
        ),
        "趣味"
    );
}

#[test]
fn extra_keywords_are_appended_without_changing_the_order() {
    // learn.apply_extra と同じ：テーマの末尾に足す。順序（優先順位）は変えない。無いテーマの分は使わない。
    let base = Config::bundled("ja").unwrap();
    let local: Value = serde_json::json!({"theme_keywords_extra": {
        "健康・医療": ["整骨院", "接骨"], "無いテーマ": ["x"]}});
    let cfg = Config::load("ja", Some(&local)).unwrap();
    assert_eq!(
        cfg.theme_names().collect::<Vec<_>>(),
        base.theme_names().collect::<Vec<_>>()
    );
    assert_eq!(
        s(&cfg.value["theme_keywords"]["健康・医療"]),
        format!(
            "{}|整骨院|接骨",
            s(&base.value["theme_keywords"]["健康・医療"])
        )
    );
    assert_eq!(
        keyword_theme(
            &cfg,
            "整骨院_2024.pdf",
            "整骨院_2024.pdf",
            Category::Pdf,
            ""
        ),
        "健康・医療"
    );
    let bad: Value = serde_json::json!({"theme_keywords_extra": {"健康・医療": [1]}});
    assert!(Config::load("ja", Some(&bad)).is_err());
}

#[test]
fn keyword_theme_matches_python() {
    for lang in ["ja", "en"] {
        let cfg = Config::bundled(lang).unwrap();
        let v = read(&format!("{lang}.vectors.json"));
        for c in v["keyword_theme"].as_array().unwrap() {
            let path = s(&c["path"]);
            let name = path.rsplit('/').next().unwrap();
            let cat = Category::parse(s(&c["cat"])).unwrap();
            let got = keyword_theme(&cfg, path, name, cat, s(&c["text"]));
            assert_eq!(
                got,
                s(&c["theme"]),
                "{lang}: path={path:?} text={:?}",
                c["text"]
            );
        }
    }
}

#[test]
fn name_and_text_patterns_match_python() {
    for lang in ["ja", "en"] {
        let cfg = Config::bundled(lang).unwrap();
        let v = read(&format!("{lang}.vectors.json"));
        for c in v["meaningless_name"].as_array().unwrap() {
            let n = s(&c["name"]);
            assert_eq!(
                cfg.is_meaningless_name(n),
                c["out"].as_bool().unwrap(),
                "{lang}: meaningless {n:?}"
            );
        }
        for c in v["photo_zip"].as_array().unwrap() {
            let n = s(&c["name"]);
            assert_eq!(
                cfg.is_photo_zip(n),
                c["out"].as_bool().unwrap(),
                "{lang}: photo_zip {n:?}"
            );
        }
        for c in v["sensitive_words"].as_array().unwrap() {
            let t = s(&c["text"]);
            assert_eq!(
                cfg.has_sensitive_words(t),
                c["out"].as_bool().unwrap(),
                "{lang}: sensitive {t:?}"
            );
        }
    }
}
