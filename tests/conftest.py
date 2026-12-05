"""テスト共通。手元の *.local.* に左右されないよう、公開用の config.json だけを読む。"""
import json
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


@pytest.fixture(scope="session")
def cfg():
    with open(os.path.join(ROOT, "dlorg", "data", "config.json"), encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def make_file(tmp_path):
    """make_file("sub/a.txt", "本文", age_days=30) → 作ったファイルの絶対パス。"""
    def _make(rel, content="x", age_days=30):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        t = time.time() - age_days * 86400
        os.utime(p, (t, t))
        return str(p)
    return _make
