# -*- coding: utf-8 -*-
"""打包入口：PyInstaller 从这个文件开始，行为和 run.py 一样。"""
from __future__ import annotations

import sys

from run import main

if __name__ == "__main__":
    raise SystemExit(main())
