"""移動先フォルダの形（apply.dest_template / profiles.<名前>.dest_template, #26）。"""
import os
import time

import pytest

from dlorg import api, llm
from tests.conftest import ROOT

OLD = time.time() - 40 * 86400


def _cfg(**apply):
    cfg = api.load_config(os.path.join(ROOT, "dlorg", "data", "config.json"))
    cfg["apply"].update(apply)
    return cfg


@pytest.fixture
def folder(tmp_path):
    for rel, text in (("請求書_2024.txt", "請求書 2024年3月1日 保険料"), ("sub/note.txt", "メモ")):
        p = tmp_path / "in" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        os.utime(p, (OLD, OLD))
    return tmp_path / "in"


def test_default_template_is_not_written_into_the_plan(folder, tmp_path):
    p = api.plan(str(folder), "mock", cfg=_cfg(), out_dir=str(tmp_path / "o"))
    assert "dest_template" not in p
    e = next(e for e in p["entries"] if e["path"] == "請求書_2024.txt")
    assert e["dest_dir"] == f"{e['year']}/{e['theme']}"


def test_custom_template_changes_dest_dir_and_apply_follows_it(folder, tmp_path):
    cfg = _cfg(dest_template="{theme}/{year}")
    p = api.plan(str(folder), "mock", cfg=cfg, out_dir=str(tmp_path / "o"))
    assert p["dest_template"] == "{theme}/{year}"
    e = next(e for e in p["entries"] if e["path"] == "請求書_2024.txt")
    assert e["dest_dir"] == f"{e['theme']}/{e['year']}"
    sub = next(e for e in p["entries"] if e["path"] == "sub/note.txt")
    assert sub["dest_dir"] == f"{sub['theme']}/{sub['year']}/sub"           # 最上位フォルダの名前は今までどおり足す
    moves, _ = api.plan_moves(p, cfg)
    m = next(m for m in moves if m["src"].endswith("請求書_2024.txt"))
    assert os.path.dirname(m["dst"]) == os.path.join(str(folder), "_整理済み", e["theme"], e["year"])


def test_profile_template_wins(folder, tmp_path):
    cfg = _cfg(dest_template="{year}")
    cfg["profiles"]["default"]["dest_template"] = "{category}/{year}"
    p = api.plan(str(folder), "mock", cfg=cfg, out_dir=str(tmp_path / "o"))
    e = next(e for e in p["entries"] if e["path"] == "請求書_2024.txt")
    assert e["dest_dir"] == f"text/{e['year']}"


@pytest.mark.parametrize("bad", ["../{year}", "/{year}", "{year}/../x", "{month}", "C:/{year}", "a\\b", "{year", "", "/"])
def test_bad_templates_are_config_errors(folder, tmp_path, bad):
    cfg = _cfg(dest_template=bad)
    if not bad:
        cfg["profiles"]["default"]["dest_template"] = "/"                   # 空は既定に戻るので、プロファイル側で壊す
    with pytest.raises(llm.ProviderError):
        api.plan(str(folder), "mock", cfg=cfg, out_dir=str(tmp_path / "o"))
