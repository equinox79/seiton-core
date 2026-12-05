"""Ollama に1件ずつ問い合わせ、決まった形の JSON だけを受け取る。標準ライブラリのみ。"""
from __future__ import annotations
import json, os, re, time, urllib.request, urllib.error

from . import paths

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KINDS = ["文書", "書類の写真", "スクリーンショット", "写真", "その他"]


def schema(themes):
    return {
        "type": "object",
        "properties": {
            "theme": {"type": "string", "enum": themes},
            "doc_date": {"type": "string", "description": "文書に書かれた日付 YYYY-MM-DD / YYYY-MM。無ければ空文字"},
            "title": {"type": "string", "description": "日付と拡張子を含まない短い名前（40文字以内、区切りは _）"},
            "kind": {"type": "string", "enum": KINDS},
            "is_sensitive": {"type": "boolean"},
            "confidence": {"type": "number"},
        },
        "required": ["theme", "doc_date", "title", "kind", "is_sensitive", "confidence"],
    }


def load_prompt(themes):
    sysmsg = open(paths.resolve("prompts", "system.md"), encoding="utf-8").read()
    sysmsg = sysmsg.replace("{{THEMES}}", "、".join(themes))
    shots = []
    with open(paths.resolve("prompts", "fewshot.jsonl"), encoding="utf-8") as f:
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


class Ollama:
    def __init__(self, url, model, themes, opts):
        self.url, self.model, self.themes, self.opts = url.rstrip("/"), model, themes, opts
        self.sysmsg, self.shots = load_prompt(themes)
        self.schema = schema(themes)

    def _post(self, body):
        req = urllib.request.Request(self.url + "/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.opts.get("timeout_sec", 180)) as r:
            return json.loads(r.read())

    def classify(self, name, mtime_date, cat, text, image_b64=None):
        msgs = [{"role": "system", "content": self.sysmsg}]
        for s in self.shots:
            msgs.append({"role": "user", "content": user_message(s["name"], s["mtime"], s["cat"], s["text"], False)})
            msgs.append({"role": "assistant", "content": json.dumps(s["answer"], ensure_ascii=False)})
        m = {"role": "user", "content": user_message(name, mtime_date, cat, text, bool(image_b64))}
        if image_b64:
            m["images"] = [image_b64]
        msgs.append(m)
        body = {"model": self.model, "messages": msgs, "stream": False, "format": self.schema, "think": False,
                "options": {"temperature": self.opts.get("temperature", 0), "num_ctx": self.opts.get("num_ctx", 4096)}}
        t0 = time.time()
        try:
            res = self._post(body)
        except urllib.error.HTTPError as e:
            if e.code == 400 and "think" in body:        # think 非対応モデル
                body.pop("think")
                res = self._post(body)
            else:
                raise
        sec = time.time() - t0
        raw = res.get("message", {}).get("content", "")
        try:
            out = json.loads(raw)
            ok = True
        except json.JSONDecodeError:
            m2 = re.search(r"\{.*\}", raw, re.S)
            out, ok = (json.loads(m2.group(0)), True) if m2 else ({}, False)
        if out.get("theme") not in self.themes:
            out["theme"] = "その他"
        out["_sec"], out["_json_ok"] = round(sec, 2), ok
        return out


class Mock:
    """Ollama なしで全体を試すためのダミー。キーワードで答える。"""
    def __init__(self, cfg):
        self.cfg = cfg

    def classify(self, name, mtime_date, cat, text, image_b64=None):
        from .rules import Item, keyword_theme
        it = Item(name, name, os.path.splitext(name)[1].lower(), cat, 0, 0, 0, name)
        theme = keyword_theme(self.cfg, it, text or "") or "その他"
        m = re.search(r"(20\d{2})[年/-](\d{1,2})[月/-](\d{1,2})", text or "")
        date = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else ""
        title = re.sub(r"\s+", "_", (text or name).strip())[:20] or "不明"
        return {"theme": theme, "doc_date": date, "title": title, "kind": "文書", "is_sensitive": False,
                "confidence": 0.3, "_sec": 0.0, "_json_ok": True}


def make_client(cfg, model):
    if model == "mock":
        return Mock(cfg)
    return Ollama(cfg["ollama_url"], model, cfg["themes"], cfg["llm"])
