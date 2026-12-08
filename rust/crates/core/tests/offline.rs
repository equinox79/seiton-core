//! LLM を使えないときはルールだけで判定する（#34。Python 版 `tests/test_llm_offline.py` と同じ動き）。
//! 通信は差し替えて、実在のサーバーには出ない。

use std::cell::{Cell, RefCell};
use std::fs;
use std::rc::Rc;

use seiton_core::ask::Asker;
use seiton_core::llm::{make_client, Client, LlmError, Transport};
use seiton_core::plan::{plan_folder_with, Options};
use seiton_core::Config;
use serde_json::{json, Value};

#[derive(Default)]
struct Net {
    up: Cell<bool>,
    gets: Cell<usize>,
    posts: Cell<usize>,
    last_get: RefCell<String>,
}

struct Fake(Rc<Net>);

impl Transport for Fake {
    fn post_json(
        &self,
        _url: &str,
        _body: &Value,
        _h: &[(String, String)],
        _t: f64,
        _s: &[String],
    ) -> Result<Value, LlmError> {
        self.0.posts.set(self.0.posts.get() + 1);
        if !self.0.up.get() {
            return Err(LlmError::Transport("refused".into()));
        }
        let answer = json!({"theme": "仕事・学習", "doc_date": "2024-02-03", "title": "会議メモ",
                            "kind": "文書", "is_sensitive": false, "confidence": 0.9});
        Ok(json!({"message": {"content": answer.to_string()}}))
    }

    fn get_json(&self, url: &str, _: &[(String, String)], _: f64) -> Result<Value, LlmError> {
        self.0.gets.set(self.0.gets.get() + 1);
        *self.0.last_get.borrow_mut() = url.to_string();
        if self.0.up.get() {
            Ok(json!({"models": [{"name": "qwen3.5:4b"}]}))
        } else {
            Err(LlmError::Transport("refused".into()))
        }
    }
}

fn client(cfg: &Config, net: &Rc<Net>) -> Client {
    make_client(
        cfg,
        "qwen3.5:4b",
        &|_| None,
        Box::new(Fake(net.clone())),
        None,
    )
    .unwrap()
}

/// 意味のない名前（LLM に回る）の 2 件。
fn setup() -> tempfile::TempDir {
    let dir = tempfile::tempdir().unwrap();
    fs::write(dir.path().join("download.txt"), "会議のメモ").unwrap();
    fs::write(dir.path().join("無題.txt"), "打ち合わせ").unwrap();
    dir
}

fn opts() -> Options {
    Options {
        language: "ja".into(),
        ..Default::default()
    }
}

const OFFLINE: &str = "LLM を使えなかったため、ルールだけで判定";

#[test]
fn unavailable_llm_gives_a_rules_only_plan() {
    let (dir, out) = (setup(), tempfile::tempdir().unwrap());
    let cfg = Config::bundled("ja").unwrap();
    let net = Rc::new(Net::default());
    let c = client(&cfg, &net);
    let asker = Asker::new(&c, &cfg, out.path(), false, None);
    let plan = plan_folder_with(dir.path(), &opts(), &cfg, &asker, "qwen3.5:4b", "ollama").unwrap();
    assert_eq!(
        (net.gets.get(), net.posts.get()),
        (1, 0),
        "確認は 1 回・問い合わせない"
    );
    assert!(net.last_get.borrow().ends_with("/api/tags"));
    let why = plan.llm_unavailable.clone().unwrap();
    assert!(why.contains("Ollama に接続できない"), "{why}");
    assert_eq!(plan.llm_offline, Some(2));
    assert_eq!((plan.llm_targets, plan.llm_errors), (Some(0), Some(0)));
    for e in &plan.entries {
        assert!(e.reasons.contains(&OFFLINE.to_string()), "{e:?}");
    }
    // 計画 JSON に理由と件数が出る。
    let v = serde_json::to_value(&plan).unwrap();
    assert_eq!(v["llm_offline"], 2);
    assert!(v["llm_unavailable"].is_string());
}

#[test]
fn available_llm_plan_is_unchanged() {
    let (dir, out) = (setup(), tempfile::tempdir().unwrap());
    let cfg = Config::bundled("ja").unwrap();
    let net = Rc::new(Net::default());
    net.up.set(true);
    let c = client(&cfg, &net);
    let asker = Asker::new(&c, &cfg, out.path(), false, None);
    let plan = plan_folder_with(dir.path(), &opts(), &cfg, &asker, "qwen3.5:4b", "ollama").unwrap();
    assert_eq!((net.gets.get(), net.posts.get()), (1, 2));
    assert_eq!(plan.llm_targets, Some(2));
    let v = serde_json::to_value(&plan).unwrap();
    assert!(v.get("llm_unavailable").is_none() && v.get("llm_offline").is_none());
}

#[test]
fn require_in_settings_keeps_the_old_behaviour() {
    let (dir, out) = (setup(), tempfile::tempdir().unwrap());
    let cfg = Config::load("ja", Some(&json!({"llm": {"require": true}}))).unwrap();
    let net = Rc::new(Net::default());
    let c = client(&cfg, &net);
    let asker = Asker::new(&c, &cfg, out.path(), false, None);
    let plan = plan_folder_with(dir.path(), &opts(), &cfg, &asker, "qwen3.5:4b", "ollama").unwrap();
    assert_eq!(net.gets.get(), 0, "確かめない");
    assert_eq!(plan.llm_unavailable, None);
    assert_eq!((plan.llm_targets, plan.llm_errors), (Some(2), Some(2)));
}

#[test]
fn cached_answers_are_used_while_offline() {
    let (dir, out) = (setup(), tempfile::tempdir().unwrap());
    let cfg = Config::bundled("ja").unwrap();
    let net = Rc::new(Net::default());
    net.up.set(true);
    {
        let c = client(&cfg, &net);
        let asker = Asker::new(&c, &cfg, out.path(), false, None);
        plan_folder_with(dir.path(), &opts(), &cfg, &asker, "qwen3.5:4b", "ollama").unwrap();
    }
    net.up.set(false);
    let posts = net.posts.get();
    let c = client(&cfg, &net);
    let asker = Asker::new(&c, &cfg, out.path(), false, None);
    let plan = plan_folder_with(dir.path(), &opts(), &cfg, &asker, "qwen3.5:4b", "ollama").unwrap();
    assert_eq!(net.posts.get(), posts, "問い合わせない");
    assert!(plan.llm_unavailable.is_some());
    assert_eq!((plan.llm_offline, plan.llm_targets), (Some(0), Some(2)));
}

#[test]
fn nothing_to_ask_means_no_check() {
    let (dir, out) = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
    let cfg = Config::bundled("ja").unwrap();
    let net = Rc::new(Net::default());
    let c = client(&cfg, &net);
    let asker = Asker::new(&c, &cfg, out.path(), false, None);
    let plan = plan_folder_with(dir.path(), &opts(), &cfg, &asker, "qwen3.5:4b", "ollama").unwrap();
    assert_eq!(net.gets.get(), 0);
    assert_eq!(plan.llm_unavailable, None);
}
