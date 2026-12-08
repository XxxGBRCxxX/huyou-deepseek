#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""运营调度器：把「发帖 / 回复评论 / 去别人帖子评论 / 回关 / 追问入队 / 快照」排成任务表。

为什么要改成 tick
----------------
老版本是「每 900 秒把 --all 全干一遍」：发帖被绑死在循环时刻上，回关和主动评论没有地方放，
而且一次突发 1 个发帖 + N 条回复，节奏很像脚本。

现在：每 `scheduler_tick_seconds`（默认 60 秒）醒一次，只看**到点**的任务：
    plan          每 30 分钟    生成/续上今天的发帖计划（6–8 条，planner.py）
    post          每 45 秒      有计划里的帖子到点就发（宽限 35 分钟，错过不补）
    reply         每 8 分钟     回自己帖子下的新评论（含楼中楼追问入队）
    comment       每 15 分钟    去圈子里的别人帖子底下留一条评论（每小时预算）
    follow_back   每 20 分钟    回关新粉丝（每小时预算）
    followup_scan 每 25 分钟    扫 replyCount，把追问记进队列（界面回填）
    feeds_refresh 每 2 小时     从圈子流刷新自己的 feedId
    snapshot      每 60 分钟    每天第一次记一次数据快照

每个任务的结果都写进 `state.tasks`（下次时间 + 上次一句人话），面板直接显示。
所有读写都过 `daily_ops.pace()`：读 8s / 写 20s / 社交 45s。

用法
----
    python scheduler.py --once          # 跑一轮：把到点（或强制）的任务各跑一次
    python scheduler.py --loop          # 常驻（服务器上用 systemd 跑这个）
    python scheduler.py --loop --dry    # 常驻但只演练、不写
    python scheduler.py --check         # 只读：今天计划 + 各任务下次时间
    python scheduler.py --plan          # 重算今天的发帖计划并打印
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import daily_ops as ops  # noqa: E402
import engagement  # noqa: E402
import followup  # noqa: E402
import planner  # noqa: E402

STATE = ops.STATE
NOW = time.time


def _jitter(name: str, every: float) -> float:
    """给每个任务加一点确定性抖动（同样的任务每次都偏同一个量，避免整点齐发）。"""
    h = int(hashlib.md5(name.encode()).hexdigest()[:6], 16) / 0xFFFFFF
    return every * (0.85 + 0.3 * h)


TASK_EVERY = {
    "plan": 1800,
    "post": 45,
    "reply": 480,
    "comment": 900,
    "follow_back": 1200,
    "followup_scan": 1500,
    "feeds_refresh": 7200,
    "snapshot": 3600,
}
TASK_ORDER = ["plan", "post", "reply", "comment", "follow_back", "followup_scan",
              "feeds_refresh", "snapshot"]


def load_tasks(st: dict) -> dict:
    return st.setdefault("tasks", {})


def next_at(name: str, st: dict) -> float:
    t = load_tasks(st).get(name) or {}
    if t.get("next"):
        return float(t["next"])
    return 0.0


def due(st: dict, name: str, now: float | None = None, force: bool = False) -> bool:
    now = now or NOW()
    if force:
        return True
    return next_at(name, st) <= now


def mark(st: dict, name: str, result: str, ok: bool = True, now: float | None = None) -> None:
    now = now or NOW()
    every = _jitter(name, TASK_EVERY.get(name, 600))
    load_tasks(st)[name] = {"last": now, "next": now + every,
                            "result": (result or "")[:80], "ok": bool(ok),
                            "at": datetime.now().strftime("%H:%M:%S")}


def _plan_due_posts(plan: dict, now: datetime, limit: int = 2) -> list:
    return planner.due_posts(plan, now)[:limit]


def run_task(name: str, st: dict, cfg: dict, dry: bool) -> dict:
    if name == "plan":
        plan = ops.ensure_plan()
        return {"plan_day": plan.get("day"), "count": plan.get("count")}

    if name == "post":
        plan = ops.ensure_plan()
        now = datetime.now()
        due = _plan_due_posts(plan, now)
        res = {"due": len(due), "posted": []}
        if not due:
            nxt = [p["at"] for p in plan.get("posts") or []
                   if not p.get("done") and not p.get("missed")]
            res["note"] = "没有到点的帖子（下一次 %s）" % (min(nxt) if nxt else "今天没有了")
            return res
        for entry in due:
            r = ops.post_planned(entry, plan, dry=dry)
            res["posted"].append(r)
            if r.get("skipped_note") or r.get("paused"):
                res["note"] = r.get("skipped_note") or r.get("paused")
                break
        return res

    if name == "reply":
        return ops.do_replies(dry=dry)

    if name == "comment":
        return engagement.do_comment_others(dry=dry, limit=1)

    if name == "follow_back":
        return engagement.do_follow_back(dry=dry, limit=3)

    if name == "followup_scan":
        return followup.scan()

    if name == "feeds_refresh":
        feeds = ops.own_feeds(refresh=True)
        return {"feeds": len(feeds)}

    if name == "snapshot":
        if st.get("snapshot_day") == ops.today():
            return {"skipped_note": "今天已经记过快照"}
        import subprocess
        p = subprocess.run([sys.executable or "python", "stats.py", "snapshot"], cwd=HERE,
                           capture_output=True, timeout=180)
        st["snapshot_day"] = ops.today()
        return {"ok": p.returncode == 0, "out": (p.stdout or b"").decode("utf-8", "ignore")[-200:]}

    return {"error": "unknown task: " + name}


def run_due(dry: bool = False, force: bool = False, only: list | None = None) -> dict:
    cfg = ops.start_round()
    st = ops.load_state()
    now = NOW()
    st["last_loop_at"] = now
    out = {"at": datetime.now().isoformat(timespec="seconds"), "dry": dry,
           "gate": ops.gate(st) or "ok", "ran": {}}
    names = only or TASK_ORDER
    for name in names:
        if only is None and not due(st, name, now, force=force):
            continue
        t0 = time.time()
        try:
            res = run_task(name, st, cfg, dry)
            ok = not (isinstance(res, dict) and res.get("errors"))
        except Exception as e:  # noqa: BLE001  单个任务炸了不许带崩调度
            res = {"error": str(e)[:200]}
            ok = False
            ops.logbus.write("system", "任务 %s 异常：%s" % (name, str(e)[:120]), ok=False)
        mark(st, name, json.dumps(res, ensure_ascii=False)[:78] if isinstance(res, dict) else str(res), ok)
        out["ran"][name] = {"ms": int((time.time() - t0) * 1000), "ok": ok, "result": res}
        ops.save_json(STATE, st)
    ops.save_json(STATE, st)
    return out


def loop(tick: int = 60, dry: bool = False) -> None:
    ops.start_round()
    ops.ensure_plan()
    while True:
        t0 = time.time()
        try:
            print(json.dumps(run_due(dry=dry), ensure_ascii=False), flush=True)
        except Exception as e:  # noqa: BLE001
            ops.logbus.write("system", "调度 tick 异常：%s" % str(e)[:120], ok=False)
            print(json.dumps({"error": str(e)[:200]}, ensure_ascii=False), flush=True)
        time.sleep(max(5.0, tick - (time.time() - t0)))


def show_check() -> dict:
    cfg = ops.start_round()
    st = ops.load_state()
    plan = ops.ensure_plan()
    now = datetime.now()
    return {"now": now.strftime("%Y-%m-%dT%H:%M"), "gate": ops.gate(st) or "ok",
            "counts": {"posts_today": st.get("posts_today"), "writes_today": st.get("writes_today"),
                       "fails": st.get("fails"), "paused": st.get("paused") or ""},
            "plan": {"day": plan.get("day"), "count": plan.get("count"),
                     "posts": [{"at": p["at"][11:], "scene": p["label"], "done": bool(p.get("done")),
                                "when": p.get("when")} for p in plan.get("posts") or []]},
            "due_now": [p["at"] for p in planner.due_posts(plan, now)],
            "missed": [p["at"] for p in planner.missed_posts(plan, now)],
            "tasks": {k: {"next_in": max(0, int(next_at(k, st) - NOW())),
                          "result": (st.get("tasks", {}).get(k) or {}).get("result", "")}
                      for k in TASK_ORDER},
            "cfg": {k: cfg.get(k) for k in ("max_posts_per_day", "max_comments_per_hour",
                                            "max_follows_per_hour", "min_gap_seconds")}}


def main() -> None:
    ap = argparse.ArgumentParser(description="狐友运营调度器")
    ap.add_argument("--once", action="store_true", help="把所有到点任务跑一次（默认行为）")
    ap.add_argument("--loop", action="store_true", help="常驻调度（服务器上用这个）")
    ap.add_argument("--dry", action="store_true", help="演练：只读，不写入")
    ap.add_argument("--check", action="store_true", help="只读：打印今日计划与任务表")
    ap.add_argument("--plan", action="store_true", help="重算今天的计划")
    ap.add_argument("--tick", type=int, default=0, help="tick 间隔（秒），默认取 settings.loop_seconds")
    a = ap.parse_args()

    if a.plan:
        plan = ops.ensure_plan(force=True)
        print(json.dumps(plan, ensure_ascii=False, indent=1))
        return
    if a.check:
        print(json.dumps(show_check(), ensure_ascii=False, indent=1))
        return
    if a.loop:
        tick = a.tick or int(ops.settings().get("loop_seconds") or 60)
        loop(tick=max(15, tick), dry=a.dry)
        return
    print(json.dumps(run_due(dry=a.dry, force=True), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
