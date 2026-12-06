"""複数の対象（ダウンロード・デスクトップなど）と、対象ごとの扱い（プロファイル）のテスト。

デスクトップはショートカット（.lnk / .url）や手で置いたフォルダが多い。ダウンロードと同じに扱うと、
アイコンが消えたり作業中のフォルダの中身が動いたりするので、desktop プロファイルで守る。"""
import copy
import json
import os
import subprocess
import sys

import jsonschema
import pytest

import organize
from dlorg import api, llm, rules
from tests.conftest import ROOT


def _load(name):
    with open(os.path.join(ROOT, "schema", name), encoding="utf-8") as f:
        return json.load(f)


PLAN_SCHEMA = _load("plan.schema.json")


@pytest.fixture
def outd(tmp_path_factory):
    return tmp_path_factory.mktemp("out")


@pytest.fixture
def desk(tmp_path, make_file):
    """デスクトップを模したフォルダ: 書類・ショートカット・作業中のフォルダ・空フォルダ。"""
    for rel in ("Desktop/メモ.txt", "Desktop/app.lnk", "Desktop/site.url", "Desktop/proj/inner.txt", "Desktop/proj/sub/deep.txt"):
        make_file(rel, "x")
    (tmp_path / "Desktop" / "空").mkdir()
    return str(tmp_path / "Desktop")


def rels(items):
    return sorted(i.rel.replace("\\", "/") for i in items)


# ---------- rules.scan ----------
def test_scan_default_sees_everything(desk):
    items, dirs = rules.scan(desk)
    assert rels(items) == ["app.lnk", "proj/inner.txt", "proj/sub/deep.txt", "site.url", "メモ.txt"]
    assert "空" in dirs and "proj" in dirs


def test_scan_keep_ext_skips_those_files(desk):
    items, _ = rules.scan(desk, keep_ext=[".lnk", ".URL"])
    r = rels(items)
    assert "app.lnk" not in r and "site.url" not in r and "メモ.txt" in r and "proj/inner.txt" in r


def test_scan_keep_folders_does_not_enter_top_level_folders(desk):
    items, dirs = rules.scan(desk, keep_folders=True)
    assert rels(items) == ["app.lnk", "site.url", "メモ.txt"] and dirs == {}


def test_folder_holding_only_kept_files_is_not_an_empty_folder(tmp_path, make_file):
    make_file("box/only.lnk", "x")
    items, dirs = rules.scan(str(tmp_path), keep_ext=[".lnk"])
    assert items == [] and dirs["box"] == 1                       # 空フォルダ（削除候補）と誤判定しない


# ---------- 対象の解決 ----------
def test_profile_is_detected_from_the_folder_name(cfg, tmp_path):
    assert api.target_options(cfg, str(tmp_path / "Desktop")) == {"profile": "desktop", "keep_ext": [".lnk", ".url"], "keep_folders": True, "exclude_folders": []}
    assert api.target_options(cfg, str(tmp_path / "desktop"))["profile"] == "desktop"
    assert api.target_options(cfg, str(tmp_path / "Downloads")) == {"profile": "default", "keep_ext": [], "keep_folders": False, "exclude_folders": []}
    for n in ("Documents", "ドキュメント"):
        o = api.target_options(cfg, str(tmp_path / n))
        assert o["profile"] == "documents" and "Paradox Interactive" in o["exclude_folders"]


def test_scan_skips_excluded_folders(tmp_path):
    for rel in ("Paradox Interactive/game/a.bin", "Visual Studio 2022/b.txt", "memo/c.txt", "memo/Paradox Interactive/d.txt", "e.txt"):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    items, _ = rules.scan(str(tmp_path), exclude_folders=["paradox interactive", "Visual Studio *"])
    assert sorted(i.rel.replace("\\", "/") for i in items) == ["e.txt", "memo/Paradox Interactive/d.txt", "memo/c.txt"]


def test_entry_can_override_profile_and_options(cfg, tmp_path):
    o = api.target_options(cfg, str(tmp_path / "Inbox"), {"profile": "desktop", "keep_ext": [".lnk"]})
    assert o == {"profile": "desktop", "keep_ext": [".lnk"], "keep_folders": True, "exclude_folders": []}
    o = api.target_options(cfg, str(tmp_path / "Documents"), {"exclude_folders": ["Mine"]})
    assert o["exclude_folders"] == ["Mine"]
    o = api.target_options(cfg, str(tmp_path / "Desktop"), {"profile": "default"})
    assert o["profile"] == "default" and o["keep_folders"] is False


def test_unknown_profile_is_refused(cfg, tmp_path):
    with pytest.raises(llm.ProviderError, match="profiles.nope"):
        api.target_options(cfg, str(tmp_path), {"profile": "nope"})


def test_resolve_targets_defaults_to_config_then_downloads(cfg):
    got = api.resolve_targets(cfg)
    assert len(got) == 1 and got[0]["label"] == "Downloads" and got[0]["options"]["profile"] == "default"
    c = copy.deepcopy(cfg)
    c["targets"] = []
    assert [t["path"] for t in api.resolve_targets(c)] == [api.default_target()]


def test_resolve_targets_expands_variables_and_tilde(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("SEITON_TEST_BASE", str(tmp_path))
    # %VAR% も $VAR も、どのOSでも展開される
    t = api.resolve_targets(cfg, ["%SEITON_TEST_BASE%/Desktop", "$SEITON_TEST_BASE/Inbox"])
    assert t[0]["path"] == str(tmp_path / "Desktop") and t[0]["options"]["profile"] == "desktop"
    assert t[1]["path"] == str(tmp_path / "Inbox")
    assert os.path.isabs(api.resolve_targets(cfg, ["~/x"])[0]["path"])


def test_resolve_targets_dedupes_and_makes_labels_unique(cfg, tmp_path):
    a, b = tmp_path / "a" / "Inbox", tmp_path / "b" / "Inbox"
    t = api.resolve_targets(cfg, [str(a), str(a) + os.sep, str(b), str(tmp_path / "c" / "Inbox")])
    assert [x["label"] for x in t] == ["Inbox", "Inbox_2", "Inbox_3"]        # 同じフォルダは1つにまとめる


def test_resolve_targets_accepts_objects(cfg, tmp_path):
    t = api.resolve_targets(cfg, [{"path": str(tmp_path / "Inbox"), "keep_ext": [".lnk"]}])
    assert t[0]["options"]["keep_ext"] == [".lnk"] and t[0]["label"] == "Inbox"


# ---------- plan ----------
def test_plan_on_desktop_protects_shortcuts_and_folders(cfg, desk, outd):
    plan = api.plan(desk, "mock", cfg=cfg, out_dir=str(outd))
    jsonschema.validate(plan, PLAN_SCHEMA)
    assert plan["profile"] == "desktop" and [e["path"] for e in plan["entries"]] == ["メモ.txt"]
    assert not [e for e in plan["entries"] if e["type"] == "folder"]           # 空フォルダも提案しない


def test_plan_on_downloads_still_sees_folders(cfg, tmp_path, make_file, outd):
    make_file("Downloads/proj/inner.txt", "x")
    (tmp_path / "Downloads" / "空").mkdir()
    plan = api.plan(str(tmp_path / "Downloads"), "mock", cfg=cfg, out_dir=str(outd))
    assert plan["profile"] == "default"
    assert {e["path"] for e in plan["entries"]} == {"proj/inner.txt", "空"}


def test_desktop_files_in_plan_are_never_shortcuts(cfg, desk, outd):
    plan = api.plan(desk, "mock", cfg=cfg, out_dir=str(outd))
    res = api.apply_plan(plan, cfg=cfg)
    moved = {os.path.basename(m["src"]) for m in res["moves"]}
    assert "app.lnk" not in moved and "site.url" not in moved


# ---------- CLI ----------
def cli(*args):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([sys.executable, os.path.join(ROOT, "organize.py"), *args],
                          capture_output=True, text=True, encoding="utf-8", env=env)


@pytest.fixture
def two(tmp_path, make_file):
    for rel in ("Downloads/請求書_2024.txt", "Desktop/メモ.txt", "Desktop/app.lnk", "Desktop/proj/inner.txt"):
        make_file(rel, "x")
    return str(tmp_path / "Downloads"), str(tmp_path / "Desktop")


def test_cli_plan_with_two_targets_json_stdout_is_an_array_in_order(two, outd):
    r = cli("plan", "--model", "mock", "--target", *two, "--out", str(outd), "--json", "-")
    assert r.returncode == 0, r.stderr
    plans = json.loads(r.stdout)
    assert isinstance(plans, list) and [p["root"] for p in plans] == list(two)
    for p in plans:
        jsonschema.validate(p, PLAN_SCHEMA)
    assert [p["profile"] for p in plans] == ["default", "desktop"]
    assert "=== Downloads" in r.stderr and "=== Desktop" in r.stderr
    assert (outd / "plan_Downloads_mock.html").exists() and (outd / "plan_Desktop_mock.html").exists()


def test_cli_plan_with_one_target_json_stdout_is_still_an_object(two, outd):
    r = cli("plan", "--model", "mock", "--target", two[0], "--out", str(outd), "--json", "-")
    assert r.returncode == 0, r.stderr
    assert isinstance(json.loads(r.stdout), dict)


def test_cli_plan_json_files_get_the_target_name_when_several(two, outd):
    dest = str(outd / "plan.json")
    r = cli("plan", "--model", "mock", "--target", *two, "--out", str(outd), "--json", dest)
    assert r.returncode == 0, r.stderr
    assert (outd / "plan.Downloads.json").exists() and (outd / "plan.Desktop.json").exists()
    assert not (outd / "plan.json").exists()
    r = cli("plan", "--model", "mock", "--target", two[0], "--out", str(outd), "--json", dest)
    assert (outd / "plan.json").exists()                                      # 1つなら従来どおり


def test_cli_plan_missing_target_is_exit_3_before_anything_runs(two, tmp_path, outd):
    r = cli("plan", "--model", "mock", "--target", two[0], str(tmp_path / "Nowhere"), "--out", str(outd), "--json", "-")
    assert r.returncode == organize.EXIT_INPUT
    err = json.loads(r.stdout)
    assert err["error"]["code"] == 3 and "Nowhere" in err["error"]["message"]
    assert not list(outd.glob("plan_*"))                                       # 1つ目も作らない


def test_cli_plan_expands_percent_variables_in_target(two, outd):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "SEITON_T": os.path.dirname(two[0])}
    var = "%SEITON_T%\\Downloads" if os.name == "nt" else "$SEITON_T/Downloads"
    r = subprocess.run([sys.executable, os.path.join(ROOT, "organize.py"), "plan", "--model", "mock", "--target", var,
                        "--out", str(outd), "--json", "-"], capture_output=True, text=True, encoding="utf-8", env=env)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["root"] == two[0]


def test_cli_run_with_two_targets_json(two, outd):
    r = cli("run", "--model", "mock", "--target", *two, "--out", str(outd), "--json")
    assert r.returncode == 0, r.stderr
    rec = json.loads(r.stdout)
    assert rec["schema_version"] == 2 and [t["label"] for t in rec["targets"]] == ["Downloads", "Desktop"]
    assert "=== Desktop" in r.stderr


def test_cli_compare_keeps_a_single_target(two, outd):
    r = cli("compare", "--target", two[0], two[1], "--out", str(outd))
    assert r.returncode == organize.EXIT_USAGE                                # compare は正解データのある1フォルダだけ


def test_percent_userprofile_falls_back_to_home_on_every_os(cfg, monkeypatch):
    monkeypatch.delenv("USERPROFILE", raising=False)
    assert api._expand("%USERPROFILE%/Downloads") == os.path.abspath(os.path.join(os.path.expanduser("~"), "Downloads"))
    assert api._expand("%NO_SUCH_VAR_XYZ%/x").endswith("%NO_SUCH_VAR_XYZ%" + os.sep + "x") or "%NO_SUCH_VAR_XYZ%" in api._expand("%NO_SUCH_VAR_XYZ%/x")


def test_default_target_is_the_downloads_of_this_user(cfg):
    t = api.resolve_targets(cfg)[0]
    assert t["path"] == api.default_target() and t["label"] == "Downloads"
