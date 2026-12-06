//! C ABI。呼び出し側（C / C# / Rust / Tauri など）は、JSON 文字列を渡して JSON 文字列を受け取る。
//!
//! ```c
//! char *seiton_call(const char *command, const char *request_json);  // "plan" / "apply" / "undo" / "version"
//! void  seiton_free(char *s);                                       // seiton_call の戻り値は必ずこれで解放する
//! ```
//!
//! 戻り値は UTF-8 の JSON（`seiton_core::api::call` と同じ。失敗は `{"error": {"code", "message"}}`）。NULL は返さない
//! （引数が NULL や UTF-8 でないときも error の JSON）。パニックは境界で止めて error（code 3）にする。
//! 安全策は core と同じ：apply は `"execute": true` を明示したときだけ動かし、クラウドは `"allow_cloud": true` がなければ送らない。

use std::ffi::{c_char, CStr, CString};
use std::panic::{catch_unwind, AssertUnwindSafe};

fn to_c(s: String) -> *mut c_char {
    // JSON に NUL は入らない（エスケープされる）。念のため除く。
    CString::new(s.replace('\0', ""))
        .unwrap_or_default()
        .into_raw()
}

fn error_json(code: i32, message: &str) -> String {
    serde_json::json!({"error": {"code": code, "message": message}}).to_string()
}

fn read<'a>(p: *const c_char, what: &str) -> Result<&'a str, String> {
    if p.is_null() {
        return Err(format!("{what} is NULL"));
    }
    // SAFETY: 呼び出し側が NUL 終端の文字列を渡す約束。
    unsafe { CStr::from_ptr(p) }
        .to_str()
        .map_err(|_| format!("{what} is not valid UTF-8"))
}

/// コマンドを実行して JSON を返す。戻り値は [`seiton_free`] で解放する。
///
/// # Safety
/// `command` と `request_json`（NULL 可）は NUL 終端の文字列を指すこと。
#[no_mangle]
pub unsafe extern "C" fn seiton_call(
    command: *const c_char,
    request_json: *const c_char,
) -> *mut c_char {
    let out = catch_unwind(AssertUnwindSafe(|| {
        let cmd = match read(command, "command") {
            Ok(c) => c,
            Err(m) => return error_json(3, &m),
        };
        let req = if request_json.is_null() {
            Ok("")
        } else {
            read(request_json, "request_json")
        };
        match req {
            Ok(r) => seiton_core::api::call(cmd, r).to_string(),
            Err(m) => error_json(3, &m),
        }
    }))
    .unwrap_or_else(|_| error_json(3, "internal error (panic)"));
    to_c(out)
}

/// `seiton_call` が返した文字列を解放する（NULL は何もしない）。
///
/// # Safety
/// `s` は `seiton_call` の戻り値で、まだ解放していないもの。
#[no_mangle]
pub unsafe extern "C" fn seiton_free(s: *mut c_char) {
    if !s.is_null() {
        // SAFETY: seiton_call が CString::into_raw で作ったもの。
        drop(unsafe { CString::from_raw(s) });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn call(cmd: &str, req: &str) -> serde_json::Value {
        let (c, r) = (CString::new(cmd).unwrap(), CString::new(req).unwrap());
        let p = unsafe { seiton_call(c.as_ptr(), r.as_ptr()) };
        let v = serde_json::from_str(unsafe { CStr::from_ptr(p) }.to_str().unwrap()).unwrap();
        unsafe { seiton_free(p) };
        v
    }

    #[test]
    fn round_trip_and_errors() {
        assert_eq!(call("version", "")["version"], env!("CARGO_PKG_VERSION"));
        assert_eq!(call("nope", "{}")["error"]["code"], 2);
        assert_eq!(call("plan", "[1]")["error"]["code"], 3);
        assert_eq!(call("plan", "{")["error"]["code"], 3);
        let p = unsafe { seiton_call(std::ptr::null(), std::ptr::null()) };
        let v: serde_json::Value =
            serde_json::from_str(unsafe { CStr::from_ptr(p) }.to_str().unwrap()).unwrap();
        assert_eq!(v["error"]["code"], 3);
        unsafe { seiton_free(p) };
        unsafe { seiton_free(std::ptr::null_mut()) };
    }

    #[test]
    fn plan_then_dry_run_apply_moves_nothing() {
        let dir = std::env::temp_dir().join(format!("seiton-ffi-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("請求書.txt"), "請求書 2024-03-01").unwrap();
        let plan = call(
            "plan",
            &serde_json::json!({"target": dir, "model": "mock", "language": "ja"}).to_string(),
        );
        assert_eq!(plan["schema_version"], 1, "{plan}");
        let res = call(
            "apply",
            &serde_json::json!({"plan": plan, "out_dir": dir.join("out")}).to_string(),
        );
        assert_eq!(res["executed"], false, "{res}");
        assert!(dir.join("請求書.txt").exists());
        // "true"（文字列）では実行しない。
        let res = call(
            "apply",
            &serde_json::json!({"plan": plan, "execute": "true", "out_dir": dir.join("out")})
                .to_string(),
        );
        assert_eq!(res["executed"], false);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
