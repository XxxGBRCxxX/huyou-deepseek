#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分类日志：回复 / 发帖 / 私信 / 系统。

日志文件：`logs/<type>.jsonl`，每行 {"at": "MM-DD HH:MM:SS", "msg": "...", "ok": bool}
"""
from __future__ import annotations

import json
import os
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LOGDIR = os.path.join(ROOT, "logs")
TYPES = ("reply", "post", "dm", "system")


def _path(t: str) -> str:
    os.makedirs(LOGDIR, exist_ok=True)
    return os.path.join(LOGDIR, "%s.jsonl" % t)


def write(t: str, msg: str, ok: bool = True) -> None:
    t = t if t in TYPES else "system"
    line = {"at": datetime.now().strftime("%m-%d %H:%M:%S"), "msg": msg, "ok": bool(ok)}
    try:
        with open(_path(t), "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except Exception:
        pass


def read(t: str, limit: int = 50) -> list:
    p = _path(t)
    if not os.path.exists(p):
        return []
    lines = open(p, encoding="utf-8").read().strip().splitlines()[-limit:]
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except Exception:
            continue
    return list(reversed(out))


def tail(limit: int = 8) -> dict:
    return {t: read(t, limit) for t in TYPES}
