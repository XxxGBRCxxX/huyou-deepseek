#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""狐友账号/圈子统计（供周报、面板与快照用）

统计口径
--------
* 账号：粉丝 / 关注 / 访客（`/330000/v8/userapi/user/show`，带 `profile_user_id`）
* 自己的帖子：逐条 `/v7/feeds/show` 取 `exposureCount`、`commentCount`
* 圈子：`/v8/circle/feed/list` 翻页（游标是 `data.pageInfo.score`，负数），
  与上次快照比 →「本周新帖数」「本周新增曝光」
* 本周发帖：`state.posted_log` 里的 `{id, feedId, at}`（daily_ops 写），
  没有就退回「最近 3 条」（老数据兼容）

快照文件 `snapshots.json`
    {"<iso时间>": {"followers": n, "visitors": n, "posts_exposure": n,
                   "circle": {"<feedId>": exposure}}}
保留最近 30 条；面板折线图直接读这个文件。

用法
----
    python stats.py current      # 当前统计（不写快照）
    python stats.py snapshot     # 记录一次快照
    python stats.py week         # 本周统计（对比 7 天内最早的一份快照）
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timedelta

from huyou_client import _page_cursor, call, circle_feed_list, load_session

HERE = os.path.dirname(os.path.abspath(__file__))
SNAP = os.path.join(HERE, "snapshots.json")
FEEDS = os.path.join(HERE, "own_feeds.json")
STATE = os.path.join(HERE, "state.json")
CIRCLE_ID = "808119095072600960"
GAP = 2.0                      # 统计是连发读请求，给自己留 2 秒，别撞 411000

_last = 0.0


def _wait() -> None:
    global _last
    gap = time.time() - _last
    if gap < GAP:
        time.sleep(GAP - gap)
    _last = time.time()


def load(path: str, default):
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def save(path: str, data) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def account() -> dict:
    s = load_session()
    uid = str(s.get("user_id") or "")
    if not uid:
        return {"followers": 0, "follows": 0, "visitors": 0, "name": "", "error": "session.json 缺 user_id"}
    _wait()
    d = call("/330000/v8/userapi/user/show", {"profile_user_id": uid})
    data = d.get("data") or {}
    if not data:
        return {"followers": 0, "follows": 0, "visitors": 0, "name": "",
                "error": "status=%s %s" % (d.get("status"), d.get("desc") or d.get("_err") or "")}
    return {"followers": int(data.get("followerCount") or 0),
            "follows": int(data.get("followCount") or 0),
            "visitors": int(data.get("visitorCount") or 0),
            "name": data.get("userName", "")}


def own_posts() -> list:
    out = []
    for f in load(FEEDS, []):
        fid = f.get("feedId")
        if not fid:
            continue
        _wait()
        d = call("/v7/feeds/show", {"feed_id": str(fid)})
        sf = ((d.get("data") or {}).get("sourceFeed") or {})
        if not sf:
            continue
        out.append({"feedId": str(fid),
                    "exposure": int(sf.get("exposureCount") or 0),
                    "comments": int(sf.get("commentCount") or 0),
                    "content": str(sf.get("content") or "")[:24]})
    return out


def circle_now(pages: int = 2, count: int = 50) -> dict:
    """圈子最新流里能看到的 feedId → 曝光。翻页用 `pageInfo.score` 游标（实测）。"""
    seen, score = {}, 0
    for _ in range(max(1, int(pages))):
        _wait()
        d = circle_feed_list(circle_id=CIRCLE_ID, count=count, score=score, list_type=2)
        if d.get("status") != 100000:
            break
        lst = ((d.get("data") or {}).get("feedList") or [])
        for it in lst:
            sf = it.get("sourceFeed") or {}
            fid = sf.get("feedId")
            if fid:
                seen[str(fid)] = int(sf.get("exposureCount") or 0)
        nxt, more = _page_cursor(d)
        if not lst or not more or not nxt or nxt == score:
            break
        score = nxt
    return seen


def current() -> dict:
    return {"at": datetime.now().isoformat(timespec="seconds"),
            "account": account(), "posts": own_posts(), "circle": circle_now()}


def snapshot() -> dict:
    cur = current()
    snaps = load(SNAP, {})
    if not cur["account"].get("followers") and not cur["posts"]:
        return {"snapshot_at": "", "keys": len(snaps), "skipped": True,
                "why": cur["account"].get("error") or "读不到账号数据，未写入快照"}
    snaps[cur["at"]] = {"followers": cur["account"]["followers"],
                        "visitors": cur["account"]["visitors"],
                        "posts_exposure": sum(p["exposure"] for p in cur["posts"]),
                        "circle": cur["circle"]}
    for k in sorted(snaps)[:-30]:
        snaps.pop(k, None)
    save(SNAP, snaps)
    return {"snapshot_at": cur["at"], "keys": len(snaps)}


def week(days: int = 7) -> dict:
    cur = current()
    snaps = load(SNAP, {})
    cutoff = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    past = {k: v for k, v in snaps.items() if k <= cutoff}
    base = snaps[sorted(past)[-1]] if past else (snaps[sorted(snaps)[0]] if snaps else None)
    base_at = sorted(past)[-1] if past else (sorted(snaps)[0] if snaps else "")

    posts = cur["posts"]
    total_exposure = sum(p["exposure"] for p in posts)
    state = load(STATE, {})
    log = [x for x in (state.get("posted_log") or []) if isinstance(x, dict) and x.get("feedId")]
    since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    week_ids = {str(x["feedId"]) for x in log if str(x.get("at") or "") >= since}
    if not week_ids:                                  # 老数据没有 posted_log：退回最近 3 条
        week_ids = {p["feedId"] for p in posts[:3]}
    week_exposure = sum(p["exposure"] for p in posts if p["feedId"] in week_ids)

    circle = cur["circle"]
    new_circle, new_circle_exposure = 0, 0
    if base:
        old = set((base.get("circle") or {}).keys())
        new_ids = [fid for fid in circle if fid not in old]
        new_circle = len(new_ids)
        new_circle_exposure = sum(circle[fid] for fid in new_ids)

    def delta(key: str) -> int:
        if not base:
            return 0
        return int(cur["account"].get(key, 0) or 0) - int(base.get(key, 0) or 0)

    return {"at": cur["at"],
            "account": cur["account"],
            "fans_new": delta("followers"),
            "visitors_new": delta("visitors"),
            "posts_total": len(posts),
            "posts_week": len(week_ids),
            "comments_total": sum(p["comments"] for p in posts),
            "exposure_week": week_exposure,
            "exposure_total": total_exposure,
            "circle_posts_week": new_circle,
            "circle_exposure_week": new_circle_exposure,
            "has_base": bool(base),
            "base_at": base_at}


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "current"
    if cmd == "snapshot":
        print(json.dumps(snapshot(), ensure_ascii=False))
    elif cmd == "week":
        print(json.dumps(week(), ensure_ascii=False, indent=1))
    else:
        cur = current()
        cur["circle"] = {"count": len(cur["circle"]),
                         "exposure": sum(cur["circle"].values())}
        print(json.dumps(cur, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
