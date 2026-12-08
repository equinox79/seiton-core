//! LLM プロバイダ層が、Python 版（`dlorg/llm.py`）と同じ要求を送り、同じ結果を返す。
//! 正解は `tests/golden/llm/vectors.json`（`tests/golden/gen_llm.py` が作る）。通信は差し替えて、実在のサーバーには出ない。

use std::cell::RefCell;
use std::collections::HashMap;
use std::fs;
use std::path::Path;

use seiton_core::config::merge;
use seiton_core::llm::{
    host_of, is_loopback, make_client, parse_judgement, prompt_version, py_dumps, schema,
    user_message, user_rules, LlmError, Prompts, Transport,
};
use seiton_core::messages::msg;
use seiton_core::Config;
use serde_json::{json, Map, Value};

fn vectors() -> Value {
    let p = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../tests/golden/llm/vectors.json");
    serde_json::from_str(&fs::read_to_string(p).unwrap()).unwrap()
}

fn s(v: &Value) -> &str {
    v.as_str().unwrap()
}

/// 台本どおりに答え、送られた要求を記録する通信。
struct Fake {
    script: RefCell<Vec<Value>>,
    sent: RefCell<Vec<Value>>,
}

impl Fake {
    fn new(script: &Value) -> Fake {
        Fake {
            script: RefCell::new(script.as_array().unwrap().clone()),
            sent: RefCell::new(vec![]),
        }
    }
}

impl Transport for &Fake {
    fn post_json(
        &self,
        url: &str,
        body: &Value,
        headers: &[(String, String)],
        _timeout: f64,
        _secrets: &[String],
    ) -> Result<Value, LlmError> {
        let h: Map<String, Value> = headers
            .iter()
            .map(|(k, v)| (k.clone(), Value::String(v.clone())))
            .collect();
        self.sent
            .borrow_mut()
            .push(json!({"url": url, "headers": h, "body": body}));
        assert!(
            !self.script.borrow().is_empty(),
            "台本より多く送った: {url}"
        );
        let step = self.script.borrow_mut().remove(0);
        if let Some(code) = step.get("http_error") {
            return Err(LlmError::Http {
                code: code.as_u64().unwrap() as u16,
                body: step["body"].as_str().unwrap_or("").to_string(),
            });
        }
        Ok(step["ok"].clone())
    }

    fn get_json(&self, _: &str, _: &[(String, String)], _: f64) -> Result<Value, LlmError> {
        Err(LlmError::Transport("no GET in this test".into()))
    }
}

/// 毎回同じ長い部分（システムプロンプトと few-shot）を、記録の形（`gen_llm._slim`）にする。
fn slim(body: &Value) -> Value {
    let mut b = body.clone();
    let msgs = b["messages"].as_array().unwrap().clone();
    if b["system"].is_string() {
        b["system"] = json!("<SYSTEM>");
        b["messages"] = json!([{"<SHOTS>": msgs.len() - 1}, msgs.last().unwrap()]);
    } else {
        assert_eq!(msgs[0]["role"], "system");
        b["messages"] = json!([
            {"role": "system", "content": "<SYSTEM>"},
            {"<SHOTS>": msgs.len() - 2},
            msgs.last().unwrap()
        ]);
    }
    b
}

fn config(lang: &str, v: &Value, patch: &Value) -> Config {
    // gen_llm の `_config` と同じ重ね方：providers 以外は上書き、providers は後から深く重ねる。
    let mut local = json!({"providers": v["providers"]});
    if let Some(o) = patch.as_object() {
        for (k, val) in o.iter().filter(|(k, _)| *k != "providers") {
            local[k] = val.clone();
        }
    }
    let cfg = Config::load(lang, Some(&local)).unwrap();
    match patch.get("providers") {
        Some(p) => Config::from_value(merge(&cfg.value, &json!({"providers": p}))).unwrap(),
        None => cfg,
    }
}

fn env_of(v: &Value, unset: &[String]) -> HashMap<String, String> {
    v["env"]
        .as_object()
        .unwrap()
        .iter()
        .filter(|(k, _)| !unset.contains(k))
        .map(|(k, x)| (k.clone(), s(x).to_string()))
        .collect()
}

#[test]
fn requests_and_results_match_python() {
    let v = vectors();
    let mut n = 0;
    for case in v["requests"].as_array().unwrap() {
        let lang = s(&case["lang"]);
        let cfg = config(lang, &v, &case["patch"]);
        let env = env_of(&v, &[]);
        // ケースごとにクライアントを 1 つ作り、問い合わせを順に流す（OpenAI 互換の「落とした形式」を引き継ぐ）。
        let calls = case["calls"].as_array().unwrap();
        n += calls.len();
        let faked: Vec<Fake> = calls.iter().map(|c| Fake::new(&c["script"])).collect();
        let shared = SharedTransport::new(faked);
        let client = make_client(
            &cfg,
            s(&case["spec"]),
            &|k| env.get(k).cloned(),
            Box::new(shared.clone()),
            None,
        )
        .unwrap_or_else(|e| panic!("{}: {e}", case["spec"]));
        client.consented.set(true);
        for (i, call) in calls.iter().enumerate() {
            shared.select(i);
            let a = call["args"].as_array().unwrap();
            let got = client.classify(s(&a[0]), s(&a[1]), s(&a[2]), s(&a[3]), a[4].as_str());
            let mut got = got.unwrap_or_else(|e| panic!("{lang} {}: {e}", case["spec"]));
            got.remove("_sec");
            let label = format!("{lang} {} call {i}", case["spec"]);
            assert_eq!(Value::Object(got), call["result"], "{label}: 結果");
            let sent: Vec<Value> = shared
                .sent(i)
                .into_iter()
                .map(|mut r| {
                    r["body"] = slim(&r["body"]);
                    r
                })
                .collect();
            assert_eq!(Value::Array(sent), call["requests"], "{label}: 送った要求");
        }
    }
    assert!(n >= 30, "ケースが少ない: {n}");
}

/// 問い合わせごとに台本を切り替える通信（1 つのクライアントに渡すため）。
#[derive(Clone)]
struct SharedTransport(std::rc::Rc<SharedInner>);
struct SharedInner {
    fakes: Vec<Fake>,
    cur: RefCell<usize>,
}

impl SharedTransport {
    fn new(fakes: Vec<Fake>) -> Self {
        SharedTransport(std::rc::Rc::new(SharedInner {
            fakes,
            cur: RefCell::new(0),
        }))
    }
    fn select(&self, i: usize) {
        *self.0.cur.borrow_mut() = i;
    }
    fn sent(&self, i: usize) -> Vec<Value> {
        self.0.fakes[i].sent.borrow().clone()
    }
}

impl Transport for SharedTransport {
    fn post_json(
        &self,
        url: &str,
        body: &Value,
        headers: &[(String, String)],
        t: f64,
        secrets: &[String],
    ) -> Result<Value, LlmError> {
        let i = *self.0.cur.borrow();
        (&self.0.fakes[i]).post_json(url, body, headers, t, secrets)
    }
    fn get_json(&self, u: &str, h: &[(String, String)], t: f64) -> Result<Value, LlmError> {
        (&self.0.fakes[0]).get_json(u, h, t)
    }
}

#[test]
fn prompts_match_python() {
    let v = vectors();
    for p in v["prompts"].as_array().unwrap() {
        let lang = s(&p["lang"]);
        if p.get("rules_text").is_some() {
            // 自然言語ルール（#19）を足したシステムプロンプト。
            let base = Config::bundled(lang).unwrap();
            let cfg =
                Config::from_value(merge(&base.value, &json!({"rules_text": p["rules_text"]})))
                    .unwrap();
            let client = make_client(
                &cfg,
                "qwen3.5:4b",
                &|_| None,
                Box::new(Fake::new(&json!([])).into_owned()),
                None,
            )
            .unwrap();
            assert_eq!(client.prompts.system, s(&p["system"]), "{lang}: rules");
            continue;
        }
        let cfg = Config::bundled(lang).unwrap();
        let themes: Vec<String> = cfg.value["themes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|t| s(t).to_string())
            .collect();
        let pr = Prompts::bundled(lang, &themes);
        assert_eq!(pr.system, s(&p["system"]), "{lang}: system");
        let client = make_client(
            &cfg,
            "qwen3.5:4b",
            &|_| None,
            Box::new(Fake::new(&json!([])).into_owned()),
            None,
        )
        .unwrap();
        let pairs: Vec<Value> = client
            .shot_pairs()
            .into_iter()
            .map(|(u, a)| json!([u, a]))
            .collect();
        assert_eq!(Value::Array(pairs), p["shots"], "{lang}: few-shot");
    }
}

impl Fake {
    fn into_owned(self) -> OwnedFake {
        OwnedFake(self)
    }
}
struct OwnedFake(Fake);
impl Transport for OwnedFake {
    fn post_json(
        &self,
        u: &str,
        b: &Value,
        h: &[(String, String)],
        t: f64,
        sec: &[String],
    ) -> Result<Value, LlmError> {
        (&self.0).post_json(u, b, h, t, sec)
    }
    fn get_json(&self, u: &str, h: &[(String, String)], t: f64) -> Result<Value, LlmError> {
        (&self.0).get_json(u, h, t)
    }
}

#[test]
fn parse_judgement_matches_python() {
    for c in vectors()["parse"].as_array().unwrap() {
        let (d, ok) = parse_judgement(&c["raw"]);
        assert_eq!(Value::Object(d), c["dict"], "{}", c["raw"]);
        assert_eq!(ok, c["ok"].as_bool().unwrap(), "{}", c["raw"]);
    }
}

#[test]
fn user_messages_and_schema_match_python() {
    let v = vectors();
    for c in v["messages"].as_array().unwrap() {
        let a = c["args"].as_array().unwrap();
        let got = user_message(
            s(&a[0]),
            s(&a[1]),
            s(&a[2]),
            s(&a[3]),
            a[4].as_bool().unwrap(),
            s(&c["lang"]),
        );
        assert_eq!(got, s(&c["out"]), "{}", c["args"]);
    }
    for c in v["schema"].as_array().unwrap() {
        let themes: Vec<String> = c["themes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|t| s(t).to_string())
            .collect();
        let kinds: Option<Vec<String>> = c["kinds"]
            .as_array()
            .map(|a| a.iter().map(|k| s(k).to_string()).collect());
        let got = schema(
            &themes,
            c["strict"].as_bool().unwrap(),
            kinds.as_deref(),
            s(&c["lang"]),
        );
        assert_eq!(got, c["out"], "schema {}", c["lang"]);
    }
}

#[test]
fn py_dumps_matches_python() {
    for c in vectors()["dumps"].as_array().unwrap() {
        assert_eq!(py_dumps(&c["value"]), s(&c["out"]), "{}", c["value"]);
    }
}

#[test]
fn prompt_version_matches_python() {
    for c in vectors()["prompt_version"].as_array().unwrap() {
        let lang = s(&c["lang"]);
        let base = Config::bundled(lang).unwrap();
        let cfg = if c["rules_text"].is_null() {
            base
        } else {
            Config::from_value(merge(&base.value, &json!({"rules_text": c["rules_text"]}))).unwrap()
        };
        let themes: Vec<String> = cfg.value["themes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|t| s(t).to_string())
            .collect();
        let prompts = Prompts::bundled(lang, &themes).with_rules(user_rules(&cfg), lang);
        let got = prompt_version(&cfg, &prompts);
        assert_eq!(got, s(&c["version"]), "{lang} {}", c["rules_text"]);
    }
}

#[test]
fn resolve_matches_python() {
    let v = vectors();
    for c in v["resolve"].as_array().unwrap() {
        let lang = s(&c["lang"]);
        let cfg = config(lang, &v, &c["patch"]);
        let unset: Vec<String> = c["unset_env"]
            .as_array()
            .unwrap()
            .iter()
            .map(|x| s(x).to_string())
            .collect();
        let env = env_of(&v, &unset);
        let title = s(&c["title"]);
        let got = make_client(
            &cfg,
            s(&c["spec"]),
            &|k| env.get(k).cloned(),
            Box::new(Fake::new(&json!([])).into_owned()),
            None,
        );
        let want = &c["out"];
        match got {
            Err(e) => assert_eq!(e.0, s(&want["error"]), "{title}: エラー文"),
            Ok(cl) => {
                assert!(want.get("error").is_none(), "{title}: エラーのはずが作れた");
                assert_eq!(cl.name, s(&want["name"]), "{title}");
                assert_eq!(cl.model, s(&want["model"]), "{title}");
                assert_eq!(cl.kind.as_str(), s(&want["type"]), "{title}");
                assert_eq!(cl.url, s(&want["url"]), "{title}");
                assert_eq!(
                    cl.is_cloud,
                    want["cloud"].as_bool().unwrap(),
                    "{title}: cloud"
                );
                assert_eq!(cl.label(), s(&want["label"]), "{title}");
                assert_eq!(cl.spec(), s(&want["spec"]), "{title}");
                assert_eq!(
                    cl.allow_images,
                    want["allow_images"].as_bool().unwrap(),
                    "{title}"
                );
                assert_eq!(
                    cl.public_prompts,
                    want["public_prompts"].as_bool().unwrap(),
                    "{title}"
                );
                assert_eq!(cl.describe(), want["describe"], "{title}: describe");
                let cap = cl.capabilities();
                let wc = &want["capabilities"];
                assert_eq!(
                    cap.structured_output,
                    s(&wc["structured_output"]),
                    "{title}"
                );
                assert_eq!(cap.images, wc["images"].as_bool().unwrap(), "{title}");
                assert_eq!(
                    cap.timeout_sec,
                    wc["timeout_sec"].as_f64().unwrap(),
                    "{title}"
                );
                assert_eq!(cap.repair_parse, wc["repair_parse"].as_bool().unwrap());
            }
        }
    }
}

#[test]
fn hosts_and_loopback() {
    assert_eq!(host_of("http://127.0.0.1:1234/v1"), "127.0.0.1");
    assert_eq!(
        host_of("https://User:pw@API.Example.com:8443/x?y#z"),
        "api.example.com"
    );
    assert_eq!(host_of("http://[::1]:8080/v1"), "::1");
    assert_eq!(host_of("no-scheme"), "");
    for h in ["localhost", "LOCALHOST", "127.0.0.1", "127.1.2.3", "::1"] {
        assert!(is_loopback(h), "{h}");
    }
    for h in ["", "example.com", "192.168.1.5", "0.0.0.0"] {
        assert!(!is_loopback(h), "{h}");
    }
    let _ = msg("ja", "llm.bad_type", &[]);
}
