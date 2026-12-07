//! 他のソフトから呼ぶための入口（JSON 文字列を渡して JSON を返す）。DLL（`crates/ffi`）と CLI（`crates/cli`）はここだけを使う。
//!
//! 成功は `plan` なら計画 JSON、`apply` / `undo` なら結果 JSON（`schema/result.schema.json`）。
//! 失敗は `{"error": {"code": 整数, "message": 文字列}}`。code は Python 版の終了コードと同じ：
//! 2 引数／3 入力エラー／4 LLM に接続できない／5 クラウド送信が未確認（何も送っていない）。
//!
//! 安全策は Python 版と同じ：`apply` は `execute: true` と書いたときだけ動かす（既定は一覧だけ）。
//! クラウドは `allow_cloud: true` がなければ送らない（呼び出し側が決める）。

use std::path::{Path, PathBuf};

use serde_json::{json, Value};

use crate::apply::{apply_plan, undo as undo_log, validate_plan};
use crate::ask::Asker;
use crate::config::Config;
use crate::engine::Mock;
use crate::llm::{make_client, UreqTransport};
use crate::plan::{plan_folder_ctl, Control, Options};
use crate::Error;

/// コマンドを実行する。`request` は JSON のオブジェクト（空文字は `{}`）。
pub fn call(command: &str, request: &str) -> Value {
    call_ctl(command, request, &mut Control::default())
}

/// [`call`] の進捗・中断つき版。`plan` のとき、LLM に 1 件問い合わせるごとに `ctl.on_progress` を呼び、
/// `ctl.cancel` が `true` を返したら次の 1 件の前で止める（そこまでの計画を `cancelled: true` で返す。
/// 未判定の分は `review` なので apply は動かさない）。他のコマンドでは `ctl` を使わない。
pub fn call_ctl(command: &str, request: &str, ctl: &mut Control) -> Value {
    let req: Value = if request.trim().is_empty() {
        json!({})
    } else {
        match serde_json::from_str(request) {
            Ok(v) => v,
            Err(e) => return error(3, format!("request is not valid JSON: {e}")),
        }
    };
    if !req.is_object() {
        return error(3, "request must be a JSON object".into());
    }
    let r = match command {
        "plan" => plan(&req, ctl),
        "apply" => apply(&req),
        "undo" => undo(&req),
        "version" => Ok(json!({"version": env!("CARGO_PKG_VERSION")})),
        other => Err((
            2,
            format!("unknown command: {other} (plan / apply / undo / version)"),
        )),
    };
    r.unwrap_or_else(|(code, message)| error(code, message))
}

fn error(code: i32, message: String) -> Value {
    json!({"error": {"code": code, "message": message}})
}

type Fail = (i32, String);

fn fail(e: Error) -> Fail {
    let code = match e {
        Error::ConsentRequired(_) => 5,
        Error::NotImplemented(_) => 2,
        _ => 3,
    };
    (code, e.to_string())
}

fn str_of<'a>(req: &'a Value, key: &str) -> Option<&'a str> {
    req[key].as_str().filter(|s| !s.is_empty())
}

fn language(req: &Value) -> String {
    str_of(req, "language")
        .map(String::from)
        .or_else(|| std::env::var("SEITON_LANGUAGE").ok())
        .unwrap_or_else(|| "ja".into())
}

fn out_dir(req: &Value) -> PathBuf {
    str_of(req, "out_dir").map_or_else(|| PathBuf::from("out"), PathBuf::from)
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// `{"target": "...", "model": "qwen3.5:4b" | "mock" | "claude" ..., "language": "ja"|"en", "images": false,
///   "limit": 0, "out_dir": "out", "allow_cloud": false, "config": {…個人用の上書き…}}`
fn plan(req: &Value, ctl: &mut Control) -> Result<Value, Fail> {
    let target = str_of(req, "target").ok_or((3, "target is required".to_string()))?;
    let lang = language(req);
    let cfg = Config::load(&lang, req.get("config").filter(|c| c.is_object())).map_err(fail)?;
    let opts = Options {
        language: lang,
        profile: str_of(req, "profile").map(String::from),
        images: req["images"].as_bool().unwrap_or(false),
        limit: req["limit"].as_u64().unwrap_or(0) as usize,
        ..Default::default()
    };
    let root = Path::new(target);
    if !root.is_dir() {
        return Err((3, format!("not a folder: {target}")));
    }
    let model = str_of(req, "model")
        .map(String::from)
        .or_else(|| cfg.value["models"][0].as_str().map(String::from))
        .unwrap_or_else(|| "mock".into());
    let plan = if model == "mock" {
        plan_folder_ctl(root, &opts, &cfg, &Mock { cfg: &cfg }, "mock", "mock", ctl)
    } else {
        let client = make_client(
            &cfg,
            &model,
            &|k| std::env::var(k).ok(),
            Box::new(UreqTransport),
            None,
        )
        .map_err(|e| (3, e.to_string()))?;
        let allow = req["allow_cloud"].as_bool().unwrap_or(false);
        let confirm: Option<crate::ask::Confirm> = allow.then(|| Box::new(|_: &Value| true) as _);
        let asker = Asker::new(&client, &cfg, &out_dir(req), opts.images, confirm);
        plan_folder_ctl(root, &opts, &cfg, &asker, &client.model, &client.name, ctl)
    }
    .map_err(fail)?;
    serde_json::to_value(&plan).map_err(|e| (3, e.to_string()))
}

/// `{"plan": {…計画…} または "plan_path": "…", "execute": false, "out_dir": "out", "language": "ja"}`
fn apply(req: &Value) -> Result<Value, Fail> {
    let lang = language(req);
    let cfg = Config::load(&lang, req.get("config").filter(|c| c.is_object())).map_err(fail)?;
    let plan = match (req.get("plan"), str_of(req, "plan_path")) {
        (Some(p), _) if p.is_object() => p.clone(),
        (_, Some(path)) => {
            let text = std::fs::read_to_string(path).map_err(|e| (3, format!("{path}: {e}")))?;
            serde_json::from_str(&text).map_err(|e| (3, format!("{path}: {e}")))?
        }
        _ => return Err((3, "plan or plan_path is required".into())),
    };
    validate_plan(&plan, &lang).map_err(fail)?;
    // 明示の true だけが実行（"true" 文字列などは実行しない）。
    let execute = req["execute"].as_bool() == Some(true);
    let res = apply_plan(&plan, &cfg, execute, &out_dir(req), now()).map_err(fail)?;
    Ok(res.to_value())
}

/// `{"log": "out/apply_log_….csv", "language": "ja"}`
fn undo(req: &Value) -> Result<Value, Fail> {
    let log = str_of(req, "log").ok_or((3, "log is required".to_string()))?;
    let res = undo_log(Path::new(log), &language(req)).map_err(fail)?;
    Ok(res.to_value())
}

/// 終了コード（Python 版と同じ）：成功 0／一部失敗 1／それ以外は error.code。
pub fn exit_code(command: &str, result: &Value) -> i32 {
    if let Some(c) = result["error"]["code"].as_i64() {
        return c as i32;
    }
    let partial = match command {
        "apply" => result["failed"].as_u64().unwrap_or(0) > 0,
        "undo" => result["skipped"].as_array().is_some_and(|a| !a.is_empty()),
        _ => false,
    };
    i32::from(partial)
}
