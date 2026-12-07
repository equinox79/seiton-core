//! ルール関数の適合テスト。正解は `tests/golden/rules.json`（Python 版の入出力）。

use std::collections::HashSet;
use std::fs;
use std::path::Path;

use seiton_core::rules::*;
use serde_json::Value;

fn vectors() -> Value {
    let p = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../tests/golden/rules.json");
    serde_json::from_str(&fs::read_to_string(p).expect("tests/golden/rules.json がありません"))
        .unwrap()
}

fn s(v: &Value) -> &str {
    v.as_str().unwrap()
}

fn opt(v: &Value) -> Option<String> {
    v.as_str().map(str::to_string)
}

#[test]
fn date_from_name_matches_python() {
    for c in vectors()["date_from_name"].as_array().unwrap() {
        let name = s(&c["name"]);
        let got =
            date_from_name(name).map(|(d, end)| (d, name.chars().skip(end).collect::<String>()));
        let want = opt(&c["date"]).map(|d| (d, s(&c["rest"]).to_string()));
        assert_eq!(got, want, "name={name:?}");
    }
}

#[test]
fn year_from_name_matches_python() {
    for c in vectors()["year_from_name"].as_array().unwrap() {
        let name = s(&c["name"]);
        assert_eq!(year_from_name(name), opt(&c["year"]), "name={name:?}");
    }
}

#[test]
fn sanitize_matches_python() {
    for c in vectors()["sanitize"].as_array().unwrap() {
        let (name, ext) = (s(&c["name"]), s(&c["ext"]));
        assert_eq!(
            sanitize(name, ext),
            s(&c["out"]),
            "name={name:?} ext={ext:?}"
        );
    }
}

#[test]
fn normalize_name_matches_python() {
    for c in vectors()["normalize_name"].as_array().unwrap() {
        let name = s(&c["name"]);
        let existing: HashSet<String> = c["existing"]
            .as_array()
            .unwrap()
            .iter()
            .map(|x| s(x).to_string())
            .collect();
        let got = normalize_name(name, &existing).map(|(n, why)| {
            (
                n,
                why.iter().map(|w| w.key().to_string()).collect::<Vec<_>>(),
            )
        });
        let want = opt(&c["new_name"]).map(|n| {
            (
                n,
                c["why"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|x| s(x).to_string())
                    .collect::<Vec<_>>(),
            )
        });
        assert_eq!(got, want, "name={name:?} existing={existing:?}");
    }
}

#[test]
fn luhn_ok_matches_python() {
    for c in vectors()["luhn_ok"].as_array().unwrap() {
        let d = s(&c["digits"]);
        assert_eq!(luhn_ok(d), c["out"].as_bool().unwrap(), "digits={d:?}");
    }
}

#[test]
fn has_card_number_matches_python() {
    for c in vectors()["has_card_number"].as_array().unwrap() {
        let t = s(&c["text"]);
        assert_eq!(
            has_card_number(t),
            c["out"].as_bool().unwrap(),
            "text={t:?}"
        );
    }
}

#[test]
fn title_terms_matches_python() {
    for c in vectors()["title_terms"].as_array().unwrap() {
        let t = s(&c["title"]);
        let want: Vec<String> = c["out"]
            .as_array()
            .unwrap()
            .iter()
            .map(|x| s(x).to_string())
            .collect();
        assert_eq!(seiton_core::evidence::title_terms(t), want, "title={t:?}");
    }
}

#[test]
fn name_evidence_matches_python() {
    for c in vectors()["name_evidence"].as_array().unwrap() {
        let (t, x) = (s(&c["title"]), s(&c["text"]));
        let d = c["date"].as_str();
        assert_eq!(
            seiton_core::evidence::name_evidence(t, d, x),
            c["out"],
            "title={t:?} date={d:?} text={x:?}"
        );
    }
}

#[test]
fn extract_read_matches_python() {
    use base64::Engine;
    let dir = tempfile::tempdir().unwrap();
    for (k, c) in vectors()["extract_read"]
        .as_array()
        .unwrap()
        .iter()
        .enumerate()
    {
        let ext = s(&c["ext"]);
        let data = base64::engine::general_purpose::STANDARD
            .decode(s(&c["base64"]))
            .unwrap();
        let p = dir.path().join(format!("f{k}{ext}"));
        fs::write(&p, data).unwrap();
        let limit = c["limit"].as_u64().unwrap() as usize;
        let (text, info) = seiton_core::extract::read(&p, ext, limit);
        assert_eq!(text, s(&c["text"]), "case {k} ext={ext}");
        assert_eq!(info, c["content"], "case {k} ext={ext}");
    }
}

#[test]
fn category_matches_python() {
    for c in vectors()["category"].as_array().unwrap() {
        let e = s(&c["ext"]);
        assert_eq!(category_of_ext(e).as_str(), s(&c["category"]), "ext={e:?}");
    }
}
