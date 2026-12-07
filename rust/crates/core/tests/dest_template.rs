//! 移動先フォルダの形（`apply.dest_template` / `profiles.<名前>.dest_template`）。Python 版 `tests/test_dest_template.py` と同じ確かめ方。

use std::fs;
use std::time::{Duration, SystemTime};

use seiton_core::engine::Mock;
use seiton_core::plan::{dest_template, plan_folder_with, Options};
use seiton_core::Config;
use serde_json::json;

fn folder() -> tempfile::TempDir {
    let dir = tempfile::tempdir().unwrap();
    let old = SystemTime::now() - Duration::from_secs(40 * 86400);
    for (rel, text) in [
        ("請求書_2024.txt", "請求書 2024年3月1日 保険料"),
        ("sub/note.txt", "メモ"),
    ] {
        let p = dir.path().join(rel);
        fs::create_dir_all(p.parent().unwrap()).unwrap();
        fs::write(&p, text).unwrap();
        fs::File::options()
            .write(true)
            .open(&p)
            .unwrap()
            .set_modified(old)
            .unwrap();
    }
    dir
}

fn plan(local: serde_json::Value) -> seiton_core::Result<seiton_core::Plan> {
    let dir = folder();
    let cfg = Config::load("ja", Some(&local))?;
    let o = Options {
        language: "ja".into(),
        ..Default::default()
    };
    plan_folder_with(dir.path(), &o, &cfg, &Mock { cfg: &cfg }, "mock", "mock")
}

#[test]
fn default_template_is_not_written() {
    let p = plan(json!({})).unwrap();
    assert!(p.dest_template.is_none());
    let e = p
        .entries
        .iter()
        .find(|e| e.path == "請求書_2024.txt")
        .unwrap();
    assert_eq!(
        e.dest_dir,
        format!(
            "{}/{}",
            e.year.as_deref().unwrap(),
            e.theme.as_deref().unwrap()
        )
    );
}

#[test]
fn custom_and_profile_templates() {
    let p = plan(json!({"apply": {"dest_template": "{theme}/{year}"}})).unwrap();
    assert_eq!(p.dest_template.as_deref(), Some("{theme}/{year}"));
    let e = p
        .entries
        .iter()
        .find(|e| e.path == "請求書_2024.txt")
        .unwrap();
    let (y, t) = (e.year.clone().unwrap(), e.theme.clone().unwrap());
    assert_eq!(e.dest_dir, format!("{t}/{y}"));
    let s = p.entries.iter().find(|e| e.path == "sub/note.txt").unwrap();
    assert_eq!(
        s.dest_dir,
        format!(
            "{}/{}/sub",
            s.theme.as_deref().unwrap(),
            s.year.as_deref().unwrap()
        )
    );

    let p = plan(json!({"apply": {"dest_template": "{year}"},
                        "profiles": {"default": {"dest_template": "{category}/{year}"}}}))
    .unwrap();
    let e = p
        .entries
        .iter()
        .find(|e| e.path == "請求書_2024.txt")
        .unwrap();
    assert_eq!(e.dest_dir, format!("text/{}", e.year.as_deref().unwrap()));
}

#[test]
fn bad_templates_are_config_errors() {
    for bad in [
        "../{year}",
        "/{year}",
        "{year}/../x",
        "{month}",
        "C:/{year}",
        "a\\b",
        "{year",
        "/",
        "{year}}",
    ] {
        let cfg = Config::load("ja", Some(&json!({"apply": {"dest_template": bad}}))).unwrap();
        assert!(dest_template(&cfg, "default").is_err(), "{bad}");
        assert!(
            plan(json!({"apply": {"dest_template": bad}})).is_err(),
            "{bad}"
        );
    }
    let cfg = Config::load("ja", None).unwrap();
    assert_eq!(dest_template(&cfg, "default").unwrap(), "{year}/{theme}");
}
