#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日发帖计划（纯逻辑，零网络、零文件）：几点发、发哪条、按时间说人话。

规则（用户 2026-10-27 定的）
--------------------------
* 每天 **6–8 条**：起床 / 早饭 / 上午 / 中午 / 下午 / 傍晚 / 睡觉 七段；
  随机加一条「夜宵/摸鱼」= 8 条，随机省掉「下午」或「傍晚」= 6 条，其余 7 条。
* 起床 **6:00–8:00 随机**：6 点档说「起太早了」，快到 8 点档说「睡过头了」。
* 睡觉 **22:00–次日 01:00 随机**：22 点档说「早睡」，0 点以后说「熬夜了」。
* 同一天的计划用日期做随机种子 ⇒ 进程重启/多机部署算出来的时间一致，
  不会因为重启把今天已经发过的时段打乱。
* 时间窗互相不重叠，且严格递增（睡觉那条可以落到第二天凌晨）。

用法
----
    from planner import make_plan
    plan = make_plan(date(2026, 10, 28), bank)     # bank = posts_bank.json 的内容
    plan["posts"]        # [{id, scene, at:"2026-10-28T06:37", label, when, text}]
    plan["count"]        # 6 / 7 / 8
"""
from __future__ import annotations

import json
import os
import random
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
BANK = os.path.join(HERE, "posts_bank.json")

#: 场景顺序（也是「一天里的先后」）；(起, 止) 是相对当天 0 点的分钟数
SCENES = [
    ("wake", "起床", None, None),          # 单独算：6:00–8:00 随机
    ("breakfast", "早饭", None, None),     # 起床之后 40–70 分钟
    ("morning", "上午", 9 * 60 + 30, 11 * 60 + 0),
    ("noon", "中午", 11 * 60 + 40, 12 * 60 + 40),
    ("afternoon", "下午", 14 * 60 + 30, 16 * 60 + 0),
    ("evening", "傍晚", 17 * 60 + 30, 19 * 60 + 0),
    ("sleep", "睡觉", 22 * 60 + 0, 25 * 60 + 0),   # 25:00 = 次日 01:00
]
SCENE_LABEL = {k: v for k, v, _, _ in SCENES}
OPTIONAL_SCENES = ("afternoon", "evening")
EXTRA_SCENE = "extra"

BASE = 7          # 七个基础时段
MIN_POSTS = 6
MAX_POSTS = 8


def _hm(minutes: int) -> str:
    return "%02d:%02d" % (minutes // 60 % 24, minutes % 60)


def _at(day: date, minutes: int) -> datetime:
    return datetime(day.year, day.month, day.day) + timedelta(minutes=minutes)


def pick_text(bank: dict, scene: str, when: str, rng: random.Random, used: set | None = None) -> dict:
    """从稿库里挑一条：优先「条件变体」（early/late）→ 通用；跳过用过的 id。"""
    used = used or set()
    pools = (bank.get("scenes") or {})
    items = pools.get(scene) or []
    if scene == EXTRA_SCENE:
        items = bank.get("extras") or []
    cand = [x for x in items if isinstance(x, dict) and x.get("text")]
    if not cand:
        cand = [x for x in (bank.get("generic") or []) if isinstance(x, dict) and x.get("text")]
    if not cand:
        return {"id": "", "text": "", "when": when}
    tagged = [x for x in cand if str(x.get("when") or "") == when]
    plain = [x for x in cand if not x.get("when")]
    # 有明确条件（early/late）时**只用对应变体**：6 点起太早不能配到「睡过头」的稿子
    if when in ("early", "late") and tagged:
        fresh = [x for x in tagged if x.get("id") not in used]
        return rng.choice(fresh or tagged)
    fresh = [x for x in plain if x.get("id") not in used]
    pool = fresh or plain or cand
    return rng.choice(pool)


def make_plan(day: date, bank: dict | None = None, seed: str | None = None,
              force_count: int | None = None) -> dict:
    """生成一天的完整发帖计划（不写文件、不联网）。"""
    bank = bank if isinstance(bank, dict) else load_bank()
    rng = random.Random("%s|%s" % (seed or "huyou", day.isoformat()))
    used: set = set()

    # 起床：6:00–8:00 之间，但分三段取，保证「起太早」「睡过头」都真的会出现
    roll = rng.random()
    if roll < 0.40:
        wake = 6 * 60 + rng.randint(0, 55)          # 6:00–6:55 起太早
    elif roll < 0.80:
        wake = 6 * 60 + rng.randint(56, 109)        # 6:56–7:49 正常
    else:
        wake = 6 * 60 + rng.randint(110, 120)       # 7:50–8:00 睡过头
    wake_when = "early" if wake < 7 * 60 else ("late" if wake >= 7 * 60 + 50 else "")
    breakfast = min(wake + rng.randint(40, 70), 9 * 60 + 10)

    minutes = {"wake": wake, "breakfast": breakfast}
    for key, _, lo, hi in SCENES[2:]:
        minutes[key] = rng.randint(lo, hi)
    # 严格递增：中午/下午/傍晚错开就够；这里再做一次兜底
    last = breakfast
    for key in ("morning", "noon", "afternoon", "evening"):
        minutes[key] = max(minutes[key], last + rng.randint(45, 90))
        last = minutes[key]

    count = force_count or rng.choice([BASE, BASE, BASE, MAX_POSTS, MIN_POSTS])
    count = max(MIN_POSTS, min(MAX_POSTS, count))
    scenes = [k for k, *_ in SCENES]
    if count == MIN_POSTS:
        scenes.remove(rng.choice(OPTIONAL_SCENES))
    elif count == MAX_POSTS:
        scenes.append(EXTRA_SCENE)
        minutes[EXTRA_SCENE] = rng.choice([15 * 60 + 30, 20 * 60 + 30, 23 * 60 + 10])

    posts = []
    for key in scenes:
        when = wake_when if key == "wake" else ("early" if key == "sleep" and minutes[key] < 23 * 60
                                                else ("late" if key == "sleep" and minutes[key] >= 24 * 60 else ""))
        if key == EXTRA_SCENE:
            when = ""
        pick = pick_text(bank, key, when, rng, used)
        if pick.get("id"):
            used.add(pick["id"])
        dt = _at(day, minutes[key])
        posts.append({"scene": key, "label": SCENE_LABEL.get(key, "加餐" if key == EXTRA_SCENE else key),
                      "at": dt.strftime("%Y-%m-%dT%H:%M"), "when": when,
                      "id": str(pick.get("id") or ""), "text": str(pick.get("text") or ""),
                      "done": False, "feedId": ""})
    posts.sort(key=lambda x: x["at"])
    return {"day": day.isoformat(), "generated_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "count": len(posts), "posts": posts}


def due_posts(plan: dict, now: datetime | None = None, grace_min: int = 35) -> list:
    """到点（含宽限期内）还没发的帖子。超过宽限期就跳过 —— 不补发一串过期文案。"""
    now = now or datetime.now()
    out = []
    for p in plan.get("posts") or []:
        if p.get("done"):
            continue
        try:
            at = datetime.strptime(p["at"], "%Y-%m-%dT%H:%M")
        except (KeyError, ValueError):
            continue
        if at <= now <= at + timedelta(minutes=grace_min):
            out.append(p)
    return out


def missed_posts(plan: dict, now: datetime | None = None, grace_min: int = 35) -> list:
    """已经错过宽限期、还没发的（面板要如实显示「错过了」，不假装发过）。"""
    now = now or datetime.now()
    out = []
    for p in plan.get("posts") or []:
        if p.get("done"):
            continue
        try:
            at = datetime.strptime(p["at"], "%Y-%m-%dT%H:%M")
        except (KeyError, ValueError):
            continue
        if at + timedelta(minutes=grace_min) < now:
            out.append(p)
    return out


def load_bank(path: str = BANK) -> dict:
    if not os.path.exists(path):
        return {"version": 2, "scenes": {}, "extras": [], "generic": []}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {"version": 2, "scenes": {}, "extras": [], "generic": []}
    if isinstance(data, list):                      # 兼容老稿库（纯数组）
        return {"version": 1, "scenes": {}, "extras": [], "generic": data}
    return data


if __name__ == "__main__":
    import sys
    d = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date.today()
    print(json.dumps(make_plan(d), ensure_ascii=False, indent=1))
