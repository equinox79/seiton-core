# -*- mode: python ; coding: utf-8 -*-
# PyInstaller の設定。`build_exe.ps1` から使う（単体なら `python -m PyInstaller seiton.spec`）。
# 1ファイルの seiton.exe を dist/ に作る。Tauri の sidecar などから子プロセスとして呼ぶ想定。
# 同梱するのは dlorg/data の公開データだけ。個人用の *.local.* は入れない。
import os

ROOT = os.path.abspath(SPECPATH)
DATA = os.path.join(ROOT, "dlorg", "data")

datas = []
for dirpath, _dirs, files in os.walk(DATA):
    for f in files:
        if ".local." in f or f.endswith((".pyc", ".pyo")):
            continue
        rel = os.path.relpath(dirpath, ROOT)                      # dlorg/data[/prompts]
        datas.append((os.path.join(dirpath, f), rel))

a = Analysis(
    ["organize.py"],
    pathex=[ROOT],
    datas=datas,
    hiddenimports=[],
    excludes=["tkinter", "pytest", "jsonschema"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="seiton",
    debug=False,
    strip=False,
    upx=False,                  # UPX は圧縮しない（ウイルス対策ソフトの誤検知を減らす）
    console=True,               # 標準出力のJSONを使うのでコンソールアプリのまま
)
