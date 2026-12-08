#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""手机/模拟器上重新登录之后，把新会话同步进 session.json 与 session.lock.json。

    python refresh_token.py            # 读设备 mmkv，校验后覆盖
    python refresh_token.py --check    # 只比对，不写入

做的事：
1. adb root → 拉 startUpSP / sputil / preferences 三份 mmkv
2. 解析 token(JWT) / passportId / userId / gid
3. 解析 JWT 的 exp，过期就报错不写
4. 与现有 session 比对：变了就写 session.json + session.lock.json（含新 sha256、签发/到期时间）
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys

from huyou_client import load_session, save_session

ADB = r"%USERPROFILE%\AppData\Local\Android\Sdk\platform-tools\adb.exe"
SERIAL = "127.0.0.1:16384"
PKG = "com.sohu.sohuhy"
FILES = ["startUpSP", "sputil", "com.sohu.sohuhy_preferences"]
HERE = os.path.dirname(os.path.abspath(__file__))


def sh(*args, timeout: int = 60) -> bytes:
    p = subprocess.run([ADB, "-s", SERIAL, *args], capture_output=True, timeout=timeout)
    return p.stdout or b""


def pull_mmkv() -> dict:
    sh("root")
    out = {}
    for f in FILES:
        blob = sh("exec-out", "cat", f"/data/data/{PKG}/files/mmkv/{f}")
        out[f] = blob
        with open(os.path.join(HERE, "mmkv_%s.bin" % f), "wb") as fh:
            fh.write(blob)
    return out


def parse(blobs: dict) -> dict:
    s = b"".join(blobs.values()).decode("latin-1")
    res = {}
    m = re.search(r"eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]{16,}", s)
    if m:
        res["token"] = m.group(0)
    m = re.search(r"key_user_passport_id\.*([0-9]{15,25})@sohu\.com", s) or re.search(r"([0-9]{15,25})@sohu\.com", s)
    if m:
        res["passport_id"] = m.group(1)
    m = re.search(r"key_user_userid\.*([0-9]{10,25})", s)
    if m:
        res["user_id"] = m.group(1)
    for f, blob in blobs.items():
        t = blob.decode("latin-1")
        m = re.search(r"(x0[0-9a-f]{20,})", t)
        if m:
            res["gid"] = m.group(1)
            break
    return res


def jwt_info(tok: str) -> dict:
    pay = tok.split(".")[0]
    pay += "=" * (-len(pay) % 4)
    d = json.loads(base64.urlsafe_b64decode(pay))
    return {"iat": datetime.datetime.fromtimestamp(d["iat"] / 1000),
            "exp": datetime.datetime.fromtimestamp(d["exp"] / 1000),
            "tk": d.get("tk"), "pp": d.get("pp")}


def main() -> None:
    check_only = "--check" in sys.argv
    blobs = pull_mmkv()
    new = parse(blobs)
    if "token" not in new:
        print("！设备上没找到 token（可能已退出登录）")
        return
    info = jwt_info(new["token"])
    now = datetime.datetime.now()
    if info["exp"] < now:
        print("！取到的 token 已过期：", info["exp"])
        return
    print("新 token 签发 %s，到期 %s，tk=%s" % (info["iat"], info["exp"], info["tk"]))

    cur = load_session()
    changed = any(cur.get(k) != v for k, v in new.items())
    print("与现有会话相比：", "有变化" if changed else "一致")
    for k, v in new.items():
        print("  %-12s %s" % (k, (v[:20] + "…") if len(v) > 20 else v))
    if check_only or not changed:
        return

    s = dict(cur)
    s.update(new)
    s.setdefault("name", "饭饭鲸溟月")
    save_session(s)
    lock = {
        "account": {"name": s.get("name"), "user_id": s["user_id"],
                    "passport_id": s["passport_id"], "gid": s["gid"]},
        "token": s["token"], "token_tk": info["tk"], "pp": info["pp"],
        "issued_at": info["iat"].isoformat(), "expires_at": info["exp"].isoformat(),
        "sha256": hashlib.sha256(s["token"].encode()).hexdigest(),
        "source": "refresh_token.py 从设备 mmkv 同步（%s）" % now.isoformat(timespec="seconds"),
        "signing": {"appid": "330000", "app_key_vs": "6.23.1", "salt": "1m0960g2530s03t3",
                    "identity": {"S-PID": "userId", "S-PPID": "passportId", "S-CID": "gid"}},
    }
    with open(os.path.join(HERE, "session.lock.json"), "w", encoding="utf-8") as f:
        json.dump(lock, f, ensure_ascii=False, indent=2)
    print("已写入 session.json 与 session.lock.json")


if __name__ == "__main__":
    main()
