#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""楼中楼追问的发现与入队（协议层只能看到 replyCount，看不到子回复）。

为什么是这样
------------
`/v8/comment/list` 只回**顶层评论**，`tid` 参数服务端会忽略（2026-10-27 用同一条帖
复核：带 tid 与不带 tid 回的是同一批 3 条）。所以子回复的唯一信号是 **`replyCount`**：

* `state.thread_rc[cid]` = 上次动作时这一楼的 replyCount（我回完一条就 +1，提前抵掉自己的那一条）
* 现在的 replyCount 比它大 ⇒ 有人在我回复下面继续说话 → 进 `followup_queue.json`
* 真正的回填交给 `ui_followup.py`（打开详情页，点最后一条追问，界面发送）
  —— 协议层**不猜内容、不重复发**，读不到就是读不到。

用法
----
    python followup.py scan           # 扫描所有帖子，更新队列（不发任何东西）
    python followup.py list           # 看队列
    python followup.py done <cid>     # 标记某条已处理
    python followup.py sync           # 把 replyCount 记为当前基线并清空队列（升级后跑一次）
"""
from __future__ import annotations

import json
import os
import sys
import time

from huyou_client import call, load_session

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state.json")
FEEDS = os.path.join(HERE, "own_feeds.json")
QUEUE = os.path.join(HERE, "followup_queue.json")
QUEUE_MAX = 200
GAP = 8.0                      # 与运营循环同一档限速


def load(p, d):
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return d


def save(p, d):
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def scan() -> dict:
    """对比 replyCount，把「多出来的回复」写进队列。只读，不发任何东西。"""
    st = load(STATE, {}) or {}
    seen = st.get("thread_rc") or {}
    queue = {str(q["commentId"]): q for q in load(QUEUE, []) if q.get("commentId")}
    uid = str((load_session() or {}).get("user_id") or "")
    added, checked, last = [], 0, 0.0
    for f in load(FEEDS, []):
        fid = str(f.get("feedId") or "")
        if not fid:
            continue
        gap = time.time() - last
        if gap < GAP:
            time.sleep(GAP - gap)
        last = time.time()
        d = call("/v8/comment/list", {"feed_id": fid, "count": 30, "score": 0, "stpl": 1})
        if d.get("status") != 100000:
            continue
        checked += 1
        for c in ((d.get("data") or {}).get("list") or []):
            cid = str(c.get("commentId") or "")
            if not cid or str(c.get("userId") or "") == uid:
                continue
            rc = int(c.get("replyCount") or 0)
            prev = int(seen.get(cid, 0) or 0)
            if rc > prev and cid not in queue:
                queue[cid] = {"feedId": fid, "commentId": cid, "userName": c.get("userName"),
                              "content": str(c.get("content") or "")[:40], "replyCount": rc,
                              "prev": prev,
                              "at": time.strftime("%m-%d %H:%M")}
                added.append(queue[cid])
            seen[cid] = rc
    st["thread_rc"] = seen
    save(STATE, st)
    save(QUEUE, list(queue.values())[-QUEUE_MAX:])
    return {"added": len(added), "queued": len(queue), "feeds": checked, "items": added}


def sync() -> dict:
    """把每楼的 replyCount 记成当前基线，并清空队列。

    什么时候用：从旧版本升级上来、或者队列里混进了「自己的回复被当成追问」的记录。
    协议层读不到楼中楼，所以真实追问本来就只能从「基线之后的变化」发现 —— 重置基线
    不会漏掉未来的追问，只是承认历史那批没法再区分。
    """
    st = load(STATE, {}) or {}
    seen, feeds = {}, 0
    uid = str((load_session() or {}).get("user_id") or "")
    last = 0.0
    for f in load(FEEDS, []):
        fid = str(f.get("feedId") or "")
        if not fid:
            continue
        gap = time.time() - last
        if gap < GAP:
            time.sleep(GAP - gap)
        last = time.time()
        d = call("/v8/comment/list", {"feed_id": fid, "count": 30, "score": 0, "stpl": 1})
        if d.get("status") != 100000:
            continue
        feeds += 1
        for c in ((d.get("data") or {}).get("list") or []):
            cid = str(c.get("commentId") or "")
            if cid and str(c.get("userId") or "") != uid:
                seen[cid] = int(c.get("replyCount") or 0)
    st["thread_rc"] = seen
    save(STATE, st)
    old = len(load(QUEUE, []) or [])
    save(QUEUE, [])
    return {"feeds": feeds, "baseline": len(seen), "queue_cleared": old}


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "scan"
    if cmd == "scan":
        print(json.dumps(scan(), ensure_ascii=False, indent=1))
    elif cmd == "sync":
        print(json.dumps(sync(), ensure_ascii=False, indent=1))
    elif cmd == "list":
        print(json.dumps(load(QUEUE, []), ensure_ascii=False, indent=1))
    elif cmd == "done" and len(sys.argv) > 2:
        cid = str(sys.argv[2])
        q = [x for x in load(QUEUE, []) if str(x.get("commentId")) != cid]
        save(QUEUE, q)
        print("剩余", len(q))
    else:
        print("用法: followup.py scan|sync|list|done <commentId>")


if __name__ == "__main__":
    main()
