#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多层回复的界面回填：把 followup.py 发现的「楼中楼追问」用 App 界面回掉。

    python ui_followup.py --list              # 看队列（不发）
    python ui_followup.py --dry               # 演练：定位到最后一条追问，不发送
    python ui_followup.py                     # 真发（逐条）

流程（全部基于已验证的坐标与手势）
--------------------------------
1. `am force-stop` + 启动狐友 → 我 → 动态 → 点第一条帖（最近的）
2. uiautomator dump，找到目标评论的文字节点 → 点它 → 弹出「回复 xxx」
3. `Set-Clipboard` + `keyevent 279` 粘贴 → 同点长按 120ms 点「发布」
4. 成功判据：面板关闭（焦点回到 FeedDetailActivity）

注意
----
* 该脚本只在**没有 frida hook** 时可用（hook 挂着时发送会失败）；
* 坐标基于 1092×1920 的模拟器；换分辨率要改常量。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
QUEUE = os.path.join(HERE, "followup_queue.json")
ADB = r"%USERPROFILE%\AppData\Local\Android\Sdk\platform-tools\adb.exe"
SERIAL = "127.0.0.1:16384"

TAP_ME = "我"          # 底部导航“我”的点击坐标
NAV_ME = (1009, 1855)
NAV_FEED = (134, 347)


def sh(*args, timeout=60) -> str:
    p = subprocess.run([ADB, "-s", SERIAL, *args], capture_output=True, timeout=timeout)
    return (p.stdout or b"").decode("utf-8", "ignore")


def dump() -> list:
    """解析 uiautomator 的 XML，返回 [{cx, cy, label}]（按文档顺序）。"""
    import xml.etree.ElementTree as ET
    sh("shell", "uiautomator", "dump", "/sdcard/ui.xml")
    xml = sh("exec-out", "cat", "/sdcard/ui.xml")
    start = xml.find("<?xml")
    if start < 0:
        return []
    try:
        root = ET.fromstring(xml[start:])
    except Exception:
        return []
    out = []
    for node in root.iter("node"):
        label = (node.get("text") or "").strip() or (node.get("content-desc") or "").strip()
        b = node.get("bounds") or ""
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b)
        if not label or not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        out.append({"cx": (x1 + x2) // 2, "cy": (y1 + y2) // 2, "label": label})
    return out


def focus() -> str:
    return sh("shell", "dumpsys", "window", "|", "grep", "mCurrentFocus")


def tap_label(label: str, exact: bool = False) -> bool:
    for n in dump():
        if (n["label"] == label) if exact else (label in n["label"]):
            sh("shell", "input", "tap", str(n["cx"]), str(n["cy"]))
            return True
    return False


def open_post(pos: int = 0) -> None:
    """我 → 动态 → 第 pos 条帖子的详情。"""
    sh("shell", "am", "force-stop", "com.sohu.sohuhy")
    time.sleep(2)
    sh("shell", "monkey", "-p", "com.sohu.sohuhy", "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(14)
    sh("shell", "input", "tap", str(NAV_ME[0]), str(NAV_ME[1]))
    time.sleep(3)
    tap_label("动态", exact=True)
    time.sleep(4)
    sh("shell", "input", "tap", "546", str(700 + pos * 300))
    time.sleep(4)


def reply_to(label: str, text: str, dry: bool) -> bool:
    """定位该楼里最靠下的一条非本人回复并回它（实现真正的多层）。"""
    nodes = dump()
    key = (label or "")[:10]
    anchor = None
    for n in nodes:
        if key and key in n["label"]:
            anchor = n
            break
    if not anchor:
        return False

    # 取 anchor 下方 420px 内、y 最大的文字节点 = 该楼最后一层回复
    below = [n for n in nodes
             if anchor["cy"] < n["cy"] <= anchor["cy"] + 420
             and n["label"] not in ("回复", "评论", "转发", "赞", "刚刚", "河南")
             and len(n["label"]) > 1
             and n["label"] != anchor["label"]]
    target = max(below, key=lambda n: n["cy"]) if below else anchor

    sh("shell", "input", "tap", str(target["cx"]), str(target["cy"]))
    time.sleep(3)
    if dry:
        print("   dry: 将回复节点 %r @(%d,%d)" % (target["label"][:20], target["cx"], target["cy"]))
        return True
    try:
        esc = text.replace("'", "''")
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Set-Clipboard -Value '%s'" % esc], capture_output=True, timeout=30)
    except Exception:
        pass
    sh("shell", "input", "tap", "546", "1730")
    time.sleep(1)
    sh("shell", "input", "keyevent", "279")
    time.sleep(2)
    sh("shell", "input", "swipe", "1024", "1651", "1024", "1651", "120")
    time.sleep(6)
    return "FeedDetail" in focus()


def main() -> None:
    dry = "--dry" in sys.argv
    queue = json.load(open(QUEUE, encoding="utf-8")) if os.path.exists(QUEUE) else []
    if "--list" in sys.argv or not queue:
        print(json.dumps(queue, ensure_ascii=False, indent=1))
        return
    import model
    for q in list(queue):
        text = model.polish("唔，本鲸看到啦，接着聊。[呲牙]", "followup", context=q.get("content", ""))
        open_post()
        ok = reply_to(q.get("content", ""), text, dry)
        print("跟进", q.get("userName"), "->", "OK" if ok else "未定位/失败")
        if ok and not dry:
            queue = [x for x in queue if x["commentId"] != q["commentId"]]
            json.dump(queue, open(QUEUE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        time.sleep(2)


if __name__ == "__main__":
    main()
