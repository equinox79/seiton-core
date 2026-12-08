//! LLM に 1 件ずつ問い合わせ、決まった形の JSON だけを受け取る（`dlorg/llm.py` の移植）。
//!
//! プロバイダ：`ollama`（/api/chat。JSON は `format`＝スキーマで強制）／`openai`（OpenAI 互換の /chat/completions。
//! `response_format` を json_schema → json_object → なし と落とす）／`anthropic`（Messages API。tool use を
//! `tool_choice` で強制）／`apple`（Apple Intelligence。Swift 製の補助コマンド `seiton-fm` を標準入出力の JSON で
//! 呼ぶ。macOS だけ。オンデバイスなのでクラウド扱いにしない。画像は渡さない）。通信は [`Transport`] として差し込む（本物は [`UreqTransport`]。テストは差し替える）。
//!
//! 外部（ループバック以外）へ送るものは**クラウド扱い**：有効にしない限り作れず、確認（[`crate::ask`]）まで通信しない。
//! 個人用のプロンプトは送らない（クラウドは同梱の公開プロンプトだけ）。APIキーは環境変数だけ（設定に書いてあればエラー）。

use std::cell::{Cell, RefCell};
use std::net::IpAddr;
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use sha1::{Digest, Sha1};

use crate::config::Config;
use crate::messages::msg;

const SYSTEM_JA: &str = include_str!("../../../../dlorg/data/prompts/system.md");
const FEWSHOT_JA: &str = include_str!("../../../../dlorg/data/prompts/fewshot.jsonl");
const SYSTEM_EN: &str = include_str!("../../../../dlorg/data/locales/en/prompts/system.md");
const FEWSHOT_EN: &str = include_str!("../../../../dlorg/data/locales/en/prompts/fewshot.jsonl");

/// 「種類」の既定（設定の `kinds` が無いとき）。
pub const KINDS: [&str; 5] = ["文書", "書類の写真", "スクリーンショット", "写真", "その他"];

// ---------- エラー ----------

/// 問い合わせの失敗。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LlmError {
    /// サーバーが HTTP のエラーを返した。
    Http { code: u16, body: String },
    /// 接続できない・時間切れなど。
    Transport(String),
    /// クラウドへの送信が確認されていない（何も送っていない）。
    ConsentRequired(String),
}

impl std::fmt::Display for LlmError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            LlmError::Http { code, body } => write!(f, "HTTP {code}: {body}"),
            LlmError::Transport(m) | LlmError::ConsentRequired(m) => f.write_str(m),
        }
    }
}

impl std::error::Error for LlmError {}

/// プロバイダの設定の問題（未定義・無効・キー未設定など）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProviderError(pub String);

impl std::fmt::Display for ProviderError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for ProviderError {}

// ---------- Python と同じ JSON の書き方 ----------

/// Python の `json.dumps(v, ensure_ascii=False)`（区切りは `, ` と `: `）。キャッシュ・同意の指紋・版の計算が
/// Python 版と同じ値になるように、この書き方にそろえる。
pub fn py_dumps(v: &Value) -> String {
    match v {
        Value::Array(a) => format!(
            "[{}]",
            a.iter().map(py_dumps).collect::<Vec<_>>().join(", ")
        ),
        Value::Object(m) => format!(
            "{{{}}}",
            m.iter()
                .map(|(k, v)| format!("{}: {}", Value::String(k.clone()), py_dumps(v)))
                .collect::<Vec<_>>()
                .join(", ")
        ),
        other => other.to_string(),
    }
}

/// Python の `json.dumps(v)`（`ensure_ascii=True`）。ASCII の印字文字以外は `\uXXXX`（範囲外は代理対）。
pub fn py_dumps_ascii(v: &Value) -> String {
    let mut out = String::new();
    for c in py_dumps(v).chars() {
        if (' '..='~').contains(&c) || c == '\n' {
            out.push(c);
        } else {
            let mut buf = [0u16; 2];
            for u in c.encode_utf16(&mut buf) {
                out.push_str(&format!("\\u{u:04x}"));
            }
        }
    }
    out
}

// ---------- スキーマ・プロンプト・問い合わせ文 ----------

/// 判定の JSON スキーマ。`strict` は OpenAI の strict json_schema 用（additionalProperties:false が要る）。
pub fn schema(themes: &[String], strict: bool, kinds: Option<&[String]>, lang: &str) -> Value {
    let kinds: Vec<String> = kinds
        .map(<[String]>::to_vec)
        .unwrap_or_else(|| KINDS.iter().map(|s| s.to_string()).collect());
    let mut s = json!({
        "type": "object",
        "properties": {
            "theme": {"type": "string", "enum": themes},
            "doc_date": {"type": "string", "description": msg(lang, "prompt.sch_date", &[])},
            "title": {"type": "string", "description": msg(lang, "prompt.sch_title", &[])},
            "kind": {"type": "string", "enum": kinds},
            "is_sensitive": {"type": "boolean"},
            "confidence": {"type": "number"},
        },
        "required": ["theme", "doc_date", "title", "kind", "is_sensitive", "confidence"],
    });
    if strict {
        s["additionalProperties"] = Value::Bool(false);
    }
    s
}

fn lf(s: &str) -> String {
    s.replace("\r\n", "\n").replace('\r', "\n")
}

/// システムプロンプトと few-shot。
#[derive(Debug, Clone)]
pub struct Prompts {
    /// `{{THEMES}}` を展開済み。
    pub system: String,
    /// {name, mtime, cat, text, answer}。
    pub shots: Vec<Value>,
    /// 元の文字列（版の計算用。改行は LF にそろえてある）。
    pub raw: (String, String),
    /// 自然言語ルール（`rules_text`。#19）。`system` の末尾に足してあり、版にも含める。
    pub rules: Vec<String>,
}

/// 自然言語ルール（設定の `rules_text`。文字列 1 つか文字列の並び。空の項目は捨てる）。
/// クラウドには使わない（呼び出し側が決める。[`Client`] はクラウドのとき足さない）。
pub fn user_rules(cfg: &Config) -> Vec<String> {
    let v = &cfg.value["rules_text"];
    let items: Vec<&Value> = match v {
        Value::Array(a) => a.iter().collect(),
        Value::String(_) => vec![v],
        _ => vec![],
    };
    items
        .into_iter()
        .filter_map(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(String::from)
        .collect()
}

impl Prompts {
    /// 文字列から作る。`//` で始まる行と空行は few-shot に入れない。
    pub fn from_texts(
        system: &str,
        fewshot: &str,
        themes: &[String],
        lang: &str,
    ) -> Result<Prompts, String> {
        let (system, fewshot) = (lf(system), lf(fewshot));
        let sep = if lang == "ja" { "、" } else { ", " };
        let mut shots = Vec::new();
        for line in fewshot.lines() {
            let line = line.trim();
            if !line.is_empty() && !line.starts_with("//") {
                shots.push(serde_json::from_str(line).map_err(|e| format!("fewshot: {e}"))?);
            }
        }
        Ok(Prompts {
            system: system.replace("{{THEMES}}", &themes.join(sep)),
            shots,
            raw: (system, fewshot),
            rules: vec![],
        })
    }

    /// システムプロンプトの末尾にルールを足す（Python 版の `llm.with_rules`）。空なら何も変えない。
    pub fn with_rules(mut self, rules: Vec<String>, lang: &str) -> Prompts {
        if rules.is_empty() {
            return self;
        }
        let lines: Vec<String> = rules.iter().map(|r| format!("- {r}")).collect();
        self.system = format!(
            "{}\n\n{}\n{}\n",
            self.system.trim_end_matches('\n'),
            msg(lang, "llm.rules_heading", &[]),
            lines.join("\n")
        );
        self.rules = rules;
        self
    }

    /// 同梱の公開プロンプト（`ja` 以外は英語）。
    pub fn bundled(lang: &str, themes: &[String]) -> Prompts {
        let (s, f) = if lang == "ja" {
            (SYSTEM_JA, FEWSHOT_JA)
        } else {
            (SYSTEM_EN, FEWSHOT_EN)
        };
        Prompts::from_texts(s, f, themes, lang).expect("bundled prompts are valid")
    }
}

/// 1 件ぶんの問い合わせ文。
pub fn user_message(
    name: &str,
    date: &str,
    cat: &str,
    text: &str,
    has_image: bool,
    lang: &str,
) -> String {
    let mut parts = vec![
        msg(lang, "prompt.name", &[("v", name)]),
        msg(lang, "prompt.modified", &[("v", date)]),
        msg(lang, "prompt.type", &[("v", cat)]),
    ];
    parts.push(if !text.is_empty() {
        msg(lang, "prompt.body", &[("v", text)])
    } else if has_image {
        msg(lang, "prompt.no_text_image", &[])
    } else {
        msg(lang, "prompt.no_text", &[])
    });
    parts.join("\n")
}

/// モデルの出力 → (判定の辞書, 正しく読めたか)。辞書はそのまま、文字列は JSON として読み、
/// 前後に余計な文章があれば最初の `{` から最後の `}` までを拾い直す（小さいモデルは JSON が崩れやすい）。
pub fn parse_judgement(raw: &Value) -> (Map<String, Value>, bool) {
    match raw {
        Value::Object(m) => (m.clone(), true),
        Value::String(s) => {
            let parsed = match serde_json::from_str::<Value>(s) {
                Ok(v) => Some(v),
                Err(_) => match (s.find('{'), s.rfind('}')) {
                    (Some(a), Some(b)) if a < b => serde_json::from_str::<Value>(&s[a..=b]).ok(),
                    _ => None,
                },
            };
            match parsed {
                Some(Value::Object(m)) => (m, true),
                _ => (Map::new(), false),
            }
        }
        _ => (Map::new(), false),
    }
}

/// `prompt_version`：プロンプト・few-shot・テーマ一覧が変わったら別のキャッシュを使う（古い回答を使い回さない）。
/// Python 版（`api.prompt_version`）と同じ計算。ただし改行は LF にそろえてから計算する
/// （Python 版は生のバイト列なので、CRLF で checkout した環境では値が違う）。
pub fn prompt_version(cfg: &Config, prompts: &Prompts) -> String {
    let lang = cfg.lang();
    let mut h = Sha1::new();
    h.update(prompts.raw.0.as_bytes());
    h.update(prompts.raw.1.as_bytes());
    let part = json!([cfg.value["themes"], cfg.value["llm"], cfg.value["kinds"]]);
    h.update(py_dumps(&part).as_bytes());
    if lang != "ja" {
        let mut m = Map::new();
        let mut keys = crate::messages::keys(lang);
        keys.sort();
        for k in keys.iter().filter(|k| k.starts_with("prompt.")) {
            m.insert(k.clone(), Value::String(msg(lang, k, &[])));
        }
        h.update(py_dumps_ascii(&Value::Object(m)).as_bytes());
    }
    if !prompts.rules.is_empty() {
        let part = json!([msg(lang, "llm.rules_heading", &[]), prompts.rules]);
        h.update(py_dumps(&part).as_bytes());
    }
    h.finalize()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect::<String>()[..8]
        .to_string()
}

// ---------- 通信 ----------

/// JSON をやりとりする通信。テストでは差し替える。
pub trait Transport {
    /// `secrets` は、エラー文に混ざっても出さない値（APIキー）。
    fn post_json(
        &self,
        url: &str,
        body: &Value,
        headers: &[(String, String)],
        timeout_secs: f64,
        secrets: &[String],
    ) -> Result<Value, LlmError>;

    fn get_json(
        &self,
        url: &str,
        headers: &[(String, String)],
        timeout_secs: f64,
    ) -> Result<Value, LlmError>;

    /// 補助コマンドを起動し、標準入力に JSON を 1 つ渡して、標準出力の JSON を 1 つ受け取る
    /// （Apple Intelligence。同じPCの中のプロセスで、外へは送らない）。
    fn run_command(
        &self,
        program: &str,
        args: &[&str],
        input: &Value,
        timeout_secs: f64,
    ) -> Result<Value, LlmError> {
        run_command(program, args, input, timeout_secs)
    }
}

/// [`Transport::run_command`] の本物。終了コードが 0 以外なら、標準エラーの先頭を添えて失敗にする。
pub fn run_command(
    program: &str,
    args: &[&str],
    input: &Value,
    timeout_secs: f64,
) -> Result<Value, LlmError> {
    use std::io::{Read, Write};
    use std::process::{Command, Stdio};
    let mut child = Command::new(program)
        .args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| LlmError::Transport(e.to_string()))?;
    let body = input.to_string();
    let mut stdin = child.stdin.take();
    let writer = std::thread::spawn(move || {
        if let Some(s) = stdin.as_mut() {
            let _ = s.write_all(body.as_bytes());
        }
    });
    let mut out = child.stdout.take();
    let reader = std::thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(o) = out.as_mut() {
            let _ = o.read_to_end(&mut buf);
        }
        buf
    });
    let mut err = child.stderr.take();
    let err_reader = std::thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(e) = err.as_mut() {
            let _ = e.take(300).read_to_end(&mut buf);
            let _ = std::io::copy(e, &mut std::io::sink());
        }
        buf
    });
    let deadline = Instant::now() + Duration::from_secs_f64(timeout_secs);
    let status = loop {
        match child.try_wait() {
            Ok(Some(s)) => break s,
            Ok(None) if Instant::now() >= deadline => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(LlmError::Transport("timed out".to_string()));
            }
            Ok(None) => std::thread::sleep(Duration::from_millis(20)),
            Err(e) => return Err(LlmError::Transport(e.to_string())),
        }
    };
    let _ = writer.join();
    let stdout = reader.join().unwrap_or_default();
    let stderr = err_reader.join().unwrap_or_default();
    if !status.success() {
        return Err(LlmError::Transport(format!(
            "{status}: {}",
            String::from_utf8_lossy(&stderr).trim()
        )));
    }
    serde_json::from_slice(&stdout).map_err(|e| LlmError::Transport(format!("invalid JSON: {e}")))
}

/// 本物の通信（`ureq`。https は rustls）。
pub struct UreqTransport;

fn hide(mut text: String, secrets: &[String]) -> String {
    for s in secrets.iter().filter(|s| !s.is_empty()) {
        text = text.replace(s.as_str(), "***");
    }
    text
}

fn read_json(resp: ureq::Response) -> Result<Value, LlmError> {
    let text = resp
        .into_string()
        .map_err(|e| LlmError::Transport(e.to_string()))?;
    serde_json::from_str(&text).map_err(|e| LlmError::Transport(format!("invalid JSON: {e}")))
}

fn map_err(e: ureq::Error, secrets: &[String]) -> LlmError {
    match e {
        ureq::Error::Status(code, resp) => {
            let mut buf = Vec::new();
            let _ = std::io::Read::read_to_end(
                &mut std::io::Read::take(resp.into_reader(), 300),
                &mut buf,
            );
            LlmError::Http {
                code,
                body: hide(String::from_utf8_lossy(&buf).into_owned(), secrets),
            }
        }
        other => LlmError::Transport(hide(other.to_string(), secrets)),
    }
}

impl Transport for UreqTransport {
    fn post_json(
        &self,
        url: &str,
        body: &Value,
        headers: &[(String, String)],
        timeout_secs: f64,
        secrets: &[String],
    ) -> Result<Value, LlmError> {
        let mut req = ureq::post(url)
            .timeout(Duration::from_secs_f64(timeout_secs))
            .set("Content-Type", "application/json");
        for (k, v) in headers {
            req = req.set(k, v);
        }
        match req.send_string(&body.to_string()) {
            Ok(r) => read_json(r),
            Err(e) => Err(map_err(e, secrets)),
        }
    }

    fn get_json(
        &self,
        url: &str,
        headers: &[(String, String)],
        timeout_secs: f64,
    ) -> Result<Value, LlmError> {
        let mut req = ureq::get(url).timeout(Duration::from_secs_f64(timeout_secs));
        for (k, v) in headers {
            req = req.set(k, v);
        }
        match req.call() {
            Ok(r) => read_json(r),
            Err(e) => Err(map_err(e, &[])),
        }
    }
}

// ---------- クライアント ----------

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Ollama,
    OpenAi,
    Anthropic,
    /// Apple Intelligence（Foundation Models、オンデバイス）。Swift 製の補助コマンド（`seiton-fm`）を
    /// 1 件ごとに起動し、標準入出力の JSON でやりとりする。macOS だけ。
    Apple,
}

impl Kind {
    pub fn as_str(self) -> &'static str {
        match self {
            Kind::Ollama => "ollama",
            Kind::OpenAi => "openai",
            Kind::Anthropic => "anthropic",
            Kind::Apple => "apple",
        }
    }
}

/// Apple Intelligence の補助コマンドの既定の名前（PATH から探す）。
pub const APPLE_HELPER: &str = "seiton-fm";

/// 補助コマンドとのやりとりの版。
pub const APPLE_PROTOCOL: u64 = 1;

/// プロバイダの能力。
#[derive(Debug, Clone, PartialEq)]
pub struct Capabilities {
    /// `json_schema` / `tool` / `json_object` / `none`。
    pub structured_output: String,
    pub images: bool,
    pub timeout_sec: f64,
    pub repair_parse: bool,
}

/// 1 つのプロバイダ（モデル）への接続。
pub struct Client {
    pub name: String,
    pub kind: Kind,
    pub model: String,
    pub url: String,
    pub is_cloud: bool,
    /// クラウドは確認（[`crate::ask::authorize`]）が済むまで通信しない。
    pub consented: Cell<bool>,
    pub allow_images: bool,
    /// クラウドには個人用のプロンプトを送らない。
    pub public_prompts: bool,
    pub lang: String,
    pub prompts: Prompts,
    pub key_env: String,
    /// Apple Intelligence の補助コマンド（`providers.<名>.command`。既定は [`APPLE_HELPER`]）。
    pub command: String,
    themes: Vec<String>,
    other_theme: String,
    schema: Value,
    pcfg: Value,
    opts: Value,
    api_key: String,
    timeout: f64,
    /// OpenAI 互換：まだ試していない／使える形式（先頭から。落とされた分だけ減る）。
    rf: RefCell<Vec<Option<&'static str>>>,
    transport: Box<dyn Transport>,
}

const ANTHROPIC_VERSION: &str = "2023-06-01";

fn strings(v: &Value) -> Vec<String> {
    v.as_array()
        .map(|a| {
            a.iter()
                .filter_map(|x| x.as_str().map(String::from))
                .collect()
        })
        .unwrap_or_default()
}

fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().is_some_and(|f| f != 0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

impl Client {
    #[allow(clippy::too_many_arguments)]
    fn new(
        name: &str,
        kind: Kind,
        pcfg: &Value,
        model: &str,
        cfg: &Config,
        cloud: bool,
        url: &str,
        env: &dyn Fn(&str) -> Option<String>,
        transport: Box<dyn Transport>,
        prompts: Option<Prompts>,
    ) -> Client {
        let lang = cfg.lang().to_string();
        let themes = strings(&cfg.value["themes"]);
        let kinds = cfg.value.get("kinds").map(strings);
        let key_env = pcfg["api_key_env"].as_str().unwrap_or("").to_string();
        let api_key = if key_env.is_empty() {
            String::new()
        } else {
            env(&key_env).unwrap_or_default()
        };
        let opts = cfg.value["llm"].clone();
        // クラウドには個人用のプロンプトを渡さない（渡されても同梱の公開プロンプトを使う）。
        let prompts = match prompts {
            Some(p) if !cloud => p,
            _ => Prompts::bundled(&lang, &themes),
        };
        // 自然言語ルールは個人用の設定に書くもの。クラウドには送らない。
        let prompts = if cloud || !prompts.rules.is_empty() {
            prompts
        } else {
            prompts.with_rules(user_rules(cfg), &lang)
        };
        Client {
            name: name.to_string(),
            kind,
            model: model.to_string(),
            url: url.trim_end_matches('/').to_string(),
            is_cloud: cloud,
            consented: Cell::new(!cloud),
            // オンデバイスのモデルは文字だけを受け取る（画像は渡さない）。
            allow_images: kind != Kind::Apple && pcfg.get("allow_images").map_or(!cloud, truthy),
            command: pcfg["command"]
                .as_str()
                .filter(|s| !s.is_empty())
                .unwrap_or(APPLE_HELPER)
                .to_string(),
            public_prompts: cloud,
            schema: schema(&themes, kind == Kind::OpenAi, kinds.as_deref(), &lang),
            other_theme: cfg.roles.other.clone(),
            themes,
            pcfg: pcfg.clone(),
            timeout: opts["timeout_sec"].as_f64().unwrap_or(180.0),
            opts,
            key_env,
            api_key,
            prompts,
            lang,
            rf: RefCell::new(vec![Some("json_schema"), Some("json_object"), None]),
            transport,
        }
    }

    /// キャッシュ名などに使う識別子。ollama は従来どおりモデル名だけ。
    pub fn label(&self) -> String {
        if self.name == "ollama" {
            self.model.clone()
        } else {
            format!("{}_{}", self.name, self.model)
        }
    }

    pub fn spec(&self) -> String {
        if self.name == "ollama" {
            self.model.clone()
        } else {
            format!("{}/{}", self.name, self.model)
        }
    }

    /// 送る前に見せる情報（同意の確認用）。
    pub fn describe(&self) -> Value {
        json!({
            "provider": self.name,
            "type": self.kind.as_str(),
            "host": host_of(&self.url),
            "model": self.model,
            "cloud": self.is_cloud,
            "allow_images": self.allow_images,
            "text_chars": self.opts["text_chars"].as_u64().unwrap_or(900),
            "api_key_env": self.key_env,
            "prompts": msg(
                &self.lang,
                if self.public_prompts { "llm.prompts_public" } else { "llm.prompts_personal" },
                &[],
            ),
        })
    }

    pub fn capabilities(&self) -> Capabilities {
        Capabilities {
            structured_output: match self.kind {
                Kind::Ollama | Kind::Apple => "json_schema".to_string(),
                Kind::Anthropic => "tool".to_string(),
                Kind::OpenAi => self.rf.borrow()[0].unwrap_or("none").to_string(),
            },
            images: self.allow_images,
            timeout_sec: self.timeout,
            repair_parse: true,
        }
    }

    /// 問い合わせの前の疎通確認 → (使えるか, 使えない理由)。クラウドは確認のために送信先へアクセスしない。
    pub fn health(&self, timeout: f64) -> (bool, String) {
        let lang = &self.lang;
        match self.kind {
            Kind::Anthropic => (true, String::new()),
            Kind::Apple => {
                match self
                    .transport
                    .run_command(&self.command, &["--check"], &json!({}), timeout)
                {
                    Err(e) => (
                        false,
                        msg(
                            lang,
                            "llm.helper_failed",
                            &[("command", &self.command), ("err", &e.to_string())],
                        ),
                    ),
                    Ok(r) if r["available"] == true => (true, String::new()),
                    Ok(r) => (
                        false,
                        msg(
                            lang,
                            "llm.apple_unavailable",
                            &[("reason", r["reason"].as_str().unwrap_or("?"))],
                        ),
                    ),
                }
            }
            Kind::Ollama => {
                match self
                    .transport
                    .get_json(&format!("{}/api/tags", self.url), &[], timeout)
                {
                    Err(e) => (
                        false,
                        msg(
                            lang,
                            "llm.ollama_down",
                            &[("url", &self.url), ("err", error_name(&e))],
                        ),
                    ),
                    Ok(res) => {
                        let mut names = Vec::new();
                        for m in res["models"].as_array().into_iter().flatten() {
                            for k in ["name", "model"] {
                                if let Some(n) = m[k].as_str() {
                                    names.push(n.to_string());
                                }
                            }
                        }
                        let want = if self.model.contains(':') {
                            self.model.clone()
                        } else {
                            format!("{}:latest", self.model)
                        };
                        if !names.contains(&self.model) && !names.contains(&want) {
                            return (
                                false,
                                msg(lang, "llm.model_missing", &[("model", &self.model)]),
                            );
                        }
                        (true, String::new())
                    }
                }
            }
            Kind::OpenAi => {
                match self.transport.get_json(
                    &format!("{}/models", self.url),
                    &self.bearer(),
                    timeout,
                ) {
                    // サーバーは答えた（/models を持たない実装もある）。
                    Ok(_) | Err(LlmError::Http { .. }) => (true, String::new()),
                    Err(e) => (
                        false,
                        msg(
                            lang,
                            "llm.server_down",
                            &[
                                ("name", &self.name),
                                ("url", &self.url),
                                ("err", error_name(&e)),
                            ],
                        ),
                    ),
                }
            }
        }
    }

    fn bearer(&self) -> Vec<(String, String)> {
        if self.api_key.is_empty() {
            vec![]
        } else {
            vec![(
                "Authorization".to_string(),
                format!("Bearer {}", self.api_key),
            )]
        }
    }

    /// few-shot の（問い合わせ文, 答えの JSON 文字列）の組。
    pub fn shot_pairs(&self) -> Vec<(String, String)> {
        let s = |v: &Value, k: &str| v[k].as_str().unwrap_or("").to_string();
        self.prompts
            .shots
            .iter()
            .map(|sh| {
                (
                    user_message(
                        &s(sh, "name"),
                        &s(sh, "mtime"),
                        &s(sh, "cat"),
                        &s(sh, "text"),
                        false,
                        &self.lang,
                    ),
                    py_dumps(&sh["answer"]),
                )
            })
            .collect()
    }

    /// 1 件を問い合わせる。JSON が崩れても例外にせず、`theme` を「その他」に倒して `_json_ok: false` で返す。
    /// 返す辞書は `{theme, doc_date, title, kind, is_sensitive, confidence, _sec, _json_ok}`。
    pub fn classify(
        &self,
        name: &str,
        date: &str,
        cat: &str,
        text: &str,
        image_b64: Option<&str>,
    ) -> Result<Map<String, Value>, LlmError> {
        if self.is_cloud && !self.consented.get() {
            return Err(LlmError::ConsentRequired(msg(
                &self.lang,
                "llm.not_confirmed",
                &[("name", &self.name)],
            )));
        }
        let t0 = Instant::now();
        let um = user_message(name, date, cat, text, image_b64.is_some(), &self.lang);
        let raw = match self.kind {
            Kind::Ollama => self.call_ollama(&um, image_b64)?,
            Kind::OpenAi => self.call_openai(&um, image_b64)?,
            Kind::Anthropic => self.call_anthropic(&um, image_b64)?,
            Kind::Apple => self.call_apple(&um)?,
        };
        let (mut out, ok) = parse_judgement(&raw);
        let known = out
            .get("theme")
            .and_then(Value::as_str)
            .is_some_and(|t| self.themes.iter().any(|x| x == t));
        if !known {
            out.insert("theme".into(), Value::String(self.other_theme.clone()));
        }
        let sec = (t0.elapsed().as_secs_f64() * 100.0).round() / 100.0;
        out.insert("_sec".into(), json!(sec));
        out.insert("_json_ok".into(), Value::Bool(ok));
        Ok(out)
    }

    fn call_ollama(&self, user_text: &str, image: Option<&str>) -> Result<Value, LlmError> {
        let mut msgs = vec![json!({"role": "system", "content": self.prompts.system})];
        for (u, a) in self.shot_pairs() {
            msgs.push(json!({"role": "user", "content": u}));
            msgs.push(json!({"role": "assistant", "content": a}));
        }
        let mut m = json!({"role": "user", "content": user_text});
        if let Some(img) = image {
            m["images"] = json!([img]);
        }
        msgs.push(m);
        let mut body = json!({
            "model": self.model, "messages": msgs, "stream": false, "format": self.schema,
            "think": false,
            "options": {
                "temperature": self.opts.get("temperature").cloned().unwrap_or(json!(0)),
                "num_ctx": self.opts.get("num_ctx").cloned().unwrap_or(json!(4096)),
            },
        });
        let url = format!("{}/api/chat", self.url);
        let post = |b: &Value| self.transport.post_json(&url, b, &[], self.timeout, &[]);
        let res = match post(&body) {
            Err(LlmError::Http { code: 400, .. }) => {
                // think 非対応のモデル。
                body.as_object_mut().map(|o| o.remove("think"));
                post(&body)?
            }
            other => other?,
        };
        Ok(Value::String(
            res["message"]["content"].as_str().unwrap_or("").to_string(),
        ))
    }

    /// 補助コマンドへの要求。few-shot は会話の組のまま渡し、どう組み込むかは補助コマンドが決める。
    pub fn apple_request(&self, user_text: &str) -> Value {
        let shots: Vec<Value> = self
            .shot_pairs()
            .into_iter()
            .map(|(u, a)| json!({"user": u, "assistant": a}))
            .collect();
        json!({
            "version": APPLE_PROTOCOL,
            "instructions": self.prompts.system,
            "shots": shots,
            "prompt": user_text,
            "schema": self.schema,
            "temperature": self.opts.get("temperature").cloned().unwrap_or(json!(0)),
        })
    }

    fn call_apple(&self, user_text: &str) -> Result<Value, LlmError> {
        let res = self
            .transport
            .run_command(
                &self.command,
                &[],
                &self.apple_request(user_text),
                self.timeout,
            )
            .map_err(|e| {
                LlmError::Transport(msg(
                    &self.lang,
                    "llm.helper_failed",
                    &[("command", &self.command), ("err", &e.to_string())],
                ))
            })?;
        if let Some(err) = res.get("error") {
            let m = err["message"].as_str().unwrap_or("?");
            return Err(LlmError::Transport(if err["code"] == "unavailable" {
                msg(&self.lang, "llm.apple_unavailable", &[("reason", m)])
            } else {
                m.to_string()
            }));
        }
        Ok(Value::String(
            res["content"].as_str().unwrap_or("").to_string(),
        ))
    }

    fn response_format(&self, kind: Option<&str>) -> Option<Value> {
        match kind {
            Some("json_schema") => Some(json!({
                "type": "json_schema",
                "json_schema": {"name": "classification", "strict": true, "schema": self.schema},
            })),
            Some("json_object") => Some(json!({"type": "json_object"})),
            _ => None,
        }
    }

    fn call_openai(&self, user_text: &str, image: Option<&str>) -> Result<Value, LlmError> {
        let mut msgs = vec![json!({"role": "system", "content": self.prompts.system})];
        for (u, a) in self.shot_pairs() {
            msgs.push(json!({"role": "user", "content": u}));
            msgs.push(json!({"role": "assistant", "content": a}));
        }
        let content = match image {
            Some(img) => json!([
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": format!("data:image/png;base64,{img}")}},
            ]),
            None => json!(user_text),
        };
        msgs.push(json!({"role": "user", "content": content}));
        let headers = self.bearer();
        let url = format!("{}/chat/completions", self.url);
        let secrets = [self.api_key.clone()];
        let res = loop {
            let mut body = json!({
                "model": self.model, "messages": msgs,
                "temperature": self.opts.get("temperature").cloned().unwrap_or(json!(0)),
            });
            let first = self.rf.borrow()[0];
            if let Some(rf) = self.response_format(first) {
                body["response_format"] = rf;
            }
            if let Some(extra) = self.pcfg.get("extra_body").and_then(Value::as_object) {
                for (k, v) in extra {
                    body[k] = v.clone();
                }
            }
            match self
                .transport
                .post_json(&url, &body, &headers, self.timeout, &secrets)
            {
                Ok(r) => break r,
                // この形式に未対応のサーバー → 次の形式へ。
                Err(LlmError::Http {
                    code: 400 | 422, ..
                }) if self.rf.borrow().len() > 1 => {
                    self.rf.borrow_mut().remove(0);
                }
                Err(e) => return Err(e),
            }
        };
        let content = res["choices"][0]["message"]["content"]
            .as_str()
            .unwrap_or("");
        Ok(Value::String(content.to_string()))
    }

    fn call_anthropic(&self, user_text: &str, image: Option<&str>) -> Result<Value, LlmError> {
        let mut msgs = Vec::new();
        for (u, a) in self.shot_pairs() {
            msgs.push(json!({"role": "user", "content": u}));
            msgs.push(json!({"role": "assistant", "content": a}));
        }
        let content = match image {
            Some(img) => json!([
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": img}},
                {"type": "text", "text": user_text},
            ]),
            None => json!(user_text),
        };
        msgs.push(json!({"role": "user", "content": content}));
        let mut body = json!({
            "model": self.model, "max_tokens": 512, "system": self.prompts.system, "messages": msgs,
            "tools": [{
                "name": "classify_file",
                "description": msg(&self.lang, "prompt.tool_desc", &[]),
                "input_schema": self.schema,
            }],
            "tool_choice": {"type": "tool", "name": "classify_file"},
        });
        // 既定は送らない（モデルによっては指定できないため）。
        if let Some(t) = self.pcfg.get("temperature") {
            body["temperature"] = t.clone();
        }
        let headers = vec![
            ("x-api-key".to_string(), self.api_key.clone()),
            (
                "anthropic-version".to_string(),
                ANTHROPIC_VERSION.to_string(),
            ),
        ];
        let res = self.transport.post_json(
            &format!("{}/v1/messages", self.url),
            &body,
            &headers,
            self.timeout,
            std::slice::from_ref(&self.api_key),
        )?;
        for block in res["content"].as_array().into_iter().flatten() {
            if block["type"] == "tool_use" {
                return Ok(match &block["input"] {
                    Value::Object(o) if !o.is_empty() => block["input"].clone(),
                    _ => json!({}),
                });
            }
        }
        Ok(Value::String(String::new()))
    }
}

fn error_name(e: &LlmError) -> &'static str {
    match e {
        LlmError::Http { .. } => "HTTPError",
        LlmError::Transport(_) => "URLError",
        LlmError::ConsentRequired(_) => "ConsentRequired",
    }
}

// ---------- プロバイダの解決 ----------

/// `url` のホスト名（小文字）。`urllib.parse.urlparse(url).hostname` 相当（スキームが無ければ空）。
pub fn host_of(url: &str) -> String {
    let Some((_, rest)) = url.split_once("://") else {
        return String::new();
    };
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    let hostport = authority.rsplit('@').next().unwrap_or("");
    let host = if let Some(inner) = hostport.strip_prefix('[') {
        inner.split(']').next().unwrap_or("")
    } else {
        hostport.split(':').next().unwrap_or("")
    };
    host.to_lowercase()
}

/// 自分のPCの中（localhost / ループバックアドレス）か。
pub fn is_loopback(host: &str) -> bool {
    host.eq_ignore_ascii_case("localhost")
        || host.parse::<IpAddr>().is_ok_and(|ip| ip.is_loopback())
}

/// `--model` の指定 → (プロバイダ名, 設定, モデル名)。
/// `qwen3.5:4b` → ollama ／ `lmstudio/qwen2.5-7b` → プロバイダ lmstudio ／ `claude` → そのプロバイダの既定モデル。
/// 先頭が設定済みのプロバイダ名のときだけプロバイダ指定とみなす（モデル名の `/` は壊さない）。
pub fn resolve(cfg: &Config, spec: &str) -> Result<(String, Value, String), ProviderError> {
    let mut provs = cfg.value["providers"]
        .as_object()
        .cloned()
        .unwrap_or_default();
    provs
        .entry("ollama".to_string())
        .or_insert_with(|| json!({"type": "ollama"}));
    let (mut name, mut model) = ("ollama".to_string(), spec.to_string());
    match spec.split_once('/') {
        Some((head, rest)) if provs.contains_key(head) => {
            name = head.to_string();
            model = rest.to_string();
        }
        _ if provs.contains_key(spec) => {
            name = spec.to_string();
            model = String::new();
        }
        _ => {}
    }
    let pcfg = provs[&name].clone();
    if model.is_empty() {
        let mut models = strings(&pcfg["models"]);
        if models.is_empty() && name == "ollama" {
            models = strings(&cfg.value["models"]);
        }
        if models.is_empty() && pcfg["type"] == "apple" {
            // Apple Intelligence のモデルは OS が持つ 1 つだけ（SystemLanguageModel.default）。
            models = vec!["default".to_string()];
        }
        match models.into_iter().next() {
            Some(m) => model = m,
            None => {
                return Err(ProviderError(msg(
                    cfg.lang(),
                    "llm.no_default_model",
                    &[("name", &name)],
                )))
            }
        }
    }
    Ok((name, pcfg, model))
}

/// `spec` からクライアントを作る（`mock` はここでは扱わない）。設定の誤りは [`ProviderError`]。
///
/// `env` は環境変数の読み出し（APIキー用）。`prompts` は個人用のプロンプトを使うとき（ローカルのみ有効）。
pub fn make_client(
    cfg: &Config,
    spec: &str,
    env: &dyn Fn(&str) -> Option<String>,
    transport: Box<dyn Transport>,
    prompts: Option<Prompts>,
) -> Result<Client, ProviderError> {
    make_client_on(std::env::consts::OS, cfg, spec, env, transport, prompts)
}

/// [`make_client`] の OS を指定できる版（`os` は `std::env::consts::OS` の値。テストで macOS 以外から
/// Apple Intelligence のクライアントを作るため）。
pub fn make_client_on(
    os: &str,
    cfg: &Config,
    spec: &str,
    env: &dyn Fn(&str) -> Option<String>,
    transport: Box<dyn Transport>,
    prompts: Option<Prompts>,
) -> Result<Client, ProviderError> {
    let lang = cfg.lang();
    let (name, pcfg, model) = resolve(cfg, spec)?;
    if pcfg.get("api_key").is_some() {
        return Err(ProviderError(msg(
            lang,
            "llm.api_key_in_config",
            &[("name", &name)],
        )));
    }
    let typ = pcfg["type"].as_str().unwrap_or("");
    let kind = match typ {
        "ollama" => Kind::Ollama,
        "openai" => Kind::OpenAi,
        "anthropic" => Kind::Anthropic,
        "apple" => Kind::Apple,
        _ => {
            let shown = pcfg.get("type").map_or("None".to_string(), python_repr);
            return Err(ProviderError(msg(
                lang,
                "llm.bad_type",
                &[("name", &name), ("typ", &shown)],
            )));
        }
    };
    if kind == Kind::Apple {
        // オンデバイス：外へ送らない（クラウド扱いにしない）。APIキーも URL も使わない。
        if os != "macos" {
            return Err(ProviderError(msg(
                lang,
                "llm.apple_not_macos",
                &[("name", &name)],
            )));
        }
        return Ok(Client::new(
            &name, kind, &pcfg, &model, cfg, false, "", env, transport, prompts,
        ));
    }
    let url = if kind == Kind::Ollama {
        pcfg["url"]
            .as_str()
            .filter(|s| !s.is_empty())
            .or_else(|| cfg.value["ollama_url"].as_str().filter(|s| !s.is_empty()))
            .unwrap_or("http://127.0.0.1:11434")
            .to_string()
    } else {
        let default = if kind == Kind::Anthropic {
            "https://api.anthropic.com"
        } else {
            ""
        };
        let u = pcfg["base_url"]
            .as_str()
            .filter(|s| !s.is_empty())
            .unwrap_or(default);
        if u.is_empty() {
            return Err(ProviderError(msg(
                lang,
                "llm.need_base_url",
                &[("name", &name)],
            )));
        }
        u.to_string()
    };
    // 自分のPCの外へ出るものは全てクラウド扱い。
    let host = host_of(&url);
    let cloud = !is_loopback(&host);
    if cloud && !truthy(&pcfg["enabled"]) {
        return Err(ProviderError(msg(
            lang,
            "llm.cloud_disabled",
            &[("name", &name), ("host", &host)],
        )));
    }
    let key_env = pcfg["api_key_env"].as_str().unwrap_or("");
    if !key_env.is_empty() && env(key_env).is_none_or(|v| v.is_empty()) {
        return Err(ProviderError(msg(
            lang,
            "llm.key_env_unset",
            &[("env", key_env), ("name", &name)],
        )));
    }
    if kind == Kind::Anthropic && key_env.is_empty() {
        return Err(ProviderError(msg(
            lang,
            "llm.key_env_required",
            &[("name", &name)],
        )));
    }
    Ok(Client::new(
        &name, kind, &pcfg, &model, cfg, cloud, &url, env, transport, prompts,
    ))
}

/// Python の `repr()`（エラー文に入れる値だけ。文字列・None・数・真偽）。
fn python_repr(v: &Value) -> String {
    match v {
        Value::String(s) => format!("'{s}'"),
        Value::Null => "None".into(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        other => other.to_string(),
    }
}
