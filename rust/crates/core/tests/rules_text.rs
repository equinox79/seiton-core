//! 自然言語ルール（`rules_text`、#19）：ローカルのモデルにはシステムプロンプトの末尾に足し、クラウドには送らない。
//! 文面と版が Python 版と同じことは `llm_golden.rs` で照合している。

use seiton_core::config::merge;
use seiton_core::llm::{make_client, user_rules, LlmError, Transport};
use seiton_core::Config;
use serde_json::{json, Value};

struct Offline;

impl Transport for Offline {
    fn post_json(
        &self,
        _: &str,
        _: &Value,
        _: &[(String, String)],
        _: f64,
        _: &[String],
    ) -> Result<Value, LlmError> {
        Err(LlmError::Transport("offline".into()))
    }

    fn get_json(&self, _: &str, _: &[(String, String)], _: f64) -> Result<Value, LlmError> {
        Err(LlmError::Transport("offline".into()))
    }
}

fn cfg(patch: Value) -> Config {
    let base = Config::bundled("ja").unwrap();
    Config::from_value(merge(&base.value, &patch)).unwrap()
}

#[test]
fn rules_reach_local_models_but_not_the_cloud() {
    let c = cfg(json!({
        "rules_text": ["社外秘のルール"],
        "providers": {"claude": {"type": "anthropic", "enabled": true,
                                  "api_key_env": "K", "models": ["claude-haiku-5-5"]}},
    }));
    assert_eq!(user_rules(&c), vec!["社外秘のルール".to_string()]);
    let env = |k: &str| (k == "K").then(|| "x".to_string());

    let local = make_client(&c, "qwen3.5:4b", &env, Box::new(Offline), None).unwrap();
    assert!(local.prompts.system.ends_with("\n- 社外秘のルール\n"));
    assert_eq!(local.prompts.rules, vec!["社外秘のルール".to_string()]);

    let cloud = make_client(&c, "claude", &env, Box::new(Offline), None).unwrap();
    assert!(cloud.is_cloud);
    assert!(!cloud.prompts.system.contains("社外秘のルール"));
    assert!(cloud.prompts.rules.is_empty());
}

#[test]
fn no_rules_change_nothing() {
    let plain = cfg(json!({}));
    let empty = cfg(json!({"rules_text": [" ", ""]}));
    let env = |_: &str| None;
    let a = make_client(&plain, "qwen3.5:4b", &env, Box::new(Offline), None).unwrap();
    let b = make_client(&empty, "qwen3.5:4b", &env, Box::new(Offline), None).unwrap();
    assert_eq!(a.prompts.system, b.prompts.system);
    assert!(b.prompts.rules.is_empty());
}
