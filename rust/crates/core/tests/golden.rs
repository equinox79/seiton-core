//! 固定の正解データ（`tests/golden/cases/*.json`、Python 版の mock の計画）との適合テスト。
//! 手順は `tests/golden/README.md`。

use std::cell::Cell;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, UNIX_EPOCH};

use base64::Engine;
use seiton_core::engine::Mock;
use seiton_core::plan::{plan_folder_ctl, Control, Options, Progress};
use seiton_core::{Config, Plan};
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

/// 本命：Rust 版の計画（Mock）が、Python 版の計画（expected）と一致する。
/// 対象フォルダの名前は Python 版の golden と同じ `target`（フォルダ名でプロファイルが決まるため）。
#[test]
fn plan_matches_golden() {
    for (name, case) in load_cases() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().join(
            case.get("root_name")
                .and_then(Value::as_str)
                .unwrap_or("target"),
        );
        fs::create_dir_all(&root).unwrap();
        materialize(&case, &root);
        let opts = Options {
            language: case["language"].as_str().unwrap().to_string(),
            ..Default::default()
        };
        let dir = root;
        // Python 版と同じく、cancel_after 件を判定したら中断する。進捗の通知は記録して、順序も照合する。
        let cfg = Config::load(&opts.language, None).unwrap();
        let after = case.get("cancel_after").and_then(Value::as_u64);
        let seen = Cell::new(0usize);
        let mut progress: Vec<Value> = Vec::new();
        let mut on_progress = |p: &Progress| {
            seen.set(p.done);
            progress.push(serde_json::json!([p.done, p.total, p.current]));
        };
        let cancel = || after.is_some_and(|n| seen.get() as u64 >= n);
        let plan = plan_folder_ctl(
            &dir,
            &opts,
            &cfg,
            &Mock { cfg: &cfg },
            "mock",
            "mock",
            &mut Control {
                on_progress: Some(&mut on_progress),
                cancel: Some(&cancel),
            },
        )
        .unwrap_or_else(|e| panic!("{name}: {e}"));
        let mut got = serde_json::to_value(&plan).unwrap();
        for v in VOLATILE {
            got.as_object_mut().unwrap().remove(v);
        }
        diff(&name, &got, &case["expected"]);
        assert_eq!(
            Value::Array(progress),
            case["progress"],
            "{name}: 進捗の通知"
        );
    }
}

/// 違うところだけを見せる（計画は長いので、assert_eq! の全文出力は読めない）。
fn diff(name: &str, got: &Value, want: &Value) {
    let mut bad = Vec::new();
    for (k, w) in want.as_object().unwrap() {
        if k != "entries" && got.get(k) != Some(w) {
            bad.push(format!("{k}: got {:?} want {w}", got.get(k)));
        }
    }
    let by_path = |v: &Value| -> Vec<(String, Value)> {
        v["entries"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| (e["path"].as_str().unwrap().to_string(), e.clone()))
            .collect()
    };
    let (g, w) = (by_path(got), by_path(want));
    for (p, we) in &w {
        match g.iter().find(|(gp, _)| gp == p) {
            None => bad.push(format!("{p}: Rust 版に無い")),
            Some((_, ge)) if ge != we => {
                for (k, wv) in we.as_object().unwrap() {
                    if ge.get(k) != Some(wv) {
                        bad.push(format!("{p}: {k}: got {} want {wv}", ge[k]));
                    }
                }
            }
            _ => {}
        }
    }
    for (p, _) in &g {
        if !w.iter().any(|(wp, _)| wp == p) {
            bad.push(format!("{p}: Python 版に無い"));
        }
    }
    let order_g: Vec<&String> = g.iter().map(|(p, _)| p).collect();
    let order_w: Vec<&String> = w.iter().map(|(p, _)| p).collect();
    if bad.is_empty() && order_g != order_w {
        bad.push("エントリの並びが違う".to_string());
    }
    assert!(bad.is_empty(), "{name}:\n{}", bad.join("\n"));
}
