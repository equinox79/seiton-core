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

from . import paths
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


def schema(themes, strict=False, kinds=None):
    s = {
        "type": "object",
        "properties": {
            "theme": {"type": "string", "enum": themes},
            "doc_date": {"type": "string", "description": "文書に書かれた日付 YYYY-MM-DD / YYYY-MM。無ければ空文字"},
            "title": {"type": "string", "description": "日付と拡張子を含まない短い名前（40文字以内、区切りは _）"},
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


def user_message(name, mtime_date, cat, text, has_image):
    parts = [f"ファイル名: {name}", f"更新日: {mtime_date}", f"種類: {cat}"]
    if text:
        parts.append("本文（冒頭）:\n" + text)
    elif has_image:
        parts.append("本文: （テキストなし。添付画像を見て判断）")
    else:
        parts.append("本文: （取得できず。ファイル名から判断）")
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
        self.schema = schema(self.themes, kinds=cfg.get("kinds"))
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
                "prompts": "公開用のみ" if self.public_prompts else "個人用を含む（ローカルのみ）"}

    def health(self, timeout=3):
        """問い合わせの前の疎通確認 → (使えるか, 使えない理由)。定期実行で「止まっていたら何もしない」ために使う。
        既定は通信しない（クラウドは確認のために送信先へアクセスしない）。"""
        return True, ""

    def _shot_pairs(self):
        return [(user_message(s["name"], s["mtime"], s["cat"], s["text"], False),
                 json.dumps(s["answer"], ensure_ascii=False)) for s in self.shots]

    def classify(self, name, mtime_date, cat, text, image_b64=None):
        if self.is_cloud and not self.consented:
            raise ConsentRequired(f"{self.name} への送信が確認されていません（api.authorize を通すこと）")
        t0 = time.time()
        raw = self._call(user_message(name, mtime_date, cat, text, bool(image_b64)), image_b64)
        return self._finish(raw, time.time() - t0)

    def _finish(self, raw, sec):
        if isinstance(raw, dict):
            out, ok = dict(raw), True
        else:
            try:
                out, ok = json.loads(raw), True
            except json.JSONDecodeError:
                m2 = re.search(r"\{.*\}", raw or "", re.S)
                try:
                    out, ok = (json.loads(m2.group(0)), True) if m2 else ({}, False)
                except json.JSONDecodeError:
                    out, ok = {}, False
        if not isinstance(out, dict):
            out, ok = {}, False
        if out.get("theme") not in self.themes:
            out["theme"] = rules_roles(self.cfg)["other"]
        out["_sec"], out["_json_ok"] = round(sec, 2), ok
        return out


class Ollama(Client):
    type = "ollama"

    def __init__(self, name, pcfg, model, cfg, cloud, url):
        self.url = url.rstrip("/")
        super().__init__(name, pcfg, model, cfg, cloud)

    def _post(self, body):
        return _post_json(self.url + "/api/chat", body, {}, self.timeout)

    def health(self, timeout=3):
        try:
            res = _get_json(self.url + "/api/tags", {}, timeout)
        except Exception as e:
            return False, f"Ollama に接続できない（{self.url}）: {type(e).__name__}"
        names = {m.get(k) for m in res.get("models", []) for k in ("name", "model")}
        want = self.model if ":" in self.model else self.model + ":latest"
        if self.model not in names and want not in names:
            return False, f"モデル {self.model} が Ollama に無い（ollama pull {self.model}）"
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
        self.schema = schema(self.themes, strict=True, kinds=self.cfg.get("kinds"))
        self._rf = ["json_schema", "json_object", None]    # まだ試していない／使える形式（先頭から）

    def health(self, timeout=3):
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            _get_json(self.url + "/models", headers, timeout)
        except urllib.error.HTTPError:
            return True, ""                     # サーバーは答えた（/models を持たない実装もある）
        except Exception as e:
            return False, f"{self.name} に接続できない（{self.url}）: {type(e).__name__}"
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
                "tools": [{"name": "classify_file", "description": "ファイルの分類結果を返す", "input_schema": self.schema}],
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
            raise ProviderError(f"プロバイダ {name} の既定モデルがありません。--model {name}/<モデル名> と指定してください")
        model = models[0]
    return name, pcfg, model


def make_client(cfg, spec):
    if spec == "mock":
        return Mock(cfg)
    name, pcfg, model = resolve(cfg, spec)
    if "api_key" in pcfg:
        raise ProviderError(f"providers.{name} に api_key が書かれています。設定ファイルにキーを書かず、"
                            f"api_key_env に環境変数名を指定してください")
    typ = pcfg.get("type")
    if typ not in TYPES:
        raise ProviderError(f"providers.{name}.type が不正です（{typ!r}。ollama / openai / anthropic のどれか）")
    if typ == "ollama":
        url = pcfg.get("url") or cfg.get("ollama_url") or "http://127.0.0.1:11434"
    else:
        url = pcfg.get("base_url") or DEFAULT_URL.get(typ, "")
        if not url:
            raise ProviderError(f"providers.{name}.base_url が必要です")
    cloud = not is_loopback(host_of(url))            # 自分のPCの外へ出るものは全てクラウド扱い
    if cloud and not pcfg.get("enabled"):
        raise ProviderError(f"プロバイダ {name} は外部（{host_of(url)}）へファイルの情報を送ります。"
                            f"使うには config.local.json の providers.{name}.enabled を true にしてください")
    key_env = pcfg.get("api_key_env", "")
    if key_env and not os.environ.get(key_env):
        raise ProviderError(f"環境変数 {key_env} にAPIキーが設定されていません（providers.{name}.api_key_env）")
    if typ == "anthropic" and not key_env:
        raise ProviderError(f"providers.{name}.api_key_env（APIキーを入れた環境変数名）が必要です")
    return TYPES[typ](name, pcfg, model, cfg, cloud, url)
