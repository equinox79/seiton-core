//! `Classifier` の答え（なし・成功・送らなかった・失敗）と、中断が計画にどう出るか。
//! Python 版の `api._plan_steps`（`llm_skipped`・`llm_errors`・`llm_targets = done - skipped`）と同じ数え方。

use std::cell::RefCell;
use std::fs;

use seiton_core::engine::{Answer, Classifier, Llm, Request};
use seiton_core::plan::{plan_folder_ctl, plan_folder_with, Control, Options};
use seiton_core::Config;

/// 呼ばれた順に決めた答えを返す。呼ばれた名前も記録する。
struct Script {
    answers: RefCell<Vec<Answer>>,
    seen: RefCell<Vec<String>>,
}

impl Classifier for Script {
    fn classify(&self, req: &Request) -> seiton_core::Result<Answer> {
        self.seen.borrow_mut().push(req.item.rel.clone());
        Ok(self.answers.borrow_mut().remove(0))
    }
}

fn setup() -> tempfile::TempDir {
    let dir = tempfile::tempdir().unwrap();
    // 意味のない名前（LLM に回る）が 4 つ。名前の順に問い合わせる。
    for n in [
        "download-a.txt",
        "download-b.txt",
        "download-c.txt",
        "download-d.txt",
    ] {
        fs::write(dir.path().join(n), format!("本文 {n}")).unwrap();
    }
    dir
}

fn llm(theme: &str) -> Llm {
    Llm {
        theme: theme.into(),
        doc_date: "2024-03-01".into(),
        title: "請求書".into(),
        kind: "文書".into(),
        is_sensitive: false,
        confidence: 0.9,
    }
}

fn opts() -> Options {
    Options {
        language: "ja".into(),
        ..Default::default()
    }
}

#[test]
fn skipped_and_error_answers_are_counted_and_explained() {
    let dir = setup();
    let cfg = Config::bundled("ja").unwrap();
    let script = Script {
        answers: RefCell::new(vec![
            Answer::Skipped("送らない".into()),
            Answer::Error("x".repeat(200)),
            Answer::None,
            Answer::Ok(llm(&cfg.roles.other)),
        ]),
        seen: RefCell::new(vec![]),
    };
    let plan = plan_folder_with(dir.path(), &opts(), &cfg, &script, "m", "p").unwrap();
    assert_eq!(plan.llm_skipped, Some(1));
    assert_eq!(plan.llm_errors, Some(1));
    assert_eq!(plan.llm_targets, Some(3)); // 4 件問い合わせ - 送らなかった 1
    assert_eq!(plan.cancelled, Some(false));
    assert_eq!(plan.model, "m");
    assert_eq!(plan.provider.as_deref(), Some("p"));
    let by = |n: &str| plan.entries.iter().find(|e| e.path == n).unwrap();
    assert_eq!(by("download-a.txt").reasons, ["送らない"]);
    // エラーの理由は 80 文字まで。
    let r = &by("download-b.txt").reasons[0];
    assert_eq!(r, &format!("LLMエラー: {}", "x".repeat(80)));
    assert!(by("download-c.txt").reasons.is_empty());
    // 成功した 1 件は、LLM の提案名になる（意味のない名前なので）。
    assert_eq!(
        by("download-d.txt").new_name.as_deref(),
        Some("2024-03-01_請求書.txt")
    );
    assert_eq!(by("download-d.txt").name_source.as_deref(), Some("llm"));
}

#[test]
fn cancel_before_the_first_query_leaves_everything_unjudged() {
    let dir = setup();
    let cfg = Config::bundled("en").unwrap();
    let script = Script {
        answers: RefCell::new(vec![]),
        seen: RefCell::new(vec![]),
    };
    let always = || true;
    let o = Options {
        language: "en".into(),
        ..Default::default()
    };
    let plan = plan_folder_ctl(
        dir.path(),
        &o,
        &cfg,
        &script,
        "m",
        "p",
        &mut Control {
            on_progress: None,
            cancel: Some(&always),
        },
    )
    .unwrap();
    assert!(script.seen.borrow().is_empty(), "中断後は問い合わせない");
    assert_eq!(plan.cancelled, Some(true));
    assert_eq!(plan.llm_unfinished, Some(4));
    assert_eq!(plan.llm_targets, Some(0));
    assert_eq!(plan.summary.review, 4);
    for e in &plan.entries {
        assert_eq!(
            e.reasons.last().unwrap(),
            "Not judged because planning was cancelled (plan again to continue)"
        );
    }
}
