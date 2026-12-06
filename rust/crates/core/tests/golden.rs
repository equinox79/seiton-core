//! 固定の正解データ（`tests/golden/cases/*.json`、Python 版の mock の計画）との適合テスト。
//! 手順は `tests/golden/README.md`。

use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, UNIX_EPOCH};

use base64::Engine;
use seiton_core::plan::{plan_folder, Options};
use seiton_core::Plan;
use serde_json::Value;

/// 実行のたびに変わる・実装ごとに違ってよい項目（`tests/golden/util.py` の `VOLATILE` と同じ）。
const VOLATILE: [&str; 4] = ["generated_at", "seconds", "root", "prompt_version"];

fn cases_dir() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../tests/golden/cases")
}

fn load_cases() -> Vec<(String, Value)> {
    let mut out = Vec::new();
    for e in fs::read_dir(cases_dir()).expect("tests/golden/cases が見つかりません") {
        let p = e.unwrap().path();
        if p.extension().is_some_and(|x| x == "json") {
            let v: Value = serde_json::from_str(&fs::read_to_string(&p).unwrap()).unwrap();
            out.push((p.file_name().unwrap().to_string_lossy().into_owned(), v));
        }
    }
    out.sort_by(|a, b| a.0.cmp(&b.0));
    assert!(!out.is_empty(), "golden のケースがありません");
    out
}

/// case の入力（files と dirs）を root の下に作る。
fn materialize(case: &Value, root: &Path) {
    for d in case["dirs"].as_array().unwrap() {
        fs::create_dir_all(root.join(d.as_str().unwrap())).unwrap();
    }
    for f in case["files"].as_array().unwrap() {
        let p = root.join(f["path"].as_str().unwrap());
        fs::create_dir_all(p.parent().unwrap()).unwrap();
        let data = match f.get("base64") {
            Some(b) => base64::engine::general_purpose::STANDARD
                .decode(b.as_str().unwrap())
                .unwrap(),
            None => f["text"].as_str().unwrap().as_bytes().to_vec(),
        };
        fs::write(&p, data).unwrap();
        let mtime = UNIX_EPOCH + Duration::from_secs(f["mtime"].as_u64().unwrap());
        fs::File::options()
            .write(true)
            .open(&p)
            .unwrap()
            .set_modified(mtime)
            .unwrap();
    }
}

#[test]
fn expected_plans_fit_the_plan_type_and_round_trip() {
    for (name, case) in load_cases() {
        let expected = &case["expected"];
        let plan: Plan =
            serde_json::from_value(expected.clone()).unwrap_or_else(|e| panic!("{name}: {e}"));
        assert_eq!(
            &serde_json::to_value(&plan).unwrap(),
            expected,
            "{name}: 読んで書き戻すと変わる"
        );
        assert_eq!(
            plan.summary.total as usize,
            plan.entries.len(),
            "{name}: summary.total と件数"
        );
        for v in VOLATILE {
            assert!(
                expected.get(v).is_none(),
                "{name}: expected に {v} が残っている"
            );
        }
    }
}

#[test]
fn inputs_can_be_materialized() {
    for (name, case) in load_cases() {
        let dir = tempfile::tempdir().unwrap();
        materialize(&case, dir.path());
        for f in case["files"].as_array().unwrap() {
            let p = dir.path().join(f["path"].as_str().unwrap());
            let t = fs::metadata(&p)
                .unwrap()
                .modified()
                .unwrap()
                .duration_since(UNIX_EPOCH)
                .unwrap();
            assert_eq!(
                t.as_secs(),
                f["mtime"].as_u64().unwrap(),
                "{name}: {} の更新時刻",
                f["path"]
            );
        }
    }
}

/// 本命：Rust 版の計画が expected と一致する。**まだ未実装なので無視している**。
/// 進み具合は `cargo test -- --ignored` で見る（実装できたら `#[ignore]` を外す）。
#[test]
#[ignore = "plan_folder は未実装（issue #29）"]
fn plan_matches_golden() {
    for (name, case) in load_cases() {
        let dir = tempfile::tempdir().unwrap();
        materialize(&case, dir.path());
        let opts = Options {
            language: case["language"].as_str().unwrap().to_string(),
        };
        let plan = plan_folder(dir.path(), &opts).unwrap_or_else(|e| panic!("{name}: {e}"));
        let mut got = serde_json::to_value(&plan).unwrap();
        for v in VOLATILE {
            got.as_object_mut().unwrap().remove(v);
        }
        assert_eq!(got, case["expected"], "{name}");
    }
}
