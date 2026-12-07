//! C ABI。呼び出し側（C / C# / Rust / Tauri など）は、JSON 文字列を渡して JSON 文字列を受け取る。
//!
//! ```c
//! char *seiton_call(const char *command, const char *request_json);  // "plan" / "apply" / "undo" / "version"
//! void  seiton_free(char *s);                                       // seiton_call の戻り値は必ずこれで解放する
//!
//! // 進捗・中断つき（plan のとき）。LLM に 1 件問い合わせるごとに on_progress を呼ぶ。
//! // event_json は {"done": 1, "total": 3, "current": "相対パス"}（呼び出しの間だけ有効。解放しない）。
//! // on_progress が 0 以外を返すと、次の 1 件の前で止めて、そこまでの計画（"cancelled": true）を返す。
//! typedef int32_t (*seiton_progress_fn)(const char *event_json, void *user_data);
//! char *seiton_call_ex(const char *command, const char *request_json,
//!                      seiton_progress_fn on_progress, void *user_data);   // on_progress は NULL 可
//! ```
//!
//! on_progress は seiton_call_ex を呼んだスレッドで、戻る前に同期で呼ばれる。別スレッドから中断したいときは、
//! 呼び出し側のフラグを on_progress の中で見て 0 以外を返す。
//!
//! 戻り値は UTF-8 の JSON（`seiton_core::api::call` と同じ。失敗は `{"error": {"code", "message"}}`）。NULL は返さない
//! （引数が NULL や UTF-8 でないときも error の JSON）。パニックは境界で止めて error（code 3）にする。
//! 安全策は core と同じ：apply は `"execute": true` を明示したときだけ動かし、クラウドは `"allow_cloud": true` がなければ送らない。

use std::cell::Cell;
use std::ffi::{c_char, c_void, CStr, CString};
use std::panic::{catch_unwind, AssertUnwindSafe};

use seiton_core::plan::{Control, Progress};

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
    unsafe { seiton_call_ex(command, request_json, None, std::ptr::null_mut()) }
}

/// 進み具合の通知。`event_json` は呼び出しの間だけ有効。0 以外を返すと中断する。
pub type ProgressFn =
    unsafe extern "C" fn(event_json: *const c_char, user_data: *mut c_void) -> i32;

/// [`seiton_call`] の進捗・中断つき版。戻り値は [`seiton_free`] で解放する。
///
/// # Safety
/// `command` と `request_json`（NULL 可）は NUL 終端の文字列を指すこと。`on_progress`（NULL 可）は、
/// この関数が戻るまで呼べる関数であること。`user_data` はそのまま `on_progress` に渡す（中身は見ない）。
#[no_mangle]
pub unsafe extern "C" fn seiton_call_ex(
    command: *const c_char,
    request_json: *const c_char,
    on_progress: Option<ProgressFn>,
    user_data: *mut c_void,
) -> *mut c_char {
    let cancelled = Cell::new(false);
    let mut notify = |p: &Progress| {
        let Some(f) = on_progress else { return };
        let ev = serde_json::json!({"done": p.done, "total": p.total, "current": p.current});
        let ev = CString::new(ev.to_string().replace('\0', "")).unwrap_or_default();
        // SAFETY: 呼び出し側が渡した関数。ev はこの呼び出しの間だけ生きている。
        if unsafe { f(ev.as_ptr(), user_data) } != 0 {
            cancelled.set(true);
        }
    };
    let is_cancelled = || cancelled.get();
    let mut ctl = Control {
        on_progress: Some(&mut notify),
        cancel: Some(&is_cancelled),
    };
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
            Ok(r) => seiton_core::api::call_ctl(cmd, r, &mut ctl).to_string(),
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

    struct Seen {
        events: Vec<serde_json::Value>,
        cancel_after: usize,
    }

    unsafe extern "C" fn record(ev: *const c_char, user: *mut c_void) -> i32 {
        let seen = unsafe { &mut *(user as *mut Seen) };
        let v = serde_json::from_str(unsafe { CStr::from_ptr(ev) }.to_str().unwrap()).unwrap();
        seen.events.push(v);
        i32::from(seen.events.len() >= seen.cancel_after)
    }

    fn plan_ex(dir: &std::path::Path, cancel_after: usize) -> (serde_json::Value, Seen) {
        let mut seen = Seen {
            events: Vec::new(),
            cancel_after,
        };
        let req = serde_json::json!({"target": dir, "model": "mock", "language": "ja"}).to_string();
        let (c, r) = (CString::new("plan").unwrap(), CString::new(req).unwrap());
        let p = unsafe {
            seiton_call_ex(
                c.as_ptr(),
                r.as_ptr(),
                Some(record),
                &mut seen as *mut Seen as *mut c_void,
            )
        };
        let v = serde_json::from_str(unsafe { CStr::from_ptr(p) }.to_str().unwrap()).unwrap();
        unsafe { seiton_free(p) };
        (v, seen)
    }

    #[test]
    fn progress_and_cancel_through_the_c_abi() {
        let dir = std::env::temp_dir().join(format!("seiton-ffi-ex-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        for n in ["download.txt", "無題.txt", "untitled.txt"] {
            std::fs::write(dir.join(n), format!("お知らせ {n}")).unwrap();
        }
        // 最後まで：1 件ごとに通知が来る。
        let (plan, seen) = plan_ex(&dir, usize::MAX);
        assert_eq!(plan["cancelled"], false, "{plan}");
        let total = seen.events.len();
        assert!(total >= 2, "{:?}", seen.events);
        assert_eq!(seen.events[0]["done"], 1);
        assert_eq!(seen.events[total - 1]["done"], total);
        assert_eq!(seen.events[0]["total"], total);
        assert!(seen.events[0]["current"].is_string());
        // 1 件目の通知で中断：そこまでの計画。未判定の分は review。
        let (plan, seen) = plan_ex(&dir, 1);
        assert_eq!(seen.events.len(), 1);
        assert_eq!(plan["cancelled"], true, "{plan}");
        assert_eq!(plan["llm_unfinished"], total - 1, "{plan}");
        // NULL の on_progress は seiton_call と同じ。
        let (c, r) = (CString::new("version").unwrap(), CString::new("").unwrap());
        let p = unsafe { seiton_call_ex(c.as_ptr(), r.as_ptr(), None, std::ptr::null_mut()) };
        assert!(!p.is_null());
        unsafe { seiton_free(p) };
        let _ = std::fs::remove_dir_all(&dir);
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
