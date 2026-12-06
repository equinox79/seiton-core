"""api.plan の進捗コールバック・中断・ジェネレータ版（GUI から使うための口）。"""
import json
import os
import threading

import jsonschema
import pytest

from dlorg import api
from tests.conftest import ROOT

NAMES = [f"0f8fad5b-d9cb-469f-a165-70867728950{i}.txt" for i in range(6)]      # 意味のない名前 → LLM に回る


@pytest.fixture
def folder(tmp_path, make_file):
    for n in NAMES:
        make_file(f"dl/{n}", f"memo {n}", age_days=30)
    return str(tmp_path / "dl")


def test_progress_callback_reports_each_file(cfg, folder, tmp_path):
    seen = []
    plan = api.plan(folder, "mock", cfg=cfg, out_dir=str(tmp_path / "o"), on_progress=lambda d, t, c: seen.append((d, t, c)))
    assert [d for d, _, _ in seen] == list(range(1, 7)) and {t for _, t, _ in seen} == {6}
    assert sorted(c for _, _, c in seen) == sorted(NAMES)
    assert plan["cancelled"] is False and plan["llm_unfinished"] == 0 and plan["llm_targets"] == 6


def test_cancel_returns_a_partial_plan_that_apply_will_not_move(cfg, folder, tmp_path):
    stop = threading.Event()

    def on_progress(done, total, current):
        if done == 2:
            stop.set()                                        # 2件目のあとで中断

    plan = api.plan(folder, "mock", cfg=cfg, out_dir=str(tmp_path / "o"), on_progress=on_progress, cancel=stop)
    assert plan["cancelled"] is True and plan["llm_targets"] == 2 and plan["llm_unfinished"] == 4
    unfinished = [e for e in plan["entries"] if any("中断" in r for r in e["reasons"])]
    assert len(unfinished) == 4 and all(e["action"] == "review" for e in unfinished)
    moves, skipped = api.plan_moves(plan, cfg)                # 未判定の4件は動かさない
    assert not {m["src"] for m in moves} & {e["path"] for e in unfinished} and len(skipped) >= 4
    jsonschema.validate(plan, json.load(open(os.path.join(ROOT, "schema", "plan.schema.json"), encoding="utf-8")))


def test_cancelled_before_start_judges_nothing(cfg, folder, tmp_path):
    stop = threading.Event()
    stop.set()
    plan = api.plan(folder, "mock", cfg=cfg, out_dir=str(tmp_path / "o"), cancel=stop)
    assert plan["cancelled"] and plan["llm_targets"] == 0 and plan["llm_unfinished"] == 6
    assert all(e["action"] == "review" for e in plan["entries"])


def test_plan_iter_streams_progress_then_the_plan(cfg, folder, tmp_path):
    events = list(api.plan_iter(folder, "mock", cfg=cfg, out_dir=str(tmp_path / "o")))
    assert [e["event"] for e in events] == ["progress"] * 6 + ["done"]
    assert events[0]["done"] == 1 and events[5]["done"] == 6 and events[-1]["plan"]["summary"]["total"] == 6
    assert events[-1]["plan"] == api.plan(folder, "mock", cfg=cfg, out_dir=str(tmp_path / "o2")) | {
        "generated_at": events[-1]["plan"]["generated_at"], "seconds": events[-1]["plan"]["seconds"]}


def test_plan_iter_can_be_cancelled_between_files(cfg, folder, tmp_path):
    stop = threading.Event()
    last = None
    for ev in api.plan_iter(folder, "mock", cfg=cfg, out_dir=str(tmp_path / "o"), cancel=stop):
        last = ev
        if ev["event"] == "progress" and ev["done"] == 3:
            stop.set()
    assert last["event"] == "done" and last["plan"]["cancelled"] and last["plan"]["llm_unfinished"] == 3


def test_english_cancel_reason_has_no_japanese(cfg, folder, tmp_path, monkeypatch):
    import re
    from dlorg import messages
    messages.set_language("en")
    stop = threading.Event()
    stop.set()
    plan = api.plan(folder, "mock", cfg=cfg, out_dir=str(tmp_path / "o"), cancel=stop)
    reasons = [r for e in plan["entries"] for r in e["reasons"]]
    assert any("cancelled" in r for r in reasons) and not re.search(r"[ぁ-んァ-ヶ一-龥]", " ".join(reasons))
