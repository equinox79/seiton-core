//! Apple Intelligence（`type: "apple"`、#31）。補助コマンド `seiton-fm` を差し替えて、送る内容・受け取り方・
//! macOS 以外での拒否を確かめる（CI では実機の推論はできない）。

use std::cell::RefCell;

use seiton_core::config::merge;
use seiton_core::llm::{
    make_client, make_client_on, run_command, LlmError, Transport, APPLE_HELPER, APPLE_PROTOCOL,
};
use seiton_core::messages::msg;
use seiton_core::Config;
use serde_json::{json, Value};

/// 補助コマンドの代わり。起動の記録（プログラム・引数・標準入力）を残し、決めた答えを返す。
struct Helper {
    answer: Result<Value, LlmError>,
    calls: RefCell<Vec<(String, Vec<String>, Value)>>,
}

impl Helper {
    /// 通信は `'static` で渡すので、テストの間は持ち続ける。
    fn new(answer: Result<Value, LlmError>) -> &'static Helper {
        Box::leak(Box::new(Helper {
            answer,
            calls: RefCell::new(vec![]),
        }))
    }
}

impl Transport for &Helper {
    fn post_json(
        &self,
        url: &str,
        _: &Value,
        _: &[(String, String)],
        _: f64,
        _: &[String],
    ) -> Result<Value, LlmError> {
        panic!("apple は HTTP を使わない: {url}")
    }

    fn get_json(&self, url: &str, _: &[(String, String)], _: f64) -> Result<Value, LlmError> {
        panic!("apple は HTTP を使わない: {url}")
    }

    fn run_command(
        &self,
        program: &str,
        args: &[&str],
        input: &Value,
        _: f64,
    ) -> Result<Value, LlmError> {
        self.calls.borrow_mut().push((
            program.to_string(),
            args.iter().map(|s| s.to_string()).collect(),
            input.clone(),
        ));
        self.answer.clone()
    }
}

fn cfg(lang: &str, provider: Value) -> Config {
    let base = Config::bundled(lang).unwrap();
    Config::from_value(merge(
        &base.value,
        &json!({"providers": {"apple": provider}}),
    ))
    .unwrap()
}

fn no_env(_: &str) -> Option<String> {
    None
}

#[test]
fn apple_is_refused_outside_macos_with_a_reason() {
    for lang in ["ja", "en"] {
        let c = cfg(lang, json!({"type": "apple"}));
        let h = Helper::new(Ok(json!({})));
        let err = make_client_on("windows", &c, "apple", &no_env, Box::new(h), None)
            .err()
            .expect("macOS 以外では作れない");
        assert_eq!(
            err.0,
            msg(lang, "llm.apple_not_macos", &[("name", "apple")])
        );
        assert!(h.calls.borrow().is_empty(), "補助コマンドを起動しない");
    }
    if std::env::consts::OS != "macos" {
        let c = cfg("ja", json!({"type": "apple"}));
        let h = Helper::new(Ok(json!({})));
        assert!(make_client(&c, "apple", &no_env, Box::new(h), None).is_err());
    }
}

#[test]
fn apple_is_local_text_only_and_sends_the_prompt_to_the_helper() {
    let c = cfg("ja", json!({"type": "apple", "allow_images": true}));
    let answer = json!({"theme": "仕事・学習", "doc_date": "2024-05-01", "title": "議事録",
                        "kind": "文書", "is_sensitive": false, "confidence": 0.8});
    let h = Helper::new(Ok(json!({"content": answer.to_string()})));
    let client = make_client_on("macos", &c, "apple", &no_env, Box::new(h), None).unwrap();
    assert_eq!(client.model, "default");
    assert_eq!(client.label(), "apple_default");
    assert!(!client.is_cloud, "オンデバイスなのでクラウド扱いにしない");
    assert!(!client.allow_images, "画像は渡さない（設定で true でも）");
    assert!(!client.public_prompts);
    assert_eq!(client.command, APPLE_HELPER);
    assert_eq!(client.capabilities().structured_output, "json_schema");

    let out = client
        .classify(
            "scan_001.pdf",
            "2024-05-02",
            "PDF",
            "議事録 2024年5月1日",
            Some("AAAA"),
        )
        .unwrap();
    assert_eq!(out["theme"], "仕事・学習");
    assert_eq!(out["title"], "議事録");
    assert_eq!(out["_json_ok"], true);

    let calls = h.calls.borrow();
    assert_eq!(calls.len(), 1);
    let (prog, args, req) = &calls[0];
    assert_eq!(prog, APPLE_HELPER);
    assert!(args.is_empty());
    assert_eq!(req["version"], APPLE_PROTOCOL);
    assert_eq!(req["instructions"], client.prompts.system.as_str());
    let shots = req["shots"].as_array().unwrap();
    assert_eq!(shots.len(), client.prompts.shots.len());
    let pairs = client.shot_pairs();
    assert_eq!(shots[0]["user"], pairs[0].0.as_str());
    assert_eq!(shots[0]["assistant"], pairs[0].1.as_str());
    let prompt = req["prompt"].as_str().unwrap();
    assert!(prompt.contains("scan_001.pdf") && prompt.contains("議事録 2024年5月1日"));
    assert_eq!(req["temperature"], json!(0));
    let schema = &req["schema"];
    assert_eq!(schema["type"], "object");
    assert!(schema.get("additionalProperties").is_none());
    assert!(schema["properties"]["theme"]["enum"]
        .as_array()
        .unwrap()
        .contains(&json!("仕事・学習")));
    assert!(
        req.get("image").is_none() && !req.to_string().contains("AAAA"),
        "画像は送らない"
    );
}

#[test]
fn apple_command_can_be_set_and_unknown_themes_fall_back() {
    let c = cfg(
        "en",
        json!({"type": "apple", "command": "/opt/seiton/seiton-fm"}),
    );
    let h = Helper::new(Ok(json!({"content": "noise {\"theme\": \"???\"} noise"})));
    let client = make_client_on("macos", &c, "apple", &no_env, Box::new(h), None).unwrap();
    let out = client
        .classify("a.txt", "2024-01-01", "text", "hello", None)
        .unwrap();
    assert_eq!(out["theme"], c.roles.other.as_str());
    assert_eq!(out["_json_ok"], true);
    assert_eq!(h.calls.borrow()[0].0, "/opt/seiton/seiton-fm");
}

#[test]
fn apple_errors_become_llm_errors() {
    let c = cfg("ja", json!({"type": "apple"}));
    let unavailable =
        json!({"error": {"code": "unavailable", "message": "appleIntelligenceNotEnabled"}});
    let h = Helper::new(Ok(unavailable));
    let client = make_client_on("macos", &c, "apple", &no_env, Box::new(h), None).unwrap();
    let e = client
        .classify("a.txt", "2024-01-01", "text", "x", None)
        .unwrap_err();
    assert_eq!(
        e,
        LlmError::Transport(msg(
            "ja",
            "llm.apple_unavailable",
            &[("reason", "appleIntelligenceNotEnabled")]
        ))
    );

    let h = Helper::new(Ok(
        json!({"error": {"code": "generation", "message": "exceededContextWindowSize"}}),
    ));
    let client = make_client_on("macos", &c, "apple", &no_env, Box::new(h), None).unwrap();
    let e = client
        .classify("a.txt", "2024-01-01", "text", "x", None)
        .unwrap_err();
    assert_eq!(e, LlmError::Transport("exceededContextWindowSize".into()));

    let h = Helper::new(Err(LlmError::Transport("not found".into())));
    let client = make_client_on("macos", &c, "apple", &no_env, Box::new(h), None).unwrap();
    let e = client
        .classify("a.txt", "2024-01-01", "text", "x", None)
        .unwrap_err();
    assert_eq!(
        e,
        LlmError::Transport(msg(
            "ja",
            "llm.helper_failed",
            &[("command", APPLE_HELPER), ("err", "not found")]
        ))
    );
}

#[test]
fn apple_health_asks_the_helper() {
    let c = cfg("ja", json!({"type": "apple"}));
    let h = Helper::new(Ok(json!({"available": true})));
    let client = make_client_on("macos", &c, "apple", &no_env, Box::new(h), None).unwrap();
    assert_eq!(client.health(5.0), (true, String::new()));
    assert_eq!(h.calls.borrow()[0].1, vec!["--check".to_string()]);

    let h = Helper::new(Ok(json!({"available": false, "reason": "modelNotReady"})));
    let client = make_client_on("macos", &c, "apple", &no_env, Box::new(h), None).unwrap();
    assert_eq!(
        client.health(5.0),
        (
            false,
            msg(
                "ja",
                "llm.apple_unavailable",
                &[("reason", "modelNotReady")]
            )
        )
    );
}

// ---------- 本物のプロセス起動（run_command） ----------

fn echo() -> (&'static str, Vec<&'static str>) {
    if cfg!(windows) {
        ("cmd", vec!["/C", "more"])
    } else {
        ("cat", vec![])
    }
}

#[test]
fn run_command_passes_json_through_stdin_and_stdout() {
    let (prog, args) = echo();
    let input = json!({"prompt": "議事録", "n": 1});
    assert_eq!(run_command(prog, &args, &input, 30.0).unwrap(), input);
}

#[test]
fn run_command_reports_exit_codes_missing_programs_and_timeouts() {
    let (prog, args) = if cfg!(windows) {
        ("cmd", vec!["/C", "echo boom 1>&2 & exit 3"])
    } else {
        ("sh", vec!["-c", "echo boom >&2; exit 3"])
    };
    match run_command(prog, &args, &json!({}), 30.0) {
        Err(LlmError::Transport(m)) => assert!(m.contains('3') && m.contains("boom"), "{m}"),
        other => panic!("{other:?}"),
    }
    assert!(matches!(
        run_command("seiton-no-such-helper", &[], &json!({}), 5.0),
        Err(LlmError::Transport(_))
    ));
    let (prog, args) = if cfg!(windows) {
        ("ping", vec!["-n", "10", "127.0.0.1"])
    } else {
        ("sleep", vec!["10"])
    };
    let t0 = std::time::Instant::now();
    assert_eq!(
        run_command(prog, &args, &json!({}), 0.5),
        Err(LlmError::Transport("timed out".into()))
    );
    assert!(t0.elapsed().as_secs_f64() < 5.0);
}
