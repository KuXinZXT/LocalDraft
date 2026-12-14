# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配方：把本地轮抓应用打成一个 exe。

构建：
    .venv\\Scripts\\pyinstaller.exe packaging\\本地轮抓.spec --distpath dist --workpath build\\pyinstaller

路径全部由本文件位置推导（SPECPATH = packaging/），项目搬目录不用改。
"""
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent          # packaging/ -> 项目根

a = Analysis(
    [str(ROOT / 'launcher.py')],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[(str(ROOT / 'app' / 'static'), 'app/static')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='本地轮抓',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=".",
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
