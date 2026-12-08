#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""主动社交动作：回关新粉丝、去别人的帖子底下评论（协议层写接口，已实测）。

两条纪律
--------
1. **不猜接口**：回关读的是实测可用的 `/330000/v6/user_relations/follow/increment`
   （参数 `count / version / queryType`，返回 `increment` / `all` / `decrement` / `version`）；
   粉丝列表 `/v5/user_relations/followers` 目前回 `200001 System error`，**不要**拿它当主路。
2. **不装作成功**：每一条评论/关注都按回包 `status==100000` 判，失败就进熔断计数；
   预算（每小时评论数、每小时关注数）用滚动时间窗记在 `state.budget` 里。

用法
----
    import engagement
    engagement.do_follow_back(dry=True)      # 演练：只打印会关注谁
    engagement.do_comment_others(dry=False)  # 真发一条评论
"""
from __future__ import annotations

import json
import random
import re
import time
from datetime import datetime

import daily_ops as ops
from huyou_client import call, circle_feed_list, load_session
from huyou_write_proto import comment, follow

FOLLOW_INCREMENT = "/330000/v6/user_relations/follow/increment"

#: 一看就是广告/引流/求互关的帖子，不去评论（评论了也无意义，还容易被当成号贩子）
SKIP_WORDS = ("加V", "加v", "私聊", "代课", "代考", "兼职", "刷单", "贷款", "二维码", "进群", "租房",
              "出售", "转让", "招聘", "扫码", "http", "www.", "求关注", "互粉", "互关")

COMMENT_RULES = [
    (r"吃|饭|食堂|饿|外卖|面|蛋|菜|奶茶|零食",
     ["看着就香，本鲸的碗已经端好了。{e}", "这顿看着比本鲸今天的强，羡慕三秒。{e}",
      "在哪吃的？本鲸明天就去排队。{e}"]),
    (r"考试|复习|作业|论文|实验|上课|老师|期末|绩点",
     ["加油，本鲸的尾巴替你在旁边摇。{e}", "看到这个词本鲸血压就上来了，但还是祝你顺利。{e}",
      "同款痛苦，抱一下。{e}"]),
    (r"下雨|天气|冷|热|风|雪|太阳",
     ["今天这天气，本鲸差点在路上变成鱼干。{e}", "出门记得带伞，本鲸昨天就吃了这个亏。{e}",
      "这种天最适合待在机房。{e}"]),
    (r"猫|狗|鸟|兔|同学|室友",
     ["好可爱，本鲸尾巴当场停住。{e}", "它看你的眼神好像有话要说。{e}",
      "这种遇到就不要错过，多看两眼。{e}"]),
    (r"困|累|睡|熬夜|起|早|晚",
     ["本鲸也是，眼睛已经不听使唤了。{e}", "撑住，回去就躺平。{e}",
      "这条本鲸太懂了，抱一下尾巴。{e}"]),
    (r"图书馆|自习|机房|上课|教学楼|操场|宿舍",
     ["熟悉的地方，本鲸常驻第七个柜子那边。{e}", "这个点人应该不少吧。{e}",
      "路过的时候本鲸会多看一眼。{e}"]),
]
_GENERIC = ["唔，看到了，本鲸来留个脚印。{e}", "这条本鲸喜欢，点个赞。{e}",
            "路过，尾巴打个招呼。{e}", "说得挺对的，本鲸记下了。{e}"]


# ------------------------------------------------------------------ 预算
def budget_ok(st: dict, key: str, limit: int, window: float = 3600.0, now: float | None = None) -> bool:
    now = now or time.time()
    hits = [t for t in (st.get("budget", {}).get(key) or []) if now - float(t) < window]
    st.setdefault("budget", {})[key] = hits
    return len(hits) < int(limit)


def budget_add(st: dict, key: str, now: float | None = None) -> None:
    now = now or time.time()
    b = st.setdefault("budget", {})
    b[key] = [t for t in (b.get(key) or []) if now - float(t) < 3600.0] + [now]


# ------------------------------------------------------------------ 回关
def fetch_new_followers(version: int = 0, count: int = 20, query_type: int = 1) -> dict:
    """读「新增关注」列表。返回 {items, version, hasMore}；读失败回空表（不猜）。

    只取 `increment`（自上次 version 以来新增的粉丝），不再混 `all` —— 混进来会每次都重扫
    全量粉丝，既浪费请求也容易重复关注。
    """
    ops.pace("read")
    d = call(FOLLOW_INCREMENT, {"count": count, "version": version, "queryType": query_type})
    if d.get("status") != 100000:
        return {"items": [], "version": version, "error": "%s %s" % (d.get("status"), d.get("desc") or "")}
    data = d.get("data") or {}
    items, seen = [], set()
    for it in (data.get("increment") or []):
        uid = str(it.get("userId") or "").strip()
        if not uid or uid in seen:
            continue
        seen.add(uid)
        items.append({"userId": uid, "userName": str(it.get("userName") or ""),
                      "bilateral": it.get("bilateral"),
                      "createTime": str(it.get("createTime") or "")})
    return {"items": items, "version": int(data.get("version") or version),
            "hasMore": bool(data.get("hasMore"))}


def do_follow_back(dry: bool = False, limit: int = 5) -> dict:
    """回关新粉丝（每个粉丝只处理一次；邮箱形态 userId 记下不发）。

    注意：`follow/increment` 里的 `bilateral` 值语义没验清楚（实测同一个人在不同接口
    取值不一致：有 1 也有 2），所以**不拿它当「已互关」判据**，只按 `seen_fans` 去重 +
    `followed_back` 记账；重复关注最多是一条失败回包，不会取关任何人。
    """
    cfg = ops.start_round()
    st = ops.load_state()
    out = {"checked": 0, "followed": [], "skipped": [], "errors": [], "dry": dry}
    if not dry and not cfg.get("auto_follow_back", True):
        out["skipped_note"] = "auto_follow_back 关闭"
        return out
    if not dry:
        why = ops.gate(st)
        if why:
            out["skipped_note"] = "暂停/退避中（%s）" % why
            return out
    data = fetch_new_followers(version=int(st.get("fans_version") or 0))
    if data.get("error"):
        out["errors"].append("读新增关注失败：" + data["error"][:80])
        ops.logbus.write("system", "读新增关注失败：" + data["error"][:80], ok=False)
        return out
    done = set(st.get("followed_back") or [])
    seen_fans = set(st.get("seen_fans") or [])
    me = str(load_session().get("user_id") or "")
    for it in data["items"]:
        if len(out["followed"]) >= limit:
            break
        uid = it["userId"]
        if uid == me or uid in done or uid in seen_fans:
            continue
        seen_fans.add(uid)
        if "@" in uid:                     # 老账号 userId 是邮箱形态：关注接口不认，别硬发
            out["skipped"].append({"userId": uid, "why": "邮箱形态 userId"})
            continue
        out["checked"] += 1
        if dry:
            out["followed"].append({"userId": uid, "userName": it["userName"], "dry": True,
                                    "bilateral": it.get("bilateral")})
            continue
        if int(st.get("writes_today", 0)) >= int(cfg["max_writes_per_day"]):
            out["errors"].append("达到今日写上限")
            break
        if not budget_ok(st, "follow", int(cfg.get("max_follows_per_hour", 6))):
            out["skipped_note"] = "本小时关注预算用完"
            break
        ops.pace("social")
        r = follow(uid, dry=False)
        ok = (r.get("resp") or {}).get("status") == 100000
        out["followed"].append({"userId": uid, "userName": it["userName"], "ok": ok,
                                "resp": (r.get("resp") or {})})
        ops.logbus.write("system", "回关 %s（%s）→ %s" % (it["userName"], uid, "OK" if ok else "失败"), ok)
        if ok:
            done.add(uid)
            st["writes_today"] = int(st.get("writes_today", 0)) + 1
            budget_add(st, "follow")
            ops.note_success(st)
        else:
            ops.note_fail(st, "follow:" + str((r.get("resp") or {}).get("status")))
            out["errors"].append("follow:%s" % ((r.get("resp") or {}).get("status"),))
            if st.get("paused"):
                out["paused"] = st["paused"]
                break
    st["followed_back"] = sorted(done)[-500:]
    st["seen_fans"] = sorted(seen_fans)[-2000:]
    if not dry:                                  # 演练不许推进版本号/去重集，否则真跑会漏人
        st["fans_version"] = data.get("version", 0)
        ops.save_json(ops.STATE, st)
    return out


# ------------------------------------------------------------------ 去别人帖子下评论
def _looks_like_ad(text: str) -> bool:
    t = text or ""
    return any(w.lower() in t.lower() for w in SKIP_WORDS)


def fetch_candidates(cfg: dict | None = None, pages: int = 2) -> list:
    """圈子最新流里的「可评论」候选：真帖、不是自己的、不是广告、内容够长。"""
    cfg = cfg or ops.settings()
    me = str(load_session().get("user_id") or "")
    out, score = [], 0
    for _ in range(max(1, int(pages))):
        ops.pace("read")
        d = circle_feed_list(circle_id=str(cfg["circle_id"]), count=30, score=score, list_type=2)
        if d.get("status") != 100000:
            break
        data = d.get("data") or {}
        for it in (data.get("feedList") or []):
            sf = it.get("sourceFeed") or {}
            fid = str(sf.get("feedId") or "")
            content = str(sf.get("content") or "").strip()
            if not fid or str(sf.get("userId") or "") == me:
                continue
            if bool(sf.get("anonymous")):
                continue
            if len(content) < 8 or _looks_like_ad(content):
                continue
            out.append({"feedId": fid, "userId": str(sf.get("userId") or ""),
                        "userName": str(sf.get("userName") or ""), "content": content,
                        "exposure": int(sf.get("exposureCount") or 0),
                        "comments": int(sf.get("commentCount") or 0),
                        "score": int(sf.get("score") or 0)})
        pi = data.get("pageInfo") or {}
        try:
            nxt = int(float(pi.get("score") or 0))
        except (TypeError, ValueError):
            nxt = 0
        if not pi.get("hasMore") or not nxt or nxt == score:
            break
        score = nxt
    return out


def comment_for(text: str, rng: random.Random | None = None) -> str:
    rng = rng or random.Random()
    for pat, pool in COMMENT_RULES:
        if re.search(pat, text or ""):
            pick = rng.choice(pool)
            break
    else:
        pick = rng.choice(_GENERIC)
    e = ops._emoji("开心") if rng.random() < 0.45 else ""
    return pick.format(e=e)


def do_comment_others(dry: bool = False, limit: int = 1) -> dict:
    """去别人的帖子底下留一条评论（同一帖 7 天内只评一次）。"""
    cfg = ops.start_round()
    st = ops.load_state()
    out = {"candidates": 0, "commented": [], "skipped_note": "", "errors": [], "dry": dry}
    if not dry and not cfg.get("auto_comment_others", True):
        out["skipped_note"] = "auto_comment_others 关闭"
        return out
    if not dry:
        why = ops.gate(st)
        if why:
            out["skipped_note"] = "暂停/退避中（%s）" % why
            return out
        if int(st.get("writes_today", 0)) >= int(cfg["max_writes_per_day"]):
            out["skipped_note"] = "达到今日写上限"
            return out
        if not budget_ok(st, "comment", int(cfg.get("max_comments_per_hour", 2))):
            out["skipped_note"] = "本小时评论预算用完"
            return out
    cands = fetch_candidates(cfg)
    out["candidates"] = len(cands)
    if not cands:
        out["skipped_note"] = "圈子流里没有合适的帖子"
        return out
    seen = st.get("commented") or {}
    now = time.time()
    week = 7 * 86400
    fresh = [c for c in cands
             if now - float(seen.get(c["feedId"], 0) or 0) > week]
    if not fresh:
        out["skipped_note"] = "候选帖都评论过了"
        return out
    rng = random.Random(datetime.now().strftime("%Y%m%d%H%M"))
    # 优先：评论少的（更像「第一次被看见」）、曝光中等（不至于石沉大海）
    fresh.sort(key=lambda c: (c["comments"], c["score"]))
    picked = fresh[:max(1, min(6, len(fresh)))]
    for c in rng.sample(picked, min(limit, len(picked))):
        text = comment_for(c["content"], rng)
        if not dry:
            if not budget_ok(st, "comment", int(cfg.get("max_comments_per_hour", 2))):
                break
            ops.pace("social")
            r = comment(c["feedId"], text, circle_id=str(cfg["circle_id"]), dry=False)
            ok = (r.get("resp") or {}).get("status") == 100000
            out["commented"].append({"feedId": c["feedId"], "to": c["userName"],
                                     "ok": ok, "text": text,
                                     "resp": (r.get("resp") or {})})
            ops.logbus.write("system", "评论 %s 的帖子：%s → %s"
                             % (c["userName"], c["content"][:16], "OK" if ok else "失败"), ok)
            if ok:
                seen[c["feedId"]] = now
                st["commented"] = {k: v for k, v in seen.items() if now - float(v) < 30 * 86400}
                st["writes_today"] = int(st.get("writes_today", 0)) + 1
                budget_add(st, "comment")
                ops.note_success(st)
            else:
                ops.note_fail(st, "comment:" + str((r.get("resp") or {}).get("status")))
                out["errors"].append("comment:%s" % ((r.get("resp") or {}).get("status"),))
                if st.get("paused"):
                    out["paused"] = st["paused"]
                    break
        else:
            out["commented"].append({"feedId": c["feedId"], "to": c["userName"],
                                     "text": text, "dry": True})
        ops.save_json(ops.STATE, st)
    ops.save_json(ops.STATE, st)
    return out


if __name__ == "__main__":
    import sys
    dry = "--dry" in sys.argv
    print(json.dumps({"follow_back": do_follow_back(dry=dry),
                      "comment": do_comment_others(dry=dry)}, ensure_ascii=False, indent=1)[:3000])
