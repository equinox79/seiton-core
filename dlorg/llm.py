"""LLM に1件ずつ問い合わせ、決まった形の JSON だけを受け取る。標準ライブラリのみ。

プロバイダ（config.json の `providers`）:
  ollama     … Ollama /api/chat。JSON強制は `format`（JSONスキーマ）
  openai     … OpenAI互換（LM Studio / llama.cpp / vLLM / OpenAI など）。JSON強制は `response_format`
  anthropic  … Claude（Messages API）。JSON強制は tool use（tool_choice で classify_file を必ず呼ばせる）

外部へ送るもの（ループバック以外の宛先＝クラウド扱い）には安全策がある。実装の本体は api.py（機密の除外・
同意の確認）。ここでは「同意されるまで通信しない」「個人用のプロンプトは送らない」「APIキーは環境変数だけ」を守る。
"""
from __future__ import annotations
import ipaddress, json, os, re, time, urllib.parse, urllib.request, urllib.error
from dataclasses import dataclass, asdict
from typing import Protocol, runtime_checkable

from . import paths
from .messages import tr, tr_in
from .rules import roles as rules_roles

KINDS = ["文書", "書類の写真", "スクリーンショット", "写真", "その他"]


class ProviderError(Exception):
    """プロバイダの設定の問題（未定義・無効・キー未設定など）。CLI の終了コード 3。"""


class ConsentRequired(Exception):
    """クラウドへの送信が確認されていない。CLI の終了コード 5。"""


class LLMHTTPError(Exception):
    def __init__(self, code, body):
        super().__init__(f"HTTP {code}: {body}")
        self.code, self.body = code, body


def schema(themes, strict=False, kinds=None, lang=None):
    s = {
        "type": "object",
        "properties": {
            "theme": {"type": "string", "enum": themes},
            "doc_date": {"type": "string", "description": tr_in(lang, "prompt.sch_date")},
            "title": {"type": "string", "description": tr_in(lang, "prompt.sch_title")},
            "kind": {"type": "string", "enum": list(kinds or KINDS)},
            "is_sensitive": {"type": "boolean"},
            "confidence": {"type": "number"},
        },
        "required": ["theme", "doc_date", "title", "kind", "is_sensitive", "confidence"],
    }
    if strict:                       # OpenAI の strict json_schema は additionalProperties:false が必要
        s["additionalProperties"] = False
    return s


def load_prompt(themes, public=False, lang=None):
    """public=True は個人用（*.local.*）を読まない。クラウドLLMにはこちらだけを送る。
    lang があれば、個人用が無いとき、その言語用の同梱プロンプト（locales/<言語>/prompts/）を使う。"""
    pick = (lambda *r: paths.public(*r, lang=lang)) if public else (lambda *r: paths.resolve(*r, lang=lang))
    with open(pick("prompts", "system.md"), encoding="utf-8") as f:
        sysmsg = f.read().replace("{{THEMES}}", ("、" if not lang or lang == "ja" else ", ").join(themes))
    shots = []
    with open(pick("prompts", "fewshot.jsonl"), encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("//"):
                shots.append(json.loads(line))
    return sysmsg, shots


def user_rules(cfg: dict, public: bool = False) -> list[str]:
    """自然言語ルール（`rules_text`。#19）。空の項目は捨てる。public=True（クラウド）では使わない
    （個人用の設定に書くものなので、個人用のプロンプトと同じく外へ送らない）。"""
    if public:
        return []
    rules = cfg.get("rules_text") or []
    if isinstance(rules, str):
        rules = [rules]
    return [r.strip() for r in rules if isinstance(r, str) and r.strip()]


def with_rules(sysmsg: str, rules: list[str], lang=None) -> str:
    """システムプロンプトの末尾にルールを足す。ルールが無ければ一字も変えない（キャッシュ・同意の指紋を保つ）。"""
    if not rules:
        return sysmsg
    return sysmsg.rstrip("\n") + "\n\n" + tr_in(lang, "llm.rules_heading") + "\n" + "\n".join(f"- {r}" for r in rules) + "\n"


def user_message(name, mtime_date, cat, text, has_image, lang=None):
    """1件ぶんの問い合わせ文。枠組みの言葉は lang（テーマ・プロンプトと同じ言語）。ja は従来と同じ文面。"""
    parts = [tr_in(lang, "prompt.name", v=name), tr_in(lang, "prompt.modified", v=mtime_date), tr_in(lang, "prompt.type", v=cat)]
    if text:
        parts.append(tr_in(lang, "prompt.body", v=text))
    elif has_image:
        parts.append(tr_in(lang, "prompt.no_text_image"))
    else:
        parts.append(tr_in(lang, "prompt.no_text"))
    return "\n".join(parts)


def host_of(url: str) -> str:
    return urllib.parse.urlparse(url).hostname or ""


def is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _post_json(url, body, headers, timeout, secrets=()):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        text = e.read()[:300].decode("utf-8", "replace")
        for s in secrets:                       # エラー文にキーが混ざっても出さない
            if s:
                text = text.replace(s, "***")
        raise LLMHTTPError(e.code, text) from None


def _get_json(url, headers, timeout):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


# ---------- 判定の契約（組み込み先が差し替える口） ----------
@dataclass(frozen=True)
class Capabilities:
    """プロバイダの能力。エンジンはこれを見て振る舞いを変える（どれも「できない」を吸収する側に倒す）。
    structured_output: JSON の形をサーバー側で強制できる度合い。
        "json_schema"（スキーマ強制）/ "tool"（tool use で強制）/ "json_object"（JSONだとは保証する）/ "none"（強制なし＝修復パースに頼る）
    images: 画像を送る設定になっているか（クラウドは別スイッチ）。
    timeout_sec: 1件あたりの待ち時間。
    repair_parse: 崩れた出力から JSON を拾い直す（常に有効。`parse_judgement`）。"""
    structured_output: str = "none"
    images: bool = False
    timeout_sec: float = 180
    repair_parse: bool = True

    def as_dict(self) -> dict:
        return asdict(self)


@runtime_checkable
class Judge(Protocol):
    """判定器の最小の契約。Ollama / openai互換 / Anthropic / Mock はこれを満たす。
    `classify` は {theme, doc_date, title, kind, is_sensitive, confidence, _sec, _json_ok} を返す
    （JSON が崩れても例外にせず、theme を「その他」に倒して `_json_ok=False` で返す）。"""
    name: str
    label: str
    spec: str
    is_cloud: bool

    def health(self, timeout=3) -> tuple[bool, str]: ...

    def classify(self, name, mtime_date, cat, text, image_b64=None) -> dict: ...

    def capabilities(self) -> Capabilities: ...


def parse_judgement(raw) -> tuple[dict, bool]:
    """モデルの出力 → (判定の dict, 正しく読めたか)。dict はそのまま、文字列は JSON として読み、
    前後に余計な文章があれば最初の {…} を拾い直す（小さいモデルは JSON が崩れやすい）。読めなければ ({}, False)。"""
    if isinstance(raw, dict):
        return dict(raw), True
    try:
        out = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        m = re.search(r"\{.*\}", raw or "", re.S) if isinstance(raw, str) else None
        try:
            out = json.loads(m.group(0)) if m else None
        except json.JSONDecodeError:
            out = None
    return (out, True) if isinstance(out, dict) else ({}, False)


# ---------- クライアント ----------
class Client:
    """共通部分。サブクラスは _call(user_text, image_b64) で「JSON文字列または dict」を返す。"""
    type = ""

    def __init__(self, name, pcfg, model, cfg, cloud):
        self.name, self.model, self.pcfg = name, model, pcfg
        self.cfg = cfg
        self.themes, self.opts = cfg["themes"], cfg["llm"]
        self.is_cloud = cloud
        self.consented = not cloud                 # クラウドは api.authorize() が確認するまで通信しない
        self.allow_images = bool(pcfg.get("allow_images", not cloud))   # 画像はクラウドでは別スイッチ（既定は送らない）
        self.public_prompts = cloud                # クラウドには個人用プロンプト・few-shot を送らない
        self.sysmsg, self.shots = load_prompt(self.themes, public=cloud, lang=cfg.get("language"))
        self.sysmsg = with_rules(self.sysmsg, user_rules(cfg, cloud), cfg.get("language"))
        self.lang = cfg.get("language") or "ja"
        self.schema = schema(self.themes, kinds=cfg.get("kinds"), lang=self.lang)
        self.key_env = pcfg.get("api_key_env", "")
        self.api_key = os.environ.get(self.key_env, "") if self.key_env else ""
        self.timeout = self.opts.get("timeout_sec", 180)

    @property
    def label(self):
        """キャッシュ名などに使う識別子。ollama は従来どおりモデル名だけ。"""
        return self.model if self.name == "ollama" else f"{self.name}_{self.model}"

    @property
    def spec(self):
        return self.model if self.name == "ollama" else f"{self.name}/{self.model}"

    def describe(self) -> dict:
        return {"provider": self.name, "type": self.type, "host": host_of(self.url), "model": self.model,
                "cloud": self.is_cloud, "allow_images": self.allow_images,
                "text_chars": self.opts.get("text_chars", 900), "api_key_env": self.key_env,
                "prompts": tr("llm.prompts_public") if self.public_prompts else tr("llm.prompts_personal")}

    def warm(self, timeout=120):
        """モデルを読み込んでおく（初回の待ちを先に済ませる）→ (できたか, できない理由)。既定は何もしない
        （クラウドは送信先へアクセスしない。OpenAI 互換は決まった手段が無い）。"""
        return False, tr("llm.warm_unsupported", name=self.name)

    def health(self, timeout=3):
        """問い合わせの前の疎通確認 → (使えるか, 使えない理由)。定期実行で「止まっていたら何もしない」ために使う。
        既定は通信しない（クラウドは確認のために送信先へアクセスしない）。"""
        return True, ""

    def _shot_pairs(self):
        return [(user_message(s["name"], s["mtime"], s["cat"], s["text"], False, self.lang),
                 json.dumps(s["answer"], ensure_ascii=False)) for s in self.shots]

    def classify(self, name, mtime_date, cat, text, image_b64=None):
        if self.is_cloud and not self.consented:
            raise ConsentRequired(tr("llm.not_confirmed", name=self.name))
        t0 = time.time()
        raw = self._call(user_message(name, mtime_date, cat, text, bool(image_b64), self.lang), image_b64)
        return self._finish(raw, time.time() - t0)

    structured = "none"        # サブクラスが、JSON をどう強制するかを宣言する

    def capabilities(self) -> Capabilities:
        return Capabilities(structured_output=self.structured, images=self.allow_images, timeout_sec=self.timeout)

    def _finish(self, raw, sec):
        out, ok = parse_judgement(raw)
        if out.get("theme") not in self.themes:
            out["theme"] = rules_roles(self.cfg)["other"]
        out["_sec"], out["_json_ok"] = round(sec, 2), ok
        return out


class Ollama(Client):
    type = "ollama"
    structured = "json_schema"

    def __init__(self, name, pcfg, model, cfg, cloud, url):
        self.url = url.rstrip("/")
        super().__init__(name, pcfg, model, cfg, cloud)

    def _post(self, body):
        return _post_json(self.url + "/api/chat", body, {}, self.timeout)

    def warm(self, timeout=120):
        # 問い合わせ文なしの /api/generate は、モデルを読み込むだけ（keep_alive のあいだ載ったまま）
        try:
            _post_json(self.url + "/api/generate", {"model": self.model, "keep_alive": self.opts.get("keep_alive", "30m")},
                       {}, timeout)
        except Exception as e:
            return False, tr("llm.ollama_down", url=self.url, err=type(e).__name__)
        return True, ""

    def _call(self, user_text, image_b64):
        msgs = [{"role": "system", "content": self.sysmsg}]
    def health(self, timeout=3):
        try:
            res = _get_json(self.url + "/api/tags", {}, timeout)
        except Exception as e:
            return False, tr("llm.ollama_down", url=self.url, err=type(e).__name__)
        names = {m.get(k) for m in res.get("models", []) for k in ("name", "model")}
        want = self.model if ":" in self.model else self.model + ":latest"
        if self.model not in names and want not in names:
            return False, tr("llm.model_missing", model=self.model)
        return True, ""

    def _call(self, user_text, image_b64):
        msgs = [{"role": "system", "content": self.sysmsg}]
        for u, a in self._shot_pairs():
            msgs += [{"role": "user", "content": u}, {"role": "assistant", "content": a}]
        m = {"role": "user", "content": user_text}
        if image_b64:
            m["images"] = [image_b64]
        msgs.append(m)
        body = {"model": self.model, "messages": msgs, "stream": False, "format": self.schema, "think": False,
                "options": {"temperature": self.opts.get("temperature", 0), "num_ctx": self.opts.get("num_ctx", 4096)}}
        try:
            res = self._post(body)
        except LLMHTTPError as e:
            if e.code == 400 and "think" in body:        # think 非対応モデル
                body.pop("think")
                res = self._post(body)
            else:
                raise
        return res.get("message", {}).get("content", "")


class OpenAICompat(Client):
    """OpenAI互換の /chat/completions。JSON強制は response_format（json_schema → json_object → なし の順に落とす）。"""
    type = "openai"

    def __init__(self, name, pcfg, model, cfg, cloud, url):
        self.url = url.rstrip("/")
        super().__init__(name, pcfg, model, cfg, cloud)
        self.schema = schema(self.themes, strict=True, kinds=self.cfg.get("kinds"), lang=self.lang)
        self._rf = ["json_schema", "json_object", None]    # まだ試していない／使える形式（先頭から）

    @property
    def structured(self):                  # 問い合わせて落とされた分だけ弱くなる（使える形式は実行時に決まる）
        return self._rf[0] or "none"

    def health(self, timeout=3):
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            _get_json(self.url + "/models", headers, timeout)
        except urllib.error.HTTPError:
            return True, ""                     # サーバーは答えた（/models を持たない実装もある）
        except Exception as e:
            return False, tr("llm.server_down", name=self.name, url=self.url, err=type(e).__name__)
        return True, ""

    def _response_format(self, kind):
        if kind == "json_schema":
            return {"type": "json_schema", "json_schema": {"name": "classification", "strict": True, "schema": self.schema}}
        if kind == "json_object":
            return {"type": "json_object"}
        return None

    def _call(self, user_text, image_b64):
        msgs = [{"role": "system", "content": self.sysmsg}]
        for u, a in self._shot_pairs():
            msgs += [{"role": "user", "content": u}, {"role": "assistant", "content": a}]
        if image_b64:
            content = [{"type": "text", "text": user_text},
                       {"type": "image_url", "image_url": {"url": "data:image/png;base64," + image_b64}}]
        else:
            content = user_text
        msgs.append({"role": "user", "content": content})
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        while True:
            body = {"model": self.model, "messages": msgs, "temperature": self.opts.get("temperature", 0)}
            rf = self._response_format(self._rf[0])
            if rf:
                body["response_format"] = rf
            body.update(self.pcfg.get("extra_body", {}))
            try:
                res = _post_json(self.url + "/chat/completions", body, headers, self.timeout, (self.api_key,))
                break
            except LLMHTTPError as e:
                if e.code in (400, 422) and len(self._rf) > 1:   # この形式に未対応のサーバー → 次の形式へ
                    self._rf.pop(0)
                    continue
                raise
        choices = res.get("choices") or [{}]
        return (choices[0].get("message") or {}).get("content") or ""


class Anthropic(Client):
    """Claude の Messages API。tool_choice で classify_file を必ず呼ばせ、その入力をJSONとして受け取る。"""
    type = "anthropic"
    structured = "tool"
    VERSION = "2023-06-01"

    def __init__(self, name, pcfg, model, cfg, cloud, url):
        self.url = url.rstrip("/")
        super().__init__(name, pcfg, model, cfg, cloud)

    def _call(self, user_text, image_b64):
        msgs = []
        for u, a in self._shot_pairs():
            msgs += [{"role": "user", "content": u}, {"role": "assistant", "content": a}]
        if image_b64:
            content = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": image_b64}},
                       {"type": "text", "text": user_text}]
        else:
            content = user_text
        msgs.append({"role": "user", "content": content})
        body = {"model": self.model, "max_tokens": 512, "system": self.sysmsg, "messages": msgs,
                "tools": [{"name": "classify_file", "description": tr_in(self.lang, "prompt.tool_desc"), "input_schema": self.schema}],
                "tool_choice": {"type": "tool", "name": "classify_file"}}
        if "temperature" in self.pcfg:          # 既定は送らない（モデルによっては指定できないため）
            body["temperature"] = self.pcfg["temperature"]
        headers = {"x-api-key": self.api_key, "anthropic-version": self.VERSION}
        res = _post_json(self.url + "/v1/messages", body, headers, self.timeout, (self.api_key,))
        for block in res.get("content", []):
            if block.get("type") == "tool_use":
                return block.get("input") or {}
        return ""


class Mock:
    """Ollama なしで全体を試すためのダミー。キーワードで答える。"""
    name, label, spec, is_cloud = "mock", "mock", "mock", False

    def __init__(self, cfg):
        self.cfg = cfg

    def health(self, timeout=3):
        return True, ""

    def warm(self, timeout=120):
        return True, ""

    def capabilities(self) -> Capabilities:
        return Capabilities(structured_output="none", images=False, timeout_sec=0)

    def classify(self, name, mtime_date, cat, text, image_b64=None):
        from .rules import Item, keyword_theme
        it = Item(name, name, os.path.splitext(name)[1].lower(), cat, 0, 0, 0, name)
        theme = keyword_theme(self.cfg, it, text or "") or rules_roles(self.cfg)["other"]
        m = re.search(r"(20\d{2})[年/-](\d{1,2})[月/-](\d{1,2})", text or "")
        date = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else ""
        title = re.sub(r"\s+", "_", (text or name).strip())[:20] or "不明"
        return {"theme": theme, "doc_date": date, "title": title, "kind": "文書", "is_sensitive": False,
                "confidence": 0.3, "_sec": 0.0, "_json_ok": True}


# ---------- プロバイダの解決 ----------
TYPES = {"ollama": Ollama, "openai": OpenAICompat, "anthropic": Anthropic}
DEFAULT_URL = {"anthropic": "https://api.anthropic.com"}


def providers_of(cfg) -> dict:
    p = dict(cfg.get("providers") or {})
    p.setdefault("ollama", {"type": "ollama"})
    return p


def resolve(cfg, spec):
    """`--model` の指定 → (プロバイダ名, 設定, モデル名)。
    "qwen3.5:4b" → ollama / "lmstudio/qwen2.5-7b" → プロバイダ lmstudio / "claude" → そのプロバイダの既定モデル。
    先頭が設定済みのプロバイダ名のときだけプロバイダ指定とみなす（モデル名の "/" は壊さない）。"""
    provs = providers_of(cfg)
    name, model = "ollama", spec
    if "/" in spec and spec.split("/", 1)[0] in provs:
        name, model = spec.split("/", 1)
    elif spec in provs:
        name, model = spec, ""
    pcfg = provs[name]
    if not model:
        models = pcfg.get("models") or (cfg.get("models") if name == "ollama" else None) or []
        if not models:
            raise ProviderError(tr("llm.no_default_model", name=name))
        model = models[0]
    return name, pcfg, model


def make_client(cfg, spec):
    if spec == "mock":
        return Mock(cfg)
    name, pcfg, model = resolve(cfg, spec)
    if "api_key" in pcfg:
        raise ProviderError(tr("llm.api_key_in_config", name=name))
    typ = pcfg.get("type")
    if typ not in TYPES:
        raise ProviderError(tr("llm.bad_type", name=name, typ=repr(typ)))
    if typ == "ollama":
        url = pcfg.get("url") or cfg.get("ollama_url") or "http://127.0.0.1:11434"
    else:
        url = pcfg.get("base_url") or DEFAULT_URL.get(typ, "")
        if not url:
            raise ProviderError(tr("llm.need_base_url", name=name))
    cloud = not is_loopback(host_of(url))            # 自分のPCの外へ出るものは全てクラウド扱い
    if cloud and not pcfg.get("enabled"):
        raise ProviderError(tr("llm.cloud_disabled", name=name, host=host_of(url)))
    key_env = pcfg.get("api_key_env", "")
    if key_env and not os.environ.get(key_env):
        raise ProviderError(tr("llm.key_env_unset", env=key_env, name=name))
    if typ == "anthropic" and not key_env:
        raise ProviderError(tr("llm.key_env_required", name=name))
    return TYPES[typ](name, pcfg, model, cfg, cloud, url)
