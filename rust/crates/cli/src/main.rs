//! Rust 版の簡易 CLI。`seiton-rs <plan|apply|undo|version> [--request <JSON>|--request-file <path>|-]`
//! 標準出力は JSON だけ。終了コードは Python 版と同じ（0 成功／1 一部失敗／2 引数／3 入力エラー／4 LLM 未接続／5 クラウド未確認）。

use std::io::Read;

fn main() {
    std::process::exit(run(&std::env::args().skip(1).collect::<Vec<_>>()));
}

fn run(args: &[String]) -> i32 {
    let Some(cmd) = args.first() else {
        eprintln!("usage: seiton-rs <plan|apply|undo|version> [--request JSON | --request-file PATH | --request -]");
        return 2;
    };
    let mut request = String::new();
    let mut i = 1;
    while i < args.len() {
        let value = args.get(i + 1);
        match (args[i].as_str(), value) {
            ("--request", Some(v)) if v == "-" => {
                let _ = std::io::stdin().read_to_string(&mut request);
            }
            ("--request", Some(v)) => request = v.clone(),
            ("--request-file", Some(p)) => match std::fs::read_to_string(p) {
                Ok(t) => request = t,
                Err(e) => return fail(3, &format!("{p}: {e}")),
            },
            (other, _) => return fail(2, &format!("unexpected argument: {other}")),
        }
        i += 2;
    }
    let result = seiton_core::api::call(cmd, &request);
    println!("{result}");
    seiton_core::api::exit_code(cmd, &result)
}

fn fail(code: i32, message: &str) -> i32 {
    println!(
        "{}",
        serde_json::json!({"error": {"code": code, "message": message}})
    );
    code
}
