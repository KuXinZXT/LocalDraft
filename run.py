# -*- coding: utf-8 -*-
"""启动本地轮抓：起服务 + 开一个无地址栏的应用窗口。

用法：
  python run.py            正常启动
  python run.py --browser  用默认浏览器打开（调试用）
  python run.py --port 17317
"""
from __future__ import annotations

import socket
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

# pythonw 下 sys.stdout 是 None，print 会炸；先兜住，日志仍然写文件。
if sys.stdout is None or sys.stderr is None:
    class _Null:
        def write(self, *a):
            pass

        def flush(self):
            pass

    if sys.stdout is None:
        sys.stdout = _Null()
    if sys.stderr is None:
        sys.stderr = _Null()

from app.config import DATA

LOG = DATA / "app.log"

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


def log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def port_busy(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), 0.25):
            return True
    except OSError:
        return False


def open_window(url: str, browser: bool = False, no_open: bool = False) -> None:
    if no_open:
        return
    if not browser:
        for exe in EDGE_CANDIDATES + CHROME_CANDIDATES:
            if Path(exe).exists():
                subprocess.Popen([exe, f"--app={url}", "--window-size=1560,980"],
                                 close_fds=True)
                return
    import webbrowser
    webbrowser.open(url)


def main() -> int:
    port = 17317
    browser = "--browser" in sys.argv
    no_open = "--no-open" in sys.argv
    if "--port" in sys.argv:
        port = int(sys.argv[sys.argv.index("--port") + 1])
    url = f"http://127.0.0.1:{port}"

    if port_busy(port):
        log(f"{port} 已被占用，直接打开已有窗口")
        open_window(url, browser, no_open)
        return 0

    from app.server import create_server, has_windows

    httpd = create_server(port)
    threading.Thread(target=httpd.serve_forever, daemon=True, name="http").start()
    log(f"服务已就绪 {url}")
    open_window(url, browser, no_open)
    keep_alive = (browser or no_open) and "--exit-on-close" not in sys.argv
    if no_open and keep_alive:
        log("已按要求不打开窗口；按 Ctrl+C 退出")
    try:
        deadline = time.monotonic() + 90
        while keep_alive or time.monotonic() < deadline:
            if has_windows():
                deadline = time.monotonic() + 5
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.shutdown()
        httpd.server_close()
        log("退出")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        log("启动失败：\n" + traceback.format_exc())
        raise
