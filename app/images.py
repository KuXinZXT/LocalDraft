# -*- coding: utf-8 -*-
"""卡图本地化：把中文卡图按系列下到 data/cards/<系列>/<uuid>.webp。

策略：
  - 已存在且文件头是 webp 就跳过（增量更新靠这个）
  - 小并发（默认 6），失败重试两次，不因为一张图炸掉整批
  - 只存一个尺寸（默认 normal ≈ 37KB），要放大看时再按需下 large
"""
from __future__ import annotations

import concurrent.futures
import threading
import time
from pathlib import Path

import requests

from . import config

UA = "mtga-local-draft/0.1 (personal fan project)"
_lock = threading.Lock()

_session_local = threading.local()


def _session() -> requests.Session:
    s = getattr(_session_local, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": UA})
        _session_local.s = s
    return s


def set_dir(set_code: str) -> Path:
    return config.CARDS_DIR / set_code.upper()


def local_path(set_code: str, uuid: str, size: str = "normal") -> Path:
    suffix = "" if size == "normal" else f".{size}"
    return set_dir(set_code) / f"{uuid.lower()}{suffix}.webp"


def _is_webp(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            head = fh.read(12)
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    except OSError:
        return False


def size_url(url: str, size: str) -> str:
    if size == "normal" or not url:
        return url
    return url.replace("/normal/", f"/{size}/")


def download(url: str, dest: Path, size: str = "normal", retries: int = 2) -> tuple[bool, int]:
    """返回 (是否新下载, 字节数)。已存在则返回 (False, 0)。"""
    if dest.exists() and _is_webp(dest):
        return False, 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    full = size_url(url, size)
    last = None
    for attempt in range(retries + 1):
        try:
            r = _session().get(full, timeout=40)
            if r.status_code != 200:
                last = f"HTTP {r.status_code}"
            elif not r.content:
                last = "空响应"
            else:
                tmp = dest.with_suffix(".part")
                tmp.write_bytes(r.content)
                tmp.replace(dest)
                return True, len(r.content)
        except Exception as exc:  # 网络抖动
            last = str(exc)[:80]
        time.sleep(0.4 * (attempt + 1))
    raise RuntimeError(f"{full} -> {last}")


def download_set(set_code: str, cards: list[dict], size: str = "normal",
                 workers: int = 6, progress=None) -> dict:
    """cards 需含 uuid / image_url。返回统计。"""
    targets = [(c["uuid"], c.get("image_url") or "") for c in cards if c.get("uuid") and c.get("image_url")]
    total = len(targets)
    done = {"downloaded": 0, "skipped": 0, "failed": 0, "bytes": 0, "errors": []}
    paths: dict[str, str] = {}
    started = time.time()

    def work(item):
        uuid, url = item
        dest = local_path(set_code, uuid, size)
        rel = dest.relative_to(config.DATA).as_posix()
        try:
            new, nbytes = download(url, dest, size)
            with _lock:
                if new:
                    done["downloaded"] += 1
                    done["bytes"] += nbytes
                else:
                    done["skipped"] += 1
                paths[uuid] = rel
                if progress and (done["downloaded"] + done["skipped"]) % 25 == 0:
                    progress(done["downloaded"] + done["skipped"], total)
            return True
        except Exception as exc:
            with _lock:
                done["failed"] += 1
                if len(done["errors"]) < 10:
                    done["errors"].append(f"{uuid}: {exc}")
            return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(work, targets))

    done["total"] = total
    done["seconds"] = round(time.time() - started, 1)
    done["paths"] = paths
    return done
