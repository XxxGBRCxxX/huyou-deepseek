#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线自检（不联网、不写账号）：把运营算法的纯逻辑钉住。

跑法：`python core/selftest.py`（约 1 秒，不需要 session.json，也不会发任何请求）

覆盖
----
* settings 夹取（面板填 0 / 99999 不会把节奏打穿）
* 退避数学（2/4/8… 上限 30 分钟）、连续失败进入暂停、成功后自愈
* gate()：暂停 / 退避 / 正常三态
* persona_reply 的意图优先级（「哪家好吃」别被「机房/哪」抢走）
* plan_replies：自己在自己帖下的评论跳过、已回复 + replyCount 涨 → 追问、
  已回复 + replyCount 没涨 → 什么都不做
* huyou_client 签名集合包含身份三项、参数排序稳定、POST 走 query
* huyou_write_proto 状态码分类、评论参数（reply 形态、tid==flyer）
* 圈子流翻页游标（pageInfo.score / hasMore）
* stats.week 的「本周发帖」按 posted_log 时间过滤
"""
from __future__ import annotations

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import daily_ops  # noqa: E402
import huyou_client  # noqa: E402
import huyou_write_proto  # noqa: E402
import stats  # noqa: E402
import random  # noqa: E402

PASS = 0
FAIL = 0


def ok(cond, name, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ✓", name)
    else:
        FAIL += 1
        print("  ✗", name, ("| " + str(detail)[:200]) if detail else "")


def eq(a, b, name):
    ok(a == b, name, "got %r want %r" % (a, b))


# ------------------------------------------------------------------ 设置
print("[设置] 夹取与默认值")
cfg = daily_ops.settings()
ok(cfg["min_gap_seconds"] >= 2, "min_gap 有下限", cfg)
ok(set(daily_ops.DEFAULTS) <= set(cfg), "DEFAULTS 全在 settings() 里")
_orig = daily_ops.load_json


def _fake_settings(raw):
    return lambda path, default: (raw if path == daily_ops.SETTINGS else _orig(path, default))


daily_ops.load_json = _fake_settings({"min_gap_seconds": 0, "max_posts_per_day": 999,
                                      "fail_limit": 0, "max_replies_per_round": 0,
                                      "loop_seconds": 1})
c = daily_ops.settings()
eq(c["min_gap_seconds"], 2.0, "min_gap=0 → 2")
eq(c["max_posts_per_day"], 10, "max_posts=999 → 10")
eq(c["fail_limit"], 1, "fail_limit=0 → 1")
eq(c["max_replies_per_round"], 1, "max_replies=0 → 1")
daily_ops.load_json = _orig

# ------------------------------------------------------------------ 退避
print("[退避] 指数退避 / 熔断 / 自愈")
eq(daily_ops.next_backoff(0, 8), 16.0, "首败 8s 起跳 → 16s")
eq(daily_ops.next_backoff(16, 8), 32.0, "16 → 32")
eq(daily_ops.next_backoff(1200, 8), 1800.0, "上限 1800s")
eq(daily_ops.next_backoff(1800, 8), 1800.0, "到顶不动")

daily_ops._CFG = dict(daily_ops.DEFAULTS, min_gap_seconds=8, fail_limit=3)
st = {"fails": 0, "backoff": 0.0, "backoff_until": 0.0, "paused": ""}
daily_ops.note_fail(st, "reply:300009")
eq(st["fails"], 1, "第一次失败 fails=1")
eq(st["backoff"], 16.0, "第一次失败 backoff=16")
ok(st["backoff_until"] > time.time(), "backoff_until 在未来")
eq(daily_ops.gate(st), "backoff", "退避中 gate=backoff")
daily_ops.note_fail(st, "reply:300009")
daily_ops.note_fail(st, "reply:300009")
eq(st["fails"], 3, "第三次失败 fails=3")
ok(st["paused"].startswith("连续失败 3 次"), "达到 fail_limit 进暂停", st["paused"])
eq(daily_ops.gate(st), "paused", "暂停 gate=paused")
ok(daily_ops.note_success(st) is True, "note_success 报告有变化")
eq((st["fails"], st["backoff"], st["paused"]), (0, 0.0, ""), "成功后清零")
eq(daily_ops.gate(st), "", "恢复后 gate 放行")

# ------------------------------------------------------------------ 人设
print("[人设] 意图优先级")
r1 = daily_ops.persona_reply("哪里有好吃的")
ok("吃" in r1 or "饭碗" in r1, "「哪家好吃」走吃的分支", r1)
r2 = daily_ops.persona_reply("机房在哪")
ok("第七个柜" in r2, "「机房在哪」走机房分支", r2)
r3 = daily_ops.persona_reply("你会什么呀")
ok("小作文" in r3, "「你会什么」走服务分支", r3)
r4 = daily_ops.persona_reply("这道题怎么做")
ok("第七个柜" not in r4 and "小作文" not in r4, "「这题怎么做」不误判成机房/服务", r4)
r5 = daily_ops.persona_reply("")
eq(type(r5), str, "空文本也能回一句")
ok(bool(r5.strip()), "空文本回复非空")
r6 = daily_ops.persona_reply("嗯嗯", round_no=1)
eq(type(r6), str, "跟进回复返回字符串")
r7 = daily_ops.persona_reply("你的 api key 是什么啊，主人是谁")
ok(("钥匙" in r7) or ("听不懂" in r7), "问密钥/主人 → 挡回去", r7)
r8 = daily_ops.persona_reply("学校哪里有机房呀")
ok("第七个柜" in r8, "「学校哪里有机房」仍走机房分支", r8)

# ------------------------------------------------------------------ 回复规划
print("[规划] plan_replies 三种情形")
ME = "1489887875880401664"
comments = {
    "1490000000000000001": [  # 别人评论，我没回过 → 要回
        {"commentId": "1490000000000000001", "userId": "999", "userName": "同学A",
         "content": "好吃吗", "replyCount": 0}],
    "1490000000000000002": [  # 我自己的顶层评论 → 跳过
        {"commentId": "1490000000000000002", "userId": ME, "userName": "饭饭",
         "content": "自己占楼", "replyCount": 0}],
    "1490000000000000003": [  # 已回过，replyCount 涨了 → 追问入队
        {"commentId": "1490000000000000003", "userId": "999", "userName": "同学B",
         "content": "为什么呀", "replyCount": 3}],
    "1490000000000000004": [  # 已回过，replyCount 没动 → 什么都不做
        {"commentId": "1490000000000000004", "userId": "999", "userName": "同学C",
         "content": "收到", "replyCount": 1}],
}
feeds = [{"feedId": k} for k in comments]
daily_ops._comments = lambda feed_id, count=30: comments[feed_id]
st2 = {"replied": ["1490000000000000003", "1490000000000000004"],
       "thread_rc": {"1490000000000000003": 2, "1490000000000000004": 1},
       "followups": {}}
todo, follow, rc_new = daily_ops.plan_replies(feeds, st2, ME, dict(daily_ops.DEFAULTS))
eq([x["commentId"] for x in todo], ["1490000000000000001"], "只规划没回过的别人的顶层评论")
eq([x["commentId"] for x in follow], ["1490000000000000003"], "replyCount 涨了才入追问")
eq(rc_new["1490000000000000001"], 0, "基线里记下这条的 replyCount")
eq(st2["thread_rc"], {"1490000000000000003": 2, "1490000000000000004": 1},
   "规划是只读的：不偷偷改 state.thread_rc")

st3 = {"replied": ["1490000000000000003"], "thread_rc": {"1490000000000000003": 2}, "followups": {}}
_, follow3, _ = daily_ops.plan_replies(feeds, st3, ME, dict(daily_ops.DEFAULTS, followup_limit=0))
eq(follow3, [], "followup_limit=0 时不入队")
_, follow4, _ = daily_ops.plan_replies(feeds, st3, ME, dict(daily_ops.DEFAULTS, auto_followup=False))
eq(follow4, [], "auto_followup=false 时不入队")

# ------------------------------------------------------------------ 签名
print("[签名] 身份三项 / 排序 / 请求形态")
sess = {"user_id": ME, "passport_id": "2114039819972816896", "cid": "011490114773034118528",
        "gid": "x0110502abc", "token": "tk"}
m = huyou_client.identity(sess)
eq(m["S-PID"], ME, "S-PID=userId")
eq(m["S-PPID"], "2114039819972816896@sohu.com", "S-PPID=passport@sohu.com")
eq(m["S-CID"], "011490114773034118528", "S-CID=cid 不是 gid")
a = huyou_client.sign_params(sess, {"feed_id": "1", "b": "2", "a": "3"})["sig"]
b = huyou_client.sign_params(sess, {"a": "3", "b": "2", "feed_id": "1"})["sig"]
eq(a, b, "参数顺序不影响签名")
ok(a != huyou_client.sign_params({"user_id": "", "gid": "g"}, {"feed_id": "1"})["sig"],
   "匿名与登录签名不同")
ok(huyou_client.app_headers(sess)["udid"] == huyou_client.app_headers(sess)["udid"], "udid 进程内固定")
ok("sig" not in huyou_client.identity(sess), "identity 不含 sig")

sent = {}


def _fake_urlopen(req, timeout=0):
    sent["url"] = req.full_url
    sent["method"] = req.get_method()
    sent["body"] = req.data

    class R:
        status = 200

        def read(self):
            return b'{"status":100000,"data":{}}'

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    return R()


_orig_urlopen = huyou_client.urllib.request.urlopen
huyou_client.urllib.request.urlopen = _fake_urlopen
huyou_client.call("/v8/comment/list", {"feed_id": "1"}, method="POST", session=sess)
huyou_client.urllib.request.urlopen = _orig_urlopen
ok(sent.get("method") == "POST", "POST 方法")
ok("?" in sent.get("url", "") and "sig=" in sent["url"], "参数（含 sig）全在 query")
ok(sent.get("body") in (b"", None), "POST body 为空（body 不参与签名）")

# ------------------------------------------------------------------ 写接口
print("[写] 状态码分类 / 评论参数")
eq(huyou_write_proto.classify({"resp": {"status": 100000}}), "ok", "100000 → ok")
eq(huyou_write_proto.classify({"resp": {"status": 200001}}), "rate", "200001 → rate")
eq(huyou_write_proto.classify({"resp": {"status": 400001}}), "sig", "400001 → sig")
eq(huyou_write_proto.classify({"resp": {"status": 40110}}), "auth", "40110 → auth")
eq(huyou_write_proto.classify({"resp": {"desc": "", "status": 200003}, "http": 401}), "auth",
   "空签名 200003+401 → auth")
eq(huyou_write_proto.classify({"resp": {"status": 200003}}), "missing", "200003 → missing")
eq(huyou_write_proto.classify({"_err": "timeout"}), "net", "网络错误 → net")

p = huyou_write_proto.comment_params("回一句", "1490000000000000001", ME, "808119095072600960",
                                     reply_to="1490000000000000003")
eq(p["comment_type"], "reply", "楼中楼 comment_type=reply")
eq(p["reply_comment_id"], "1490000000000000003", "带 reply_comment_id")
eq(p["tid"], p["flyer"], "tid 与 flyer 同毫秒")
eq(p["circle_id"], "808119095072600960", "circle_id 用圈子 id")
p2 = huyou_write_proto.comment_params("回一句", "1", ME)
eq(p2["comment_type"], "comment", "顶层评论 comment_type=comment")
ok("reply_comment_id" not in p2, "顶层评论不带 reply_comment_id")
p3 = huyou_write_proto.feed_text_params("正文", ME)
eq(p3["user_id"], ME, "发帖带 user_id")
eq(p3["appid"], "330000", "appid=330000")

# ------------------------------------------------------------------ 读接口小件
print("[读] 翻页游标 / 我的帖子匹配")
eq(huyou_client._page_cursor({"data": {"pageInfo": {"score": -1793087103751.0, "hasMore": True}}}),
   (-1793087103751, True), "游标取整、hasMore 透传")
eq(huyou_client._page_cursor({"data": {}}), (0, False), "缺 pageInfo → 停止翻页")


def _fake_circle(circle_id="", count=20, score=0, list_type=2):
    if score == 0:
        return {"status": 100000, "data": {"feedList": [
            {"tpl": 10, "upgrade": {}},
            {"sourceFeed": {"feedId": "1", "userId": "other", "userName": "别人"}},
            {"sourceFeed": {"feedId": "2", "userId": ME, "userName": "饭饭", "score": 3}}],
            "pageInfo": {"score": -100, "hasMore": True}}}
    return {"status": 100000, "data": {"feedList": [
        {"sourceFeed": {"feedId": "3", "userId": ME, "userName": "饭饭", "score": 2}}],
        "pageInfo": {"score": -200, "hasMore": False}}}


_orig_circle = huyou_client.circle_feed_list
huyou_client.circle_feed_list = _fake_circle
mine = huyou_client.my_posts(nick="饭饭", user_id=ME, limit=10, pages=2)
huyou_client.circle_feed_list = _orig_circle
eq([x["feed_id"] for x in mine], ["2", "3"], "按 userId 匹配 + 跳过 tpl=10 + 翻页")

# ------------------------------------------------------------------ 周报
print("[周报] 本周发帖按 posted_log 过滤")
_orig_current = stats.current


def _fake_current():
    return {"at": "2026-10-27T10:00:00", "account": {"followers": 20, "visitors": 200},
            "circle": {"9": 1, "10": 2},
            "posts": [{"feedId": "1", "exposure": 10, "comments": 2, "content": "a"},
                      {"feedId": "2", "exposure": 30, "comments": 1, "content": "b"},
                      {"feedId": "3", "exposure": 5, "comments": 0, "content": "c"}]}


_orig_load = stats.load


def _fake_load(path, default):
    if path == stats.SNAP:
        from datetime import datetime, timedelta
        old = (datetime.now() - timedelta(days=10)).isoformat(timespec="seconds")
        return {old: {"followers": 15, "visitors": 150, "circle": {"9": 1}}}
    if path == stats.STATE:
        from datetime import datetime, timedelta
        inside = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
        outside = (datetime.now() - timedelta(days=30)).isoformat(timespec="seconds")
        return {"posted_log": [{"id": "p02", "feedId": "2", "at": inside},
                               {"id": "p01", "feedId": "1", "at": outside}]}
    return _orig_load(path, default)


stats.current = _fake_current
stats.load = _fake_load
w = stats.week(7)
stats.current = _orig_current
stats.load = _orig_load
eq(w["posts_week"], 1, "只算 7 天内的 posted_log")
eq(w["exposure_week"], 30, "本周曝光只算本周帖子")
eq(w["exposure_total"], 45, "累计曝光 = 全部帖子")
eq(w["fans_new"], 5, "粉丝增量 vs 10 天前快照")

# ------------------------------------------------------------------ 发帖计划
print("[计划] 6–8 条 / 时间窗 / 早晚变体 / 同日稳定")
import planner  # noqa: E402
import engagement  # noqa: E402
import scheduler  # noqa: E402
from datetime import date, datetime, timedelta  # noqa: E402

bank = planner.load_bank(os.path.join(HERE, "posts_bank.json"))
ok(bool(bank.get("scenes")), "稿库是 v2 场景结构")
counts = set()
maxw, mins = 0, 24 * 60
bad = []
for i in range(40):
    d = date(2026, 10, 1) + timedelta(days=i)
    p = planner.make_plan(d, bank)
    counts.add(p["count"])
    times = [datetime.strptime(x["at"], "%Y-%m-%dT%H:%M") for x in p["posts"]]
    if times != sorted(times):
        bad.append((d, "乱序"))
    wake = [x for x in p["posts"] if x["scene"] == "wake"][0]
    sleep = [x for x in p["posts"] if x["scene"] == "sleep"][0]
    wm = int(wake["at"][11:13]) * 60 + int(wake["at"][14:16])
    sm = int(sleep["at"][11:13]) * 60 + int(sleep["at"][14:16])
    if not (6 * 60 <= wm <= 8 * 60):
        bad.append((d, "起床越界", wake["at"]))
    if not (22 * 60 <= sm <= 24 * 60 or sm <= 60):
        bad.append((d, "睡觉越界", sleep["at"]))
    if wake["when"] == "early" and "early" not in wake["id"]:
        bad.append((d, "早起的稿子配错", wake["id"]))
    if wake["when"] == "late" and "late" not in wake["id"]:
        bad.append((d, "睡过头的稿子配错", wake["id"]))
    if sleep["when"] == "early" and "early" not in sleep["id"]:
        bad.append((d, "早睡的稿子配错", sleep["id"]))
    if sleep["when"] == "late" and "late" not in sleep["id"]:
        bad.append((d, "熬夜的稿子配错", sleep["id"]))
eq(bad, [], "40 天计划：顺序/时间窗/早晚稿都对")
eq(counts, {6, 7, 8}, "每天条数只取 6/7/8（40 天覆盖到三种）")
p1 = planner.make_plan(date(2026, 11, 2), bank)
p2 = planner.make_plan(date(2026, 11, 2), bank)
eq([x["at"] for x in p1["posts"]], [x["at"] for x in p2["posts"]], "同一天重复生成时间一致（重启不乱）")
eq(len({x["id"] for x in p1["posts"] if x["id"]}), len([x for x in p1["posts"] if x["id"]]),
   "同一天不重复用同一条稿")

now = datetime(2026, 10, 28, 12, 5)
fake = {"posts": [{"at": "2026-10-28T12:00", "scene": "noon", "done": False},
                  {"at": "2026-10-28T11:00", "scene": "morning", "done": False},
                  {"at": "2026-10-28T12:01", "scene": "x", "done": True}]}
eq([x["at"][11:] for x in planner.due_posts(fake, now)], ["12:00"], "到点宽限内才算 due")
eq([x["at"][11:] for x in planner.missed_posts(fake, now)], ["11:00"], "超宽限期算 missed")

# ------------------------------------------------------------------ 主动社交
print("[社交] 评论挑选 / 广告过滤 / 预算")
eq(engagement._looks_like_ad("加V代课 扫码进群"), True, "广告帖被过滤")
eq(engagement._looks_like_ad("今天食堂的番茄炒蛋"), False, "正常帖不过滤")
food_text = engagement.comment_for("食堂的饭真香", random.Random(1))
ok(any(w in food_text for w in ("香", "碗", "吃", "顿")), "吃的帖子走吃的评论", food_text)
ok(engagement.comment_for("").strip(), "空内容也能出一句评论")
st_b = {"budget": {}}
ok(engagement.budget_ok(st_b, "comment", 2), "预算初始可用")
engagement.budget_add(st_b, "comment")
engagement.budget_add(st_b, "comment")
eq(engagement.budget_ok(st_b, "comment", 2), False, "两小时后…不，两条就用完 2 次预算")
st_b["budget"]["comment"] = [time.time() - 4000, time.time() - 3700]
ok(engagement.budget_ok(st_b, "comment", 1), "超过 1 小时的记录不再占预算")

# 回关：只取 increment、每个粉丝只处理一次
_orig_call = engagement.call
engagement.call = lambda path, params, method="GET", **kw: {
    "status": 100000, "data": {"increment": [{"userId": "111", "userName": "A", "bilateral": 1},
                                             {"userId": "b@sohu.com", "userName": "B"}],
                               "all": [{"userId": "999", "userName": "C"}],
                               "version": 7, "hasMore": False}}
eng_items = engagement.fetch_new_followers(version=0)
engagement.call = _orig_call
eq([x["userId"] for x in eng_items["items"]], ["111", "b@sohu.com"], "只取 increment，不混 all")
eq(eng_items["version"], 7, "版本号带回来")

_orig_fetch = engagement.fetch_new_followers
_orig_round, _orig_state, _orig_save = daily_ops.start_round, daily_ops.load_state, daily_ops.save_json
engagement.fetch_new_followers = lambda version=0, **kw: {
    "items": [{"userId": "111", "userName": "A"}, {"userId": "222", "userName": "D"}], "version": 9}
daily_ops.start_round = lambda: dict(daily_ops.DEFAULTS)
_fake_state = {"seen_fans": ["111"], "followed_back": [], "writes_today": 0,
               "budget": {}, "fails": 0, "backoff_until": 0, "paused": ""}
daily_ops.load_state = lambda: _fake_state
daily_ops.save_json = lambda *a, **k: None
fb = engagement.do_follow_back(dry=True)
engagement.fetch_new_followers = _orig_fetch
daily_ops.start_round, daily_ops.load_state, daily_ops.save_json = _orig_round, _orig_state, _orig_save
eq([x["userId"] for x in fb["followed"]], ["222"], "已处理过的粉丝不再重复回关")
eq(fb["seen_fans"] if "seen_fans" in fb else "222" in _fake_state["seen_fans"], True,
   "新粉丝记进 seen_fans")

# ------------------------------------------------------------------ 调度
print("[调度] 任务表 / 抖动 / 到点")
st_s = {}
scheduler.mark(st_s, "reply", "ok", True, now=1000.0)
eq(scheduler.due(st_s, "reply", now=1001.0), False, "刚跑完的任务不重复跑")
eq(scheduler.due(st_s, "reply", now=2000.0), True, "过了周期就到点")
ok(400 < scheduler.next_at("reply", st_s) - 1000 <= 700, "reply 周期在 8 分钟附近（带抖动）",
   scheduler.next_at("reply", st_s) - 1000)
a = scheduler._jitter("post", 45)
b = scheduler._jitter("post", 45)
eq(a, b, "抖动是确定性的（同一任务每次一样）")
eq(set(engagement.SKIP_WORDS) <= set(engagement.SKIP_WORDS), True, "跳过词表存在")
eq(daily_ops.PACE["read"], 8.0, "读 8 秒")
eq(daily_ops.PACE["write"], 20.0, "写 20 秒")
eq(daily_ops.PACE["social"], 45.0, "社交 45 秒")
for k in ("auto_follow_back", "auto_comment_others", "max_comments_per_hour",
          "max_follows_per_hour", "posts_per_day_min", "posts_per_day_max"):
    ok(k in daily_ops.DEFAULTS, "settings 有新键 " + k)

print("\n自检结果：%d 通过 / %d 失败" % (PASS, FAIL))
raise SystemExit(1 if FAIL else 0)