# -*- coding: utf-8 -*-
"""把打包好的 exe 组装成「拷到另一台电脑就能用」的便携包。

产物：dist/本地轮抓-便携版/ 和同名 zip。

包含：exe、已导入的卡表（SQLite）、卡图、使用说明。
不包含：config.local.json（里面有你的 Cookie 和密码，绝不外带）。
"""
from __future__ import annotations

import shutil
import sqlite3
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]      # tools/draftapp/ -> 项目根
DIST = ROOT / "dist"
EXE = DIST / "本地轮抓.exe"
OUT = DIST / "本地轮抓-便携版"

README = """本地轮抓 · 便携版
==================

双击「本地轮抓.exe」即可。不需要装 Python，也不需要联网安装任何东西。

第一次打开
----------
1. 填 17Lands 邮箱密码，或用浏览器 Cookie 登录。
   Cookie 获取：浏览器登录 17Lands → F12 → Network → 刷新 → 点任意请求 →
   复制 Request Headers 里 Cookie: 后面整行。
2. 回到「开一局」，选系列，开始。

已自带
------
- TRK（星际迷航）的中文卡表、17Lands 评级、587 张中文卡图。
  换系列时在「开一局」页点「导入这个系列」，会自动下载（每个系列约 20-30MB）。

数据在哪
--------
data\\ 目录就在 exe 旁边，删掉它等于重置。换电脑时整个文件夹拷走即可。

退出
----
关闭最后一个应用窗口约 5 秒后自动退出。
"""


def main() -> int:
    if not EXE.exists():
        print(f"找不到 {EXE}，先跑 PyInstaller")
        return 1

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)

    shutil.copy2(EXE, OUT / EXE.name)

    # 干净的数据库副本（用 backup API，避免 WAL 未落盘）
    src_db = ROOT / "data" / "draft.db"
    if src_db.exists():
        (OUT / "data").mkdir(exist_ok=True)
        dst = OUT / "data" / "draft.db"
        con = sqlite3.connect(f"file:{src_db.as_posix()}?mode=ro", uri=True)
        out = sqlite3.connect(dst)
        con.backup(out)
        out.execute("DELETE FROM meta WHERE key LIKE 'replay:%' OR key LIKE 'format:%'")
        out.execute("DELETE FROM drafts")
        out.commit()
        out.execute("VACUUM")
        out.close()
        con.close()
        print(f"数据库：{dst.stat().st_size / 1024:.0f} KB")

    # 卡图
    cards_src = ROOT / "data" / "cards"
    if cards_src.exists():
        total = 0
        for set_dir in cards_src.iterdir():
            if set_dir.is_dir():
                shutil.copytree(set_dir, OUT / "data" / "cards" / set_dir.name)
                total += len(list(set_dir.glob("*.webp")))
        print(f"卡图：{total} 张")

    (OUT / "使用说明.txt").write_text(README, encoding="utf-8")

    zip_path = DIST / "本地轮抓-便携版.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for f in OUT.rglob("*"):
            if f.is_file():
                zf.write(f, f.relative_to(OUT))
    size = zip_path.stat().st_size / 1048576
    print(f"便携包：{zip_path}（{size:.1f} MB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
