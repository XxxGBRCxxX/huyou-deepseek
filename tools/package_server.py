#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把「服务器上要跑的那一坨」打成 zip（在项目根目录执行，零第三方依赖）。

    python tools/package_server.py                  # 出 dist/huyou-ops-<时间>.zip
    python tools/package_server.py --with-session   # 连 core/session.json 一起打（登录态）
    python tools/package_server.py --out D:/x.zip   # 指定输出

包里有什么
----------
    core/*.py                 huyou_client / huyou_write_proto / daily_ops / scheduler /
                              planner / engagement / followup / stats / weekly_report /
                              report_image / model / context / logbus / refresh_token / selftest
    core/user_seed.json       首次部署用的空状态（不会被本机运行数据污染）
    core/settings.json        配置（含模型 key 与本机节奏设置）
    core/posts_bank.json      按场景的稿库（6–8 条/天）
    core/emoji_codes.json     平台表情码
    core/session.example.json 登录态模板（真 token 默认**不**打包）
    webui.py                  本地面板
    deploy/                   systemd 单元 + install.sh
    docs/                     接口地图 / 打通记录 / 运营手册 / 交接文档
    requirements.txt          Pillow
    README-DEPLOY.md          服务器部署步骤

特意**不**打进去：__pycache__、logs、data/reports、_work、nodejs/node_modules、
core/tools（frida 抓包脚本）、本机的 state.json / snapshots.json / own_feeds.json
（这些是运行数据，服务器上从零开始攒）。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
import zipfile
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CORE_FILES = [
    "huyou_client.py", "huyou_write_proto.py", "daily_ops.py", "scheduler.py",
    "planner.py", "engagement.py", "followup.py", "stats.py", "weekly_report.py",
    "report_image.py", "model.py", "context.py", "logbus.py", "refresh_token.py",
    "selftest.py", "ui_followup.py",
]
CORE_DATA = ["settings.json", "posts_bank.json", "emoji_codes.json"]
DOCS = ["接口地图.md", "协议写接口-打通记录.md", "运营手册.md", "狐友-DEEPSEEK-HANDOFF.md",
        "2026-10-27-代码排查与改造.md", "token-lock.md"]


def _read(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def build(out: str | None = None, with_session: bool = False) -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    dist = os.path.join(ROOT, "dist")
    os.makedirs(dist, exist_ok=True)
    out = out or os.path.join(dist, "huyou-ops-%s.zip" % stamp)

    entries: list[tuple[str, bytes]] = []

    for name in CORE_FILES:
        p = os.path.join(ROOT, "core", name)
        if not os.path.exists(p):
            raise SystemExit("缺文件：" + p)
        entries.append(("core/" + name, _read(p)))

    for name in CORE_DATA:
        p = os.path.join(ROOT, "core", name)
        entries.append(("core/" + name, _read(p)))

    seed = {
        "day": "", "posts_today": 0, "writes_today": 0, "replied": [], "followups": {},
        "thread_rc": {}, "posted": [], "posted_log": [], "dm_replied": [], "budget": {},
        "tasks": {}, "fans_version": 0, "followed_back": [], "seen_fans": [], "commented": {},
        "fails": 0, "backoff": 0.0, "backoff_until": 0.0, "paused": "", "paused_at": 0.0,
    }
    import json
    entries.append(("core/user_seed.json",
                    json.dumps(seed, ensure_ascii=False, indent=1).encode("utf-8")))
    if with_session:
        entries.append(("core/session.json", _read(os.path.join(ROOT, "core", "session.json"))))
    example = {
        "token": "eyJ...（从 App 抓包或 refresh_token.py 拿，别外传）",
        "passport_id": "2114039819972816896",
        "gid": "x0110502...",
        "user_id": "1489887875880401664",
        "cid": "011490114773034118528",
        "s_ppid": "2114039819972816896@sohu.com",
        "p_appid": "110502", "s_dv": "24031PN0DC", "s_vd": "Xiaomi",
        "s_hw": "1092*1920", "s_sd": "273", "s_os": "12",
        "udid": "e41edadb-5477-49ab-9c33-432e9464ab6f1792928728090",
        "name": "饭饭鲸溟月",
    }
    entries.append(("core/session.example.json",
                    json.dumps(example, ensure_ascii=False, indent=1).encode("utf-8")))

    entries.append(("webui.py", _read(os.path.join(ROOT, "webui.py"))))
    entries.append(("requirements.txt", _read(os.path.join(ROOT, "requirements.txt"))))
    entries.append(("README-DEPLOY.md", _read(os.path.join(ROOT, "README-DEPLOY.md"))))

    for name in DOCS:
        p = os.path.join(ROOT, "docs", name)
        if os.path.exists(p):
            entries.append(("docs/" + name, _read(p)))

    for name in ("install.sh", "huyou-ops.service", "huyou-webui.service"):
        entries.append(("deploy/" + name, _read(os.path.join(ROOT, "deploy", name))))

    manifest = ["huyou-ops 包清单 %s" % stamp, "root=%s" % ROOT, ""]
    for name, blob in entries:
        manifest.append("%10d  %s" % (len(blob), name))
    entries.append(("MANIFEST.txt", "\n".join(manifest).encode("utf-8")))

    tmp = out + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name, blob in entries:
            z.writestr(name, blob)
    os.replace(tmp, out)

    size = os.path.getsize(out)
    sha = hashlib.sha256(_read(out)).hexdigest()
    print("包：%s" % out)
    print("文件：%d 个，%d 字节（%.1f KB）" % (len(entries), size, size / 1024))
    print("SHA256：%s" % sha)
    if not with_session:
        print("提示：没带 session.json（登录态）。服务器上要写帖/评论，必须单独上传它。")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    ap.add_argument("--with-session", action="store_true")
    a = ap.parse_args()
    build(a.out or None, with_session=a.with_session)


if __name__ == "__main__":
    main()
