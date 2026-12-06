//! apply / undo の適合テスト（`tests/golden/apply/vectors.json`＝Python 版の動き）。
//! 動かすのは一時フォルダの中だけ。

use std::collections::BTreeMap;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use base64::Engine;
use seiton_core::apply::{apply_plan, plan_moves, undo, validate_plan, Move};
use seiton_core::Config;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

fn vectors() -> Value {
    let p = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../tests/golden/apply/vectors.json");
    serde_json::from_str(&fs::read_to_string(p).unwrap()).unwrap()
}

fn case(name: &str) -> Value {
    let p = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../tests/golden/cases")
        .join(format!("{name}.json"));
    serde_json::from_str(&fs::read_to_string(p).unwrap()).unwrap()
}

fn set_mtime(p: &Path, secs: u64) {
    fs::File::options()
        .write(true)
        .open(p)
        .unwrap()
        .set_modified(UNIX_EPOCH + Duration::from_secs(secs))
        .unwrap();
}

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
        set_mtime(&p, f["mtime"].as_u64().unwrap());
    }
}

fn rel(root: &Path, p: &Path) -> String {
    p.strip_prefix(root)
        .unwrap_or_else(|_| panic!("{:?} は {:?} の外", p, root))
        .to_string_lossy()
        .replace('\\', "/")
}

fn tree(root: &Path) -> Value {
    fn walk(dir: &Path, root: &Path, files: &mut BTreeMap<String, String>, dirs: &mut Vec<String>) {
        for e in fs::read_dir(dir).unwrap() {
            let p = e.unwrap().path();
            if p.is_dir() {
                dirs.push(rel(root, &p));
                walk(&p, root, files, dirs);
            } else {
                let h = Sha256::digest(fs::read(&p).unwrap());
                files.insert(
                    rel(root, &p),
                    h.iter().map(|b| format!("{b:02x}")).collect(),
                );
            }
        }
    }
    let (mut files, mut dirs) = (BTreeMap::new(), Vec::new());
    walk(root, root, &mut files, &mut dirs);
    dirs.sort();
    json!({"dirs": dirs, "files": files})
}

fn moves_value(root: &Path, moves: &[Move]) -> Value {
    Value::Array(
        moves
            .iter()
            .map(|m| json!({"kind": m.kind, "src": rel(root, &m.src), "dst": rel(root, &m.dst), "size": m.size}))
            .collect(),
    )
}

fn skipped_value(s: &[seiton_core::apply::Skipped]) -> Value {
    Value::Array(
        s.iter()
            .map(|s| json!({"path": s.path, "reason": s.reason}))
            .collect(),
    )
}

fn now() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_secs_f64()
}

fn file_ops(root: &Path, ops: &[Value]) {
    for op in ops {
        let p = root.join(op["path"].as_str().unwrap());
        match op["op"].as_str().unwrap() {
            "write" => {
                fs::create_dir_all(p.parent().unwrap()).unwrap();
                fs::write(&p, op["text"].as_str().unwrap()).unwrap();
                set_mtime(&p, op["mtime"].as_u64().unwrap());
            }
            "delete" => fs::remove_file(&p).unwrap(),
            "touch_now" => {
                fs::File::options()
                    .write(true)
                    .open(&p)
                    .unwrap()
                    .set_modified(SystemTime::now())
                    .unwrap();
            }
            o => panic!("{o}"),
        }
    }
}

fn undo_ops(root: &Path, ops: &[Value], moves: &[Move]) {
    for op in ops {
        let path = op["path"].as_str().unwrap();
        let moved = || {
            moves
                .iter()
                .find(|m| rel(root, &m.src) == path)
                .unwrap()
                .dst
                .clone()
        };
        match op["op"].as_str().unwrap() {
            "occupy" => {
                let p = root.join(path);
                fs::create_dir_all(p.parent().unwrap()).unwrap();
                fs::write(p, b"someone else").unwrap();
            }
            "modify_moved" => {
                let mut f = fs::OpenOptions::new().append(true).open(moved()).unwrap();
                f.write_all(b" edited").unwrap();
            }
            "delete_moved" => fs::remove_file(moved()).unwrap(),
            o => panic!("{o}"),
        }
    }
}

#[test]
fn scenarios_match_python() {
    let v = vectors();
    let mut ran = 0;
    for s in v["scenarios"].as_array().unwrap() {
        let name = s["name"].as_str().unwrap();
        let lang = s["language"].as_str().unwrap();
        let cfg = Config::load(lang, None).unwrap();
        let work = tempfile::tempdir().unwrap();
        let root: PathBuf = work.path().join(s["root_name"].as_str().unwrap());
        fs::create_dir_all(&root).unwrap();
        materialize(&case(s["case"].as_str().unwrap()), &root);
        file_ops(&root, s["file_ops"].as_array().unwrap());
        assert_eq!(tree(&root), s["tree_before"], "{name}: 準備した木");

        let mut plan = s["plan"].clone();
        plan["root"] = json!(root.to_string_lossy());
        let (moves, skipped) = plan_moves(&plan, &cfg, now()).unwrap();
        assert_eq!(
            moves_value(&root, &moves),
            s["dry"]["moves"],
            "{name}: dry-run の一覧"
        );
        assert_eq!(
            skipped_value(&skipped),
            s["dry"]["skipped"],
            "{name}: 見送り"
        );

        let logs = tempfile::tempdir().unwrap();
        let execute = s["execute"].as_bool().unwrap();
        let res = apply_plan(&plan, &cfg, execute, logs.path(), now()).unwrap();
        let a = &s["apply"];
        assert_eq!(res.executed, a["executed"], "{name}");
        assert_eq!(
            (res.moved, res.failed),
            (a["moved"].as_u64().unwrap(), a["failed"].as_u64().unwrap()),
            "{name}: 件数"
        );
        assert_eq!(skipped_value(&res.skipped), a["skipped"], "{name}");
        assert_eq!(moves_value(&root, &res.moves), a["moves"], "{name}: 移動");
        assert_eq!(res.log.is_some(), a["has_log"].as_bool().unwrap(), "{name}");
        if !execute {
            assert_eq!(
                tree(&root),
                s["tree_before"],
                "{name}: dry-run は何も動かさない"
            );
            ran += 1;
            continue;
        }
        let log = res.log.clone().unwrap();
        let raw = fs::read(&log).unwrap();
        assert_eq!(
            raw.starts_with(&[0xef, 0xbb, 0xbf]),
            s["log_bom"].as_bool().unwrap(),
            "{name}"
        );
        assert_eq!(
            raw.windows(2).any(|w| w == b"\r\n"),
            s["log_crlf"].as_bool().unwrap(),
            "{name}"
        );
        let text = String::from_utf8(raw).unwrap();
        let table = seiton_core::apply::csv_parse(&text);
        assert_eq!(json!(table[0]), s["log_header"], "{name}");
        let rows: Vec<Value> = table[1..]
            .iter()
            .map(|f| {
                json!([
                    f[0],
                    rel(&root, Path::new(&f[1])),
                    rel(&root, Path::new(&f[2])),
                    f[3],
                    f[4],
                    f[5]
                ])
            })
            .collect();
        assert_eq!(Value::Array(rows), s["log_rows"], "{name}: ログ");
        assert_eq!(tree(&root), s["tree_after"], "{name}: 実行後の木");

        undo_ops(&root, s["undo_ops"].as_array().unwrap(), &res.moves);
        let u = undo(&log, lang).unwrap();
        assert_eq!(
            u.restored,
            s["undo"]["restored"].as_u64().unwrap(),
            "{name}: undo"
        );
        let want: Vec<Value> = s["undo"]["skipped"].as_array().unwrap().clone();
        let got: Vec<Value> = u
            .skipped
            .iter()
            .map(|k| json!({"path": rel(&root, Path::new(&k.path)), "reason": k.reason}))
            .collect();
        assert_eq!(got, want, "{name}: undo の見送り");
        assert_eq!(tree(&root), s["tree_after_undo"], "{name}: undo 後の木");
        ran += 1;
    }
    assert!(ran >= 10);
}

#[test]
fn validate_matches_python() {
    for c in vectors()["validate"].as_array().unwrap() {
        let r = validate_plan(&c["plan"], c["lang"].as_str().unwrap());
        match (&r, c["out"].get("error")) {
            (Ok(()), None) => {}
            (Err(e), Some(m)) => assert_eq!(e.to_string(), m.as_str().unwrap(), "{}", c["title"]),
            other => panic!("{}: {other:?}", c["title"]),
        }
    }
}
