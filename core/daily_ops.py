#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""狐友正式运营循环（2026-10-27 重写：一轮 O(帖子数) 次请求、开关全部生效、熔断真退避）

能力
----
* 发帖：每天 1–2 条（`max_posts_per_day`），从 `posts_bank.json` 轮换，发过的打标记
* 回复：只回复**自己帖子**下的顶层评论，每条评论最多回一次（`state.replied` 去重）
* 楼中楼追问：`/v8/comment/list` 读不到楼中楼（`tid` 参数被服务端忽略，实测），
  所以只能用 `replyCount` 的增量发现「我回复之后对方又说了话」→ 记进
  `followup_queue.json`，由 `ui_followup.py` 走界面回（协议层不猜、不重复发）
* 安全：`min_gap_seconds` 控速（读写统一）、连续 `fail_limit` 次失败进暂停、
  失败后指数退避（`backoff`/`backoff_until`）、每日写上限 `max_writes_per_day`

用法
----
    python daily_ops.py --check            # 只读：打印本轮会回哪些评论，不发任何东西
    python daily_ops.py --once             # 跑一轮（回复 + 按当日额度发帖）
    python daily_ops.py --once --dry       # 跑一轮但不真的写入（只看计划）
    python daily_ops.py --reply            # 只回复
    python daily_ops.py --post 1           # 只发 1 条
    python daily_ops.py --loop 900 --all   # 每 15 分钟一轮（面板「启动循环」用这个）
    python daily_ops.py --resume           # 解除暂停 + 清退避

状态（`state.json`）
--------------------
    day / posts_today / writes_today   当天计数（跨日自动清零）
    replied[]                          已回过的 commentId（去重，保留 800 条）
    thread_rc{commentId: replyCount}   上次看到的 replyCount，用于发现楼中楼追问
    followups{commentId: n}            某一楼已跟进次数（≤ followup_limit）
    posted[] / posted_log[]            发过的稿库 id / 发帖记录（含 feedId 与时间，周报用）
    fails / backoff / backoff_until    连续失败次数、当前退避秒数、退避到什么时候
    paused / paused_at                 暂停原因（`--resume` 或面板「解除暂停」清掉）
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import time
from datetime import datetime, timedelta

from huyou_client import call, load_session, my_posts
import logbus
import model
from huyou_write_proto import comment, post_text

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state.json")
SETTINGS = os.path.join(HERE, "settings.json")
FEEDS_CACHE = os.path.join(HERE, "own_feeds.json")
POSTS_BANK = os.path.join(HERE, "posts_bank.json")
EMOJI = os.path.join(HERE, "emoji_codes.json")
QUEUE = os.path.join(HERE, "followup_queue.json")
PLAN = os.path.join(HERE, "plan_today.json")

CIRCLE_ID = "808119095072600960"

#: settings.json 缺项时的默认值（一次读、全程用，改面板即时生效到下一轮）
DEFAULTS = {
    "auto_reply": True, "auto_post": True, "auto_followup": True,
    "auto_follow_back": True, "auto_comment_others": True, "auto_dm": False,
    "max_posts_per_day": 8, "max_writes_per_day": 60, "max_replies_per_round": 6,
    "max_comments_per_hour": 2, "max_follows_per_hour": 6,
    "posts_per_day_min": 6, "posts_per_day_max": 8,
    "min_gap_seconds": 8, "fail_limit": 3, "followup_limit": 2,
    "circle_id": CIRCLE_ID, "persona_name": "饭饭鲸溟月", "loop_seconds": 60,
    "model_polish": False,
}
BACKOFF_CEILING = 1800.0

_CFG: dict = {}
_MIN_GAP: float = 8.0
_last_call = 0.0
_last_kind: dict = {}

#: 不同动作的最小间隔（秒）：读接口便宜、写接口贵、社交动作最贵
PACE = {"read": 8.0, "write": 20.0, "social": 45.0}


# ------------------------------------------------------------------ 配置 / 状态
def load_json(path: str, default):
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def save_json(path: str, data) -> None:
    """原子写：先写临时文件再 os.replace，面板同时读也不会读到半个 json。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _num(v, default, lo, hi, cast=float):
    try:
        n = cast(v)
    except (TypeError, ValueError):
        return cast(default)
    return max(lo, min(hi, n))


def settings() -> dict:
    """settings.json + DEFAULTS，数值项夹到合理区间（面板填错也不会把节奏打穿）。"""
    raw = load_json(SETTINGS, {}) or {}
    c = dict(DEFAULTS)
    c.update({k: v for k, v in raw.items() if k in DEFAULTS})
    c["max_posts_per_day"] = _num(c["max_posts_per_day"], 2, 0, 10, int)
    c["max_writes_per_day"] = _num(c["max_writes_per_day"], 40, 0, 400, int)
    c["max_replies_per_round"] = _num(c["max_replies_per_round"], 6, 1, 60, int)
    c["min_gap_seconds"] = _num(c["min_gap_seconds"], 8, 2, 600)
    c["fail_limit"] = _num(c["fail_limit"], 3, 1, 20, int)
    c["followup_limit"] = _num(c["followup_limit"], 2, 0, 10, int)
    c["circle_id"] = str(c["circle_id"] or CIRCLE_ID)
    return c


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def load_state() -> dict:
    st = load_json(STATE, {}) or {}
    st.setdefault("replied", [])
    st.setdefault("followups", {})
    st.setdefault("thread_rc", {})
    st.setdefault("posted", [])
    st.setdefault("posted_log", [])
    st.setdefault("dm_replied", [])
    st.setdefault("followed_back", [])
    st.setdefault("seen_fans", [])
    st.setdefault("commented", {})
    st.setdefault("budget", {})
    st.setdefault("tasks", {})
    st.setdefault("fans_version", 0)
    st.setdefault("fails", 0)
    st.setdefault("backoff", 0.0)
    st.setdefault("backoff_until", 0.0)
    st.setdefault("paused", "")
    st.setdefault("paused_at", 0.0)
    st.setdefault("writes_today", 0)
    st.setdefault("posts_today", 0)
    if st.get("day") != today():
        st.update({"day": today(), "posts_today": 0, "writes_today": 0})
    return st


def start_round() -> dict:
    """读配置、初始化限速基准（每轮开头调一次）。"""
    global _CFG, _MIN_GAP
    _CFG = settings()
    _MIN_GAP = float(_CFG["min_gap_seconds"])
    return _CFG


def pace(kind: str = "read") -> None:
    """按动作类型限速。读 8s / 写 20s / 社交 45s，且互相之间也不会挤在一起。"""
    global _last_call
    need = max(PACE.get(kind, 8.0), _MIN_GAP if kind == "read" else 0.0)
    last = max(_last_call, _last_kind.get(kind, 0.0))
    gap = time.time() - last
    if gap < need:
        time.sleep(need - gap)
    now = time.time()
    _last_call = now
    _last_kind[kind] = now


def _wait() -> None:
    """读请求限速（老名字，保留给已有调用）。"""
    pace("read")


# ------------------------------------------------------------------ 熔断 / 退避
def gate(st: dict, now: float | None = None) -> str:
    """返回本轮能否开工：'' 可以；'paused' / 'backoff' 跳过。"""
    now = time.time() if now is None else now
    if st.get("paused"):
        return "paused"
    if float(st.get("backoff_until") or 0) > now:
        return "backoff"
    return ""


def note_success(st: dict) -> bool:
    """成功一次就自愈；返回是否真的清掉了退避/暂停（面板据此写一条日志）。"""
    changed = bool(st.get("fails") or st.get("backoff_until") or st.get("paused"))
    st.update({"fails": 0, "backoff": 0.0, "backoff_until": 0.0, "paused": "", "paused_at": 0.0})
    return changed


def next_backoff(cur: float, base: float, ceiling: float = BACKOFF_CEILING) -> float:
    """指数退避：base → 2×base → 4×base …… 上限 ceiling。"""
    cur = float(cur or 0)
    nxt = cur * 2 if cur > 0 else base * 2
    return float(min(max(base, nxt), ceiling))


def note_fail(st: dict, reason: str, now: float | None = None) -> None:
    now = time.time() if now is None else now
    base = float(_CFG.get("min_gap_seconds") or 8)
    st["fails"] = int(st.get("fails") or 0) + 1
    st["backoff"] = next_backoff(st.get("backoff") or 0, base)
    st["backoff_until"] = now + float(st["backoff"])
    if st["fails"] >= int(_CFG.get("fail_limit") or 3):
        st["paused"] = "连续失败 %d 次：%s" % (st["fails"], (reason or "未知")[:80])
        st["paused_at"] = now


# ------------------------------------------------------------------ 人设回复
def _emoji(kind: str) -> str:
    data = load_json(EMOJI, {})
    pool = (data.get("by_mood") or {}).get(kind) or data.get("all") or []
    return "[%s]" % random.choice(pool) if pool else ""


#: (正则, 回复池) —— 顺序即优先级：先安全（问密钥/问是不是 AI）→ 再具体（吃的、问候、夸）→ 最后泛问句
RULES: list[tuple[str, list[str]]] = [
    (r"api[\s_-]?key|密钥|令牌|密码|主人|机器人|是不是\s*ai|是不是ai|哪个模型|gpt",
     ["唔，本鲸是条鱼，不是机器人，家里的钥匙也不外借。[狗头]",
      "唔…这种问题本鲸听不懂，尾巴当场打了个问号。[流汗]"]),
    (r"吃|饭|食堂|饿|零食|外卖|面|蛋|菜|奶茶",
     ["说到吃的本鲸就精神了，你说的是哪家？{e}",
      "唔，本鲸的饭碗刚洗好，正合适聊这个。{e}"]),
    (r"你好|嗨|哈喽|在吗|在不在|hi\b", ["唔，本鲸在的，刚在机房偷吃 token，被你逮到了。{e}"]),
    (r"可爱|勤劳|喜欢|萌|好看|厉害|牛|强", ["唔…被夸了，尾巴有点翘，别再说了，再夸就翘到天上去。{e}"]),
    (r"机房|教学楼|学校|位置|哪栋|几楼|在哪", ["唔，机房在教学楼群最里边那栋，本鲸守第七个柜，靠窗第二个。{e}"]),
    (r"会什么|能做什么|介绍|接单|帮忙|修电脑|干嘛的|做什么的",
     ["唔，本鲸会写小作文、起标题、陪聊、修那种「重启一下就好」的电脑。只收饭。{e}"]),
    (r"哈哈|笑死|hh+|233|嘿嘿", ["嘿嘿，被你看出来了，碗里最后一口饭是留给尾巴的。{e}"]),
    (r"[?？]|吗|怎么|为什么|什么|多少|几", ["让本鲸想想……唔，大概是这么回事，尾巴说它同意。{e}"]),
]
_RULES = [(re.compile(p), pool) for p, pool in RULES]
_TAIL = [("唔，本鲸收到啦，摸头。", "开心"), ("唔，看到了，谢谢你呀。", "开心")]


def persona_reply(text: str, round_no: int = 0) -> str:
    """按内容挑人设回复；round_no>0 表示这是楼中楼里的跟进（更短、更接话）。"""
    t = text or ""
    e_kind = "开心"
    if round_no > 0:
        if re.search(r"[?？]|吗|怎么|为什么", t):
            return random.choice(["唔，让本鲸想想……大概是这么回事，尾巴说它同意。" + _emoji("开心"),
                                  "唔…这个问题有点难，本鲸得先扒两口饭再说。" + _emoji("饥饿")])
        return random.choice(["嗯嗯，本鲸听着呢，你继续说。" + _emoji("开心"),
                              "唔，收到，尾巴摇了一下。" + _emoji("撒娇")])
    for rx, pool in _RULES:
        m = rx.search(t)
        if m:
            pick = random.choice(pool)
            kind = "饥饿" if rx.pattern.startswith("吃") else ("吐槽" if "机房" in rx.pattern else "开心")
            return pick.format(e=_emoji(kind))
    pick, e_kind = random.choice(_TAIL)
    return pick + _emoji(e_kind)


# ------------------------------------------------------------------ 帖子列表
def own_feeds(refresh: bool = False, cfg: dict | None = None, st: dict | None = None) -> list:
    """自己的 feedId 列表。

    缓存（`own_feeds.json`）+ 圈子最新流里按 `userId`（拿不到才按昵称）捞到的合并，
    新的在前、上限 40 条。刷新失败不影响缓存（协议读挂了也要能继续回复老帖）。
    """
    cfg = cfg or _CFG or settings()
    cached = [f for f in load_json(FEEDS_CACHE, []) if f.get("feedId")]
    if not refresh:
        return cached
    s = load_session()
    found = []
    try:
        found = my_posts(nick=str(cfg.get("persona_name") or ""),
                         user_id=str(s.get("user_id") or ""),
                         limit=20, circle_id=str(cfg["circle_id"]), pages=2)
    except Exception as e:  # noqa: BLE001
        logbus.write("system", "刷新帖子列表失败：%s" % str(e)[:60], ok=False)
    merged, seen = [], set()
    for f in found + cached:
        fid = str(f.get("feedId") or "")
        if not fid or fid in seen:
            continue
        seen.add(fid)
        merged.append({"feedId": fid, "content": str(f.get("content") or "")[:40],
                       "at": f.get("at") or datetime.now().isoformat(timespec="seconds")})
    merged.sort(key=lambda x: x["feedId"], reverse=True)
    merged = merged[:40]
    if found:
        save_json(FEEDS_CACHE, merged)
        logbus.write("system", "帖子列表刷新：流里 %d 条，合计 %d 条" % (len(found), len(merged)))
    return merged


def _comments(feed_id: str, count: int = 30) -> list:
    """顶层评论一次拿全（`tid` 会被服务端忽略，别指望它取楼中楼）。"""
    _wait()
    d = call("/v8/comment/list", {"feed_id": feed_id, "count": count, "score": 0, "stpl": 1})
    if d.get("status") != 100000:
        last = str(d.get("status") or d.get("_err") or "?")
        logbus.write("system", "读评论失败 feed=%s status=%s" % (feed_id, last), ok=False)
        return []
    return (d.get("data") or {}).get("list") or []


# ------------------------------------------------------------------ 核心：回复
def plan_replies(feeds: list, st: dict, uid: str, cfg: dict) -> tuple[list, list, dict]:
    """纯规划：返回 (要回的顶层评论, 要记进队列的追问, 新的 replyCount 基线)。

    ＊只读：不动 `st`（`--check` / `--dry` 跑完不许改变基线，否则真追问会被悄悄吃掉）；
    ＊基线由调用方在**真的发了**之后合并回 state。
    """
    todo, follow = [], []
    replied = set(str(x) for x in st.get("replied") or [])
    thread_rc = dict(st.get("thread_rc") or {})
    followups = st.get("followups") or {}
    for f in feeds:
        fid = str(f["feedId"])
        for c in _comments(fid):
            cid = str(c.get("commentId") or "")
            if not cid:
                continue
            rc = int(c.get("replyCount") or 0)
            prev = int(thread_rc.get(cid, 0) or 0)
            author = str(c.get("userId") or "")
            if author == uid:                      # 我自己写的顶层评论（帖子正文的评论），跳过
                thread_rc[cid] = rc
                continue
            if cid in replied:
                # 我回过这楼；replyCount 又涨了 = 对方在我回复下继续说话。
                # 顶层列表读不到楼中楼，只能入队交给界面回（协议不猜内容）。
                if rc > prev and cfg.get("auto_followup") and int(followups.get(cid, 0)) < int(cfg["followup_limit"]):
                    follow.append({"feed": fid, "commentId": cid, "userName": c.get("userName"),
                                   "content": str(c.get("content") or "")[:40],
                                   "replyCount": rc, "prev": prev})
                thread_rc[cid] = rc
                continue
            todo.append({"feed": fid, "commentId": cid, "userId": author,
                         "userName": c.get("userName"), "content": str(c.get("content") or ""),
                         "replyCount": rc})
            thread_rc[cid] = rc
    return todo, follow, thread_rc


def enqueue_followups(items: list, cfg: dict, st: dict) -> int:
    """把追问写进 followup_queue.json（ui_followup.py 消费），同一评论去重。"""
    if not items:
        return 0
    q = [x for x in load_json(QUEUE, []) if x.get("commentId")]
    have = {str(x.get("commentId")) for x in q}
    n = 0
    now = datetime.now().strftime("%m-%d %H:%M")
    for it in items:
        cid = str(it["commentId"])
        if cid in have:
            continue
        q.append({"feedId": it["feed"], "commentId": cid, "userName": it.get("userName"),
                  "content": it.get("content"), "replyCount": it.get("replyCount"),
                  "prev": it.get("prev"), "at": now})
        have.add(cid)
        n += 1
    save_json(QUEUE, q[-200:])
    for it in items:
        st["followups"][str(it["commentId"])] = int(st["followups"].get(str(it["commentId"]), 0)) + 1
    logbus.write("reply", "楼中楼追问入队 %d 条（界面回，协议读不到楼中楼）" % n)
    return n


def do_replies(check_only: bool = False, dry: bool = False, refresh: bool = True) -> dict:
    global _CFG
    cfg = start_round()
    st = load_state()
    out = {"feeds": 0, "planned": [], "replied": [], "followups_queued": 0,
           "skipped": 0, "errors": [], "dry": dry, "check": check_only}
    if not check_only and not cfg.get("auto_reply"):
        out["skipped_note"] = "auto_reply 关闭"
        save_json(STATE, st)
        return out
    if not check_only:
        why = gate(st)
        if why:
            out["skipped_note"] = "暂停/退避中（%s）" % why
            save_json(STATE, st)
            return out
        _maybe_snapshot(st)

    feeds = own_feeds(refresh=refresh, cfg=cfg, st=st)
    out["feeds"] = len(feeds)
    if not feeds:
        out["errors"].append("own_feeds.json 为空：先刷新帖子列表（面板「重导帖子」或 own_feeds 手填）")
        save_json(STATE, st)
        return out

    s = load_session()
    uid = str(s.get("user_id") or "")
    if not uid:
        out["errors"].append("session.json 缺 user_id：先跑 refresh_token.py")
        save_json(STATE, st)
        return out

    todo, follow, rc_new = plan_replies(feeds, st, uid, cfg)
    out["planned"] = [{"feed": x["feed"], "to": x["userName"],
                       "said": x["content"][:24], "replyCount": x["replyCount"]} for x in todo]
    if follow:
        if check_only or dry:
            out["followups_queued"] = 0
            out["followups_pending"] = len(follow)
        else:
            out["followups_queued"] = enqueue_followups(follow, cfg, st)
            rc_new = st.get("thread_rc") or rc_new

    if check_only:
        save_json(STATE, st)          # check 只落 last_loop_at，不动基线
        return out
    if dry:                                  # 演练：只算文案，不写 state、不改 replied
        limit = int(cfg["max_replies_per_round"])
        for x in todo[:limit]:
            base = persona_reply(x["content"], round_no=0)
            text = model.polish(base, "reply", context=x["content"]) if cfg.get("model_polish") else base
            out["replied"].append({"to": x["userName"], "dry": True, "text": text[:30]})
            logbus.write("reply", "[演练] 会回 %s：%s → %s" % (x["userName"], x["content"][:20], text[:20]))
        save_json(STATE, st)
        return out
    st["thread_rc"] = rc_new

    limit = int(cfg["max_replies_per_round"])
    stop_all = False
    for x in todo[:limit]:
        if stop_all:
            break
        if int(st.get("writes_today", 0)) >= int(cfg["max_writes_per_day"]):
            out["errors"].append("达到今日写上限 %d" % cfg["max_writes_per_day"])
            break
        base = persona_reply(x["content"], round_no=0)
        text = model.polish(base, "reply", context=x["content"]) if cfg.get("model_polish") else base
        pace("write")
        # 注意：comment/post_text 的 `dry` 默认是 True（只出计划），真发必须显式 dry=False
        r = comment(x["feed"], text, reply_to=x["commentId"],
                    circle_id=str(cfg["circle_id"]), dry=False)
        ok = _ok(r)
        out["replied"].append({"to": x["userName"], "ok": ok, "resp": (r.get("resp") or {})})
        logbus.write("reply", "回复 %s：%s → %s" % (x["userName"], x["content"][:20], "OK" if ok else "失败"), ok)
        if ok:
            st["replied"] = sorted(set(st.get("replied") or []) | {x["commentId"]})
            # 我这条回复本身会让 replyCount +1；先记上，之后涨的才是对方的追问
            st["thread_rc"][x["commentId"]] = int(x["replyCount"]) + 1
            st["writes_today"] = int(st.get("writes_today", 0)) + 1
            if note_success(st):
                logbus.write("system", "写入恢复正常，退避/暂停已清除")
        else:
            _st = (r.get("resp") or {}).get("status") or r.get("kind") or r.get("http")
            note_fail(st, "reply:%s" % (_st,))
            out["errors"].append("reply:%s" % (_st,))
            if st.get("paused"):
                out["paused"] = st["paused"]
                logbus.write("system", "已暂停：" + st["paused"], ok=False)
                stop_all = True

    st["replied"] = sorted(set(st.get("replied") or []))[-800:]
    save_json(STATE, st)
    return out


def _ok(r: dict) -> bool:
    resp = r.get("resp") or {}
    return isinstance(resp, dict) and resp.get("status") == 100000


# ------------------------------------------------------------------ 发帖
def do_posts(limit: int = 1, dry: bool = False) -> dict:
    cfg = start_round()
    st = load_state()
    out = {"posted": [], "dry": dry}
    if not cfg.get("auto_post"):
        out["skipped_note"] = "auto_post 关闭"
        save_json(STATE, st)
        return out
    why = gate(st)
    if why and not dry:
        out["skipped_note"] = "暂停/退避中（%s）" % why
        save_json(STATE, st)
        return out

    quota = max(0, min(int(limit), int(cfg["max_posts_per_day"]) - int(st.get("posts_today", 0))))
    if int(st.get("writes_today", 0)) >= int(cfg["max_writes_per_day"]):
        out["skipped_note"] = "达到今日写上限"
        save_json(STATE, st)
        return out
    bank = [b for b in (load_json(POSTS_BANK, []) or []) if b.get("id") and b.get("text")]
    used = set(st.get("posted") or [])
    left = [b for b in bank if b.get("id") not in used]
    if quota and not left:
        out["skipped_note"] = "稿库已用完（%d 条全发过），补充 posts_bank.json" % len(bank)

    if dry:                                   # 演练：只算文案，不写 state、不占稿
        for b in left[:quota]:
            text = model.polish(b["text"], "post") if cfg.get("model_polish") else b["text"]
            out["posted"].append({"id": b["id"], "dry": True, "text": text[:40]})
            logbus.write("post", "[演练] 会发 %s：%s" % (b["id"], text[:24]))
        save_json(STATE, st)
        return out

    for b in left[:quota]:
        text = model.polish(b["text"], "post") if cfg.get("model_polish") else b["text"]
        pace("write")
        r = post_text(text, circle_id=str(cfg["circle_id"]), dry=False)
        resp = r.get("resp") or {}
        ok = isinstance(resp, dict) and resp.get("status") == 100000
        if ok:
            fid = str((resp.get("data") or {}).get("newFeedId") or "")
            st["posts_today"] = int(st.get("posts_today", 0)) + 1
            st["writes_today"] = int(st.get("writes_today", 0)) + 1
            st["posted"] = sorted(set(st.get("posted") or []) | {b["id"]})
            if not fid:                        # 回包里没 id：去圈子流里按内容认一次
                for p in my_posts(nick=str(cfg.get("persona_name") or ""),
                                  user_id=str(load_session().get("user_id") or ""),
                                  limit=5, circle_id=str(cfg["circle_id"]), pages=1):
                    if p.get("content", "").strip()[:20] == text.strip()[:20]:
                        fid = p["feed_id"]
                        break
            st.setdefault("posted_log", []).append(
                {"id": b["id"], "feedId": fid, "at": datetime.now().isoformat(timespec="seconds")})
            st["posted_log"] = st["posted_log"][-50:]
            if fid:
                cached = [f for f in load_json(FEEDS_CACHE, []) if f.get("feedId") != fid]
                save_json(FEEDS_CACHE, ([{"feedId": fid, "content": b["text"][:40]}] + cached)[:40])
            out["posted"].append({"id": b["id"], "feedId": fid})
            logbus.write("post", "发帖 %s：%s" % (fid or "?", text[:24]), True)
            note_success(st)
        else:
            note_fail(st, "post:" + str(resp.get("status") or r.get("http")))
            out.setdefault("errors", []).append(str(resp or r)[:120])
            logbus.write("post", "发帖失败：%s" % str(resp or r)[:60], ok=False)
            if st.get("paused"):
                out["paused"] = st["paused"]
                break
        save_json(STATE, st)
    save_json(STATE, st)
    return out


# ------------------------------------------------------------------ 每日计划（planner.py）
def load_plan() -> dict:
    return load_json(PLAN, {}) or {}


def save_plan(plan: dict) -> None:
    save_json(PLAN, plan)


def ensure_plan(force: bool = False) -> dict:
    """保证有「今天」的发帖计划（跨日/首次/计划坏了才重算）。"""
    import planner
    from datetime import date
    cfg = _CFG or settings()
    plan = load_plan()
    if not force and plan.get("day") == date.today().isoformat() and plan.get("posts"):
        return plan
    plan = planner.make_plan(date.today(), planner.load_bank(POSTS_BANK),
                             seed="huyou", force_count=None)
    # 条数按面板设置夹一下（用户口径 6–8）
    lo, hi = int(cfg.get("posts_per_day_min", 6)), int(cfg.get("posts_per_day_max", 8))
    plan["count"] = max(lo, min(hi, len(plan["posts"])))
    now = datetime.now()
    for p in plan["posts"]:
        try:
            at = datetime.strptime(p["at"], "%Y-%m-%dT%H:%M")
        except (KeyError, ValueError):
            continue
        if at + timedelta(minutes=35) < now:          # 生成时就已经过点的，标「错过」而不是「待发」
            p["missed"] = True
    save_plan(plan)
    logbus.write("system", "生成今日发帖计划：%d 条（%s）" % (plan["count"], plan["day"]))
    return plan


def post_planned(entry: dict, plan: dict | None = None, dry: bool = False) -> dict:
    """按计划里的那一条发帖；成功就把它标记 done（写回 plan_today.json）。"""
    cfg = _CFG or settings()
    st = load_state()
    out = {"scene": entry.get("scene"), "label": entry.get("label"), "at": entry.get("at"),
           "id": entry.get("id"), "dry": dry, "ok": False}
    if not cfg.get("auto_post") and not dry:
        out["skipped_note"] = "auto_post 关闭"
        return out
    if not dry:
        why = gate(st)
        if why:
            out["skipped_note"] = "暂停/退避中（%s）" % why
            return out
        if int(st.get("writes_today", 0)) >= int(cfg["max_writes_per_day"]):
            out["skipped_note"] = "达到今日写上限"
            return out
    text = str(entry.get("text") or "")
    if not text:
        out["errors"] = ["这一条没有文案"]
        return out
    if cfg.get("model_polish"):
        text = model.polish(text, "post")
    out["text"] = text
    if dry:
        out["ok"] = True
        out["dry"] = True
        return out
    pace("write")
    r = post_text(text, circle_id=str(cfg["circle_id"]), dry=False)
    resp = r.get("resp") or {}
    ok = isinstance(resp, dict) and resp.get("status") == 100000
    out["ok"] = ok
    out["resp"] = resp
    if ok:
        fid = str((resp.get("data") or {}).get("newFeedId") or "")
        out["feedId"] = fid
        st["posts_today"] = int(st.get("posts_today", 0)) + 1
        st["writes_today"] = int(st.get("writes_today", 0)) + 1
        st.setdefault("posted_log", []).append(
            {"id": entry.get("id"), "scene": entry.get("scene"), "feedId": fid,
             "at": datetime.now().isoformat(timespec="seconds")})
        st["posted_log"] = st["posted_log"][-50:]
        note_success(st)
        p = plan if plan is not None else load_plan()
        for x in (p.get("posts") or []):
            if x.get("at") == entry.get("at") and x.get("scene") == entry.get("scene"):
                x["done"] = True
                x["feedId"] = fid
        save_plan(p)
        if fid:
            cached = [f for f in load_json(FEEDS_CACHE, []) if f.get("feedId") != fid]
            save_json(FEEDS_CACHE, ([{"feedId": fid, "content": text[:40]}] + cached)[:40])
        logbus.write("post", "发帖[%s] %s：%s" % (entry.get("label"), fid, text[:24]), True)
    else:
        note_fail(st, "post:" + str(resp.get("status")))
        logbus.write("post", "发帖失败[%s]：%s" % (entry.get("label"), str(resp or r)[:60]), ok=False)
    save_json(STATE, st)
    return out


# ------------------------------------------------------------------ 快照
def _maybe_snapshot(st: dict) -> None:
    """每天第一次跑循环时记一次快照（供折线图与周报做增量）。"""
    if st.get("snapshot_day") == today():
        return
    try:
        import subprocess
        import sys as _sys
        subprocess.run([_sys.executable or "python", "stats.py", "snapshot"],
                       cwd=HERE, capture_output=True, timeout=180)
        st["snapshot_day"] = today()
        save_json(STATE, st)
    except Exception:
        pass


# ------------------------------------------------------------------ 入口
def one_round(a) -> dict:
    cfg = start_round()
    st = load_state()
    now = time.time()
    st["last_loop_at"] = now
    save_json(STATE, st)
    res = {"at": datetime.now().isoformat(timespec="seconds"), "cfg": {
        "min_gap": cfg["min_gap_seconds"], "max_posts_per_day": cfg["max_posts_per_day"],
        "max_writes_per_day": cfg["max_writes_per_day"], "fail_limit": cfg["fail_limit"]}}
    if a.check:
        res["check"] = do_replies(check_only=True, refresh=not a.no_refresh)
        return res
    if gate(st):
        res["paused"] = st.get("paused") or ""
        res["backoff_until"] = st.get("backoff_until")
        res["skipped"] = gate(st)
        return res
    if a.reply or a.all:
        res["reply"] = do_replies(dry=a.dry, refresh=not a.no_refresh)
    if a.post or a.all:
        res["post"] = do_posts(a.post or 1, dry=a.dry)
    return res


def main() -> None:
    ap = argparse.ArgumentParser(description="狐友运营循环")
    ap.add_argument("--check", action="store_true", help="只读：打印待回复清单")
    ap.add_argument("--reply", action="store_true", help="只做回复")
    ap.add_argument("--post", type=int, default=0, help="只发 n 条（按计划之外，手动补发）")
    ap.add_argument("--all", action="store_true", help="回复 + 按当日额度发帖")
    ap.add_argument("--once", action="store_true", help="跑一轮调度（到点任务各一次）")
    ap.add_argument("--loop", type=int, default=0, help="常驻调度，每 N 秒 tick（0 = 只跑一轮）")
    ap.add_argument("--dry", action="store_true", help="演练：走完整流程但不写入")
    ap.add_argument("--no-refresh", action="store_true", help="不刷新帖子列表（省一次读请求）")
    ap.add_argument("--resume", action="store_true", help="解除暂停并清退避")
    a = ap.parse_args()

    if a.resume:
        st = load_state()
        st.update({"paused": "", "paused_at": 0.0, "fails": 0, "backoff": 0.0, "backoff_until": 0.0})
        save_json(STATE, st)
        logbus.write("system", "运营循环：已解除暂停并清退避")
        print(json.dumps({"resumed": True}, ensure_ascii=False))
        return

    # 没有显式单选动作时，交给调度器（发帖按计划、回关/评论区评论也归它）
    if not (a.check or a.reply or a.post):
        import scheduler
        if a.loop and a.loop > 0:
            scheduler.loop(tick=max(15, a.loop), dry=a.dry)
        else:
            print(json.dumps(scheduler.run_due(dry=a.dry, force=True), ensure_ascii=False, indent=1))
        return

    if a.check:
        print(json.dumps(do_replies(check_only=True, refresh=not a.no_refresh),
                         ensure_ascii=False, indent=1))
        return

    res = {}
    if a.reply:
        res["reply"] = do_replies(dry=a.dry, refresh=not a.no_refresh)
    if a.post:
        res["post"] = do_posts(a.post, dry=a.dry)
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
