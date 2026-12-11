# -*- coding: utf-8 -*-
"""本机配置：17Lands 账号、默认系列、路径。

密码默认用 Windows DPAPI 加密后落盘（只有当前 Windows 用户能解开）；
加密不可用时退回明文，并在文件里标注 `enc` 字段，界面上会提示。
"""
from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path


def _root() -> Path:
    """打包成 exe 后，数据目录要挨着 exe，而不是解压出来的临时目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


ROOT = _root()
DATA = ROOT / "data"
CARDS_DIR = DATA / "cards"
DB_PATH = DATA / "draft.db"
CONFIG_PATH = DATA / "config.local.json"

DEFAULTS = {
    "17lands": {"email": "", "password": "", "cookie": "", "enc": "dpapi"},
    "settings": {
        "last_set": "TRK",
        "format": "QuickDraft",
        "image_size": "normal",
        "prefetch_images": True,
    },
}


# ---------------------------------------------------------------- DPAPI

def _dpapi(data: bytes, unprotect: bool = False) -> bytes | None:
    """调用 Windows DPAPI；非 Windows 或调用失败返回 None。"""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        buf = ctypes.create_string_buffer(data, len(data))
        blob_in = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = DATA_BLOB()
        fn = crypt32.CryptUnprotectData if unprotect else crypt32.CryptProtectData
        if not fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
            return None
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return None


def _encrypt(plain: str) -> str:
    raw = _dpapi(plain.encode("utf-8"))
    return "dpapi:" + base64.b64encode(raw).decode("ascii") if raw else plain


def _decrypt(stored: str) -> str:
    if stored.startswith("dpapi:"):
        raw = _dpapi(base64.b64decode(stored[6:]), unprotect=True)
        return raw.decode("utf-8") if raw else ""
    return stored


# ---------------------------------------------------------------- 读写

def load() -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    if CONFIG_PATH.exists():
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            saved = {}
        for section in ("17lands", "settings"):
            if isinstance(saved.get(section), dict):
                cfg[section].update(saved[section])
    return cfg


def save(cfg: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def set_credentials(email: str, password: str) -> dict:
    cfg = load()
    cfg["17lands"]["email"] = email.strip()
    cfg["17lands"]["password"] = _encrypt(password)
    cfg["17lands"]["enc"] = "dpapi" if cfg["17lands"]["password"].startswith("dpapi:") else "plain"
    save(cfg)
    return cfg


def credentials() -> tuple[str, str]:
    """环境变量优先（方便临时覆盖），否则读配置。"""
    cfg = load()
    email = os.environ.get("L17_EMAIL") or cfg["17lands"].get("email") or ""
    pwd = os.environ.get("L17_PASSWORD") or _decrypt(cfg["17lands"].get("password") or "")
    return email.strip(), pwd


def set_cookie(cookie: str) -> dict:
    cfg = load()
    cfg["17lands"]["cookie"] = _encrypt(cookie.strip())
    save(cfg)
    return cfg


def session_cookie() -> str:
    """浏览器里复制出来的整条 Cookie 头。"""
    cfg = load()
    return os.environ.get("L17_COOKIE") or _decrypt(cfg["17lands"].get("cookie") or "")


def settings() -> dict:
    return load()["settings"]


def update_setting(key: str, value) -> None:
    cfg = load()
    cfg["settings"][key] = value
    save(cfg)
