# -*- coding: utf-8 -*-
"""打包入口：PyInstaller 从这个文件开始，行为和 run.py 一样。"""
from __future__ import annotations

import traceback

from run import main, log

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        log("启动失败：\n" + traceback.format_exc())
        raise
