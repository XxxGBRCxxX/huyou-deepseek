#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""狐友客户端（读）：匿名签名打底，登录态从 session.json 注入。

session.json（登录后由 refresh_token.py / login_dump.py 生成）：
    {
      "user_id": "1489887875880401664",        # 狐友 userId（S-PID / log_user_id）
      "passport_id": "2114039819972816896",    # 搜狐通行证 id（S-PPID = 它 + "@sohu.com"）
      "token": "eyJ...",
      "cid": "011490114773034118528",
      "gid": "x0110502...",
      "udid": "e41edadb-...1792928728090",     # 设备指纹，**整个进程复用同一份**
      "name": "饭饭鲸溟月"
    }

签名口径（2026-10-25 抓包实证，读写同一套）
    sig = md5( "".join("%s=%s" % (k, m[k]) for k in sorted(m)) + "1m0960g2530s03t3" )
    签名集合 m = 业务参数 + flyer + appid=330000 + app_key_vs=6.23.1
                 + S-PID(userId) + S-PPID(passportId@sohu.com) + S-CID(cid)
    参数一律放 **query**（POST 也一样，body 留空；放 JSON body 不参与签名）
    头：p-appid=110502 / s-vs=6.23.1 / s-pid / s-ppid / s-cid / gid / token / udid …

历史遗留：`appid=330009 / 6.24.0 / salt=iRdd30902004306B` 那套是后台（hy-open-admin）的，
对内容服务会回 `400001 sig check fail`，仅保留 `sign()` 给老的命令行工具用，不要再用在新代码里。
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

APPID = "330009"            # 后台那套（只给 sign() 兼容用）
APP_VERSION = "6.24.0"
SALT_LEGACY = "iRdd30902004306B"
P_APPID = "110510"
ANON_GID = "x099980109ee1d55274a9e40c00069c4998f61d30f85"
BASE = "https://cs-ol.sns.sohu.com"
HERE = os.path.dirname(os.path.abspath(__file__))
SESSION_PATH = os.path.join(HERE, "session.json")

#: 内容服务（读写共用）的签名盐与版本，实证见 docs/协议写接口-打通记录.md
SALT = "1m0960g2530s03t3"
S_VS = "6.23.1"
P_APPID_APP = "110502"

#: 河南工业大学圈
CIRCLE_ID = "808119095072600960"

#: 进程内固定设备指纹：每次请求换 udid 会被风控当成串设备（2026-10-25 踩过）
_UDID = ""


def _device_udid(s: dict) -> str:
    global _UDID
    if not _UDID:
        _UDID = str(s.get("udid") or "") or (str(uuid.uuid4()) + str(int(time.time() * 1000)))
    return _UDID


def load_session() -> dict:
    if os.path.exists(SESSION_PATH):
        with open(SESSION_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_session(d: dict) -> None:
    tmp = SESSION_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SESSION_PATH)


def sign(params: dict) -> str:
    """老（后台 330009）签名，仅供仍在使用它的离线工具；内容接口请用 `call()`。"""
    parts = ["%s=%s" % (k, params[k]) for k in sorted(params)]
    return hashlib.md5(("".join(parts) + SALT_LEGACY).encode("utf-8")).hexdigest()


def _md5(x: str) -> str:
    return hashlib.md5(x.encode("utf-8")).hexdigest()


def identity(s: dict) -> dict:
    """签名集合里的三个身份项（读接口匿名时 S-CID 用 gid）。"""
    gid = s.get("gid") or ANON_GID
    m = {"S-CID": s.get("cid") or gid}
    if s.get("user_id"):
        m["S-PID"] = str(s["user_id"])
    ppid = s.get("s_ppid") or (s.get("passport_id") and (str(s["passport_id"]) + "@sohu.com"))
    if ppid:
        m["S-PPID"] = str(ppid)
    return m


def app_headers(s: dict) -> dict:
    """App 请求头（抓包逐字对齐；缺一个就可能 300009/40110）。"""
    gid = s.get("gid") or ANON_GID
    cid = s.get("cid") or gid
    h = {
        "real_ip": "10.0.2.15", "rip": "10.0.2.15",
        "s-avs": S_VS, "s-cid": cid, "gid": gid, "s-nw": "wifi",
        "user-agent": "Dalvik/2.1.0 (Linux; U; Android 12; 24031PN0DC Build/1a71c37.0)",
        "p-appid": s.get("p_appid") or P_APPID_APP,
        "s-dv": s.get("s_dv", "24031PN0DC"), "s-sd": s.get("s_sd", "273"),
        "udid": _device_udid(s), "s-vd": s.get("s_vd", "Xiaomi"),
        "s-hw": s.get("s_hw", "1092*1920"), "s-vs": S_VS, "s-to": "",
        "s-push": "xiaomi", "appid": "330000", "s-os": s.get("s_os", "12"),
    }
    if s.get("user_id"):
        h["s-pid"] = str(s["user_id"])
    ppid = s.get("s_ppid") or (s.get("passport_id") and (str(s["passport_id"]) + "@sohu.com"))
    if ppid:
        h["s-ppid"] = str(ppid)
    if s.get("token"):
        h["token"] = s["token"]
    return h


def sign_params(s: dict, biz: dict) -> dict:
    """业务参数 + 身份三项 → 排序拼接签名；返回带 sig 的完整参数表（不含 appid/flyer）。"""
    m = dict(biz)
    m.update(identity(s))
    out = dict(biz)
    out["sig"] = _md5("".join("%s=%s" % (k, m[k]) for k in sorted(m)) + SALT)
    return out


def call(path: str, params: dict, method: str = "GET", session: dict | None = None,
         extra_headers: dict | None = None, timeout: int = 15, base: str = BASE) -> dict:
    """发一个已签名的请求（参数一律进 query，POST body 为空）。session 为空就读 session.json。"""
    s = load_session() if session is None else session
    flyer = str(int(time.time() * 1000))
    p = dict(params)
    if s.get("user_id"):
        p.setdefault("log_user_id", str(s["user_id"]))
    p.update(flyer=flyer, appid="330000", app_key_vs=S_VS)
    p = sign_params(s, p)
    headers = app_headers(s)
    if extra_headers:
        headers.update(extra_headers)
    url = base + path + "?" + urllib.parse.urlencode(p)
    req = urllib.request.Request(url, data=(b"" if method.upper() == "POST" else None),
                                 headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw, code = r.read().decode("utf-8", "ignore"), r.status
    except urllib.error.HTTPError as e:
        raw, code = e.read().decode("utf-8", "ignore"), e.code
    except Exception as e:  # noqa: BLE001
        return {"_err": str(e)}
    try:
        d = json.loads(raw)
    except Exception:  # noqa: BLE001
        return {"_http": code, "_raw": raw[:400]}
    if isinstance(d, dict):
        d["_http"] = code
        return d
    return {"_http": code, "_raw": raw[:400]}


# ─────────────────────────── 读 ───────────────────────────
def feed_show(feed_id: str, session: dict | None = None) -> dict:
    return call("/v7/feeds/show", {"feed_id": str(feed_id)}, session=session)


def comment_list(feed_id: str, count: int = 20, score: int = 0, stpl: int = 1,
                 session: dict | None = None) -> dict:
    """顶层评论列表。注意：`tid` 参数服务端**会忽略**（2026-10-27 实测同一批 3 条），
    楼中楼只能靠 `replyCount` 的变化感知，别再用 tid 取子回复。"""
    return call("/v8/comment/list",
                {"feed_id": str(feed_id), "count": count, "score": score, "stpl": stpl},
                session=session)


def circle_feed_list(circle_id: str = CIRCLE_ID, count: int = 20, score: int = 0,
                     list_type: int = 2) -> dict:
    """圈子流。实测口径（2026-10-25 / 10-27 复核）：

    · `list_type=2` = **圈子最新**（`tpl=10` 是导流卡片，没有 `sourceFeed`，遍历时跳过）
    · `list_type=3` = **树洞/板块流**（2022 年的老帖，别用）
    · `list_type=1` = 1 条真帖 + 一堆导流卡片（不能用）
    · 翻页：`data.pageInfo.score`（负数游标）当下一轮的 `score`，`hasMore=false` 为止
    """
    return call("/v8/circle/feed/list",
                {"circle_id": circle_id, "count": count, "list_type": list_type, "tpl": 1,
                 "stpl": 1, "score": score})


def _page_cursor(d: dict) -> tuple[int, bool]:
    pi = (d.get("data") or {}).get("pageInfo") or {}
    try:
        nxt = int(float(pi.get("score") or 0))
    except (TypeError, ValueError):
        nxt = 0
    return nxt, bool(pi.get("hasMore"))


def my_posts(nick: str = "", limit: int = 10, circle_id: str = CIRCLE_ID, user_id: str = "",
             pages: int = 2) -> list:
    """从圈子最新流里找「自己的帖子」，回 [{feed_id, content, ts, comment_count, board}]。

    ＊优先按 `userId` 精确匹配（2026-10-27 实测 sourceFeed 带 userId），拿不到才按昵称比；
    ＊公开流，不需要登录态；`tpl=10` 导流卡片自动跳过；
    ＊`pages` 页以内没找够就停（限速由调用方管）。
    """
    out, score = [], 0
    nick = (nick or "").strip()
    uid = str(user_id or "")
    for _ in range(max(1, int(pages))):
        d = circle_feed_list(circle_id=circle_id, count=30, score=score, list_type=2)
        if d.get("status") != 100000:
            break
        lst = ((d.get("data") or {}).get("feedList") or [])
        for it in lst:
            sf = it.get("sourceFeed") or {}
            if not sf.get("feedId"):
                continue
            same = (str(sf.get("userId") or "") == uid) if uid else False
            if not same:
                if not nick or str(sf.get("userName") or "").strip() != nick:
                    continue
            out.append({"feed_id": str(sf["feedId"]), "content": str(sf.get("content") or ""),
                        "ts": int(sf.get("score") or 0),
                        "comment_count": int(sf.get("commentCount") or 0),
                        "board": str(sf.get("boardId") or "")})
            if len(out) >= limit:
                return out
        nxt, more = _page_cursor(d)
        if not lst or not more or not nxt or nxt == score:
            break
        score = nxt
    return out


def new_comments(feed_id: str, seen: set | None = None, count: int = 30) -> list:
    """取一条帖子的顶层评论，过滤掉已经回过的（seen 里存 commentId）。"""
    d = comment_list(feed_id, count=count)
    out = []
    for c in (((d.get("data") or {}).get("list")) or []):
        cid = str(c.get("commentId") or "")
        if not cid or (seen and cid in seen):
            continue
        if c.get("tid"):        # 服务端顶层列表里 tid 恒空；留着防御别的返回形态
            continue
        out.append({"comment_id": cid, "user": str(c.get("userName") or ""),
                    "user_id": str(c.get("userId") or ""), "text": str(c.get("content") or ""),
                    "reply_count": int(c.get("replyCount") or 0)})
    return out


def circle_show(circle_id: str = CIRCLE_ID) -> dict:
    return call("/circle/show/v20", {"circle_id": circle_id})


def circle_exist(circle_id: str = CIRCLE_ID, session: dict | None = None) -> dict:
    return call("/330000/v8/circle/user/exist", {"circle_id": circle_id}, session=session)


def user_show(user_id: str = "", session: dict | None = None) -> dict:
    return call("/330000/v8/userapi/user/show", {"user_id": user_id}, session=session)


# ─────────────────────────── 写（转发到 huyou_write_proto） ───────────────────────────
# 这里保留同名函数只为兼容老调用方：真正发请求的是 huyou_write_proto，
# 参数口径（content / comment_type / tid / reply_comment_id）以那边的实测记录为准。
def feed_text(content: str, circle_id: str = CIRCLE_ID, board_id: str = "",
              session: dict | None = None, extra: dict | None = None) -> dict:
    from huyou_write_proto import post_text
    return post_text(content, circle_id=circle_id, dry=False)


def comment_text(feed_id: str, text: str, reply_to: str = "", circle_id: str = CIRCLE_ID,
                 session: dict | None = None, extra: dict | None = None) -> dict:
    from huyou_write_proto import comment
    return comment(feed_id, text, reply_to=reply_to, circle_id=circle_id, dry=False)


def comment_pic(feed_id: str, pic: str, **kw) -> dict:
    raise NotImplementedError("图片评论 /v8/comment/pic 尚未打通，见 docs/协议写接口-打通记录.md 待办")


def comment_sticker(feed_id: str, sticker: str, **kw) -> dict:
    raise NotImplementedError("表情评论 /v8/comment/sticker 尚未打通（同上）")


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(0)
    cmd = sys.argv[1]
    if cmd == "show":
        d = feed_show(sys.argv[2])
        sf = (d.get("data") or {}).get("sourceFeed") or {}
        print(d.get("status"), d.get("desc"), sf.get("userName"), sf.get("exposureCount"),
              sf.get("commentCount"))
    elif cmd == "comments":
        d = comment_list(sys.argv[2], count=int(sys.argv[3]) if len(sys.argv) > 3 else 20)
        lst = (d.get("data") or {}).get("list") or []
        print("status", d.get("status"), "条数", len(lst))
        for c in lst:
            print(" ", c.get("commentId"), c.get("userId"), c.get("userName"),
                  "|", str(c.get("content"))[:50], "| tid=", c.get("tid"),
                  "| replyCount=", c.get("replyCount"))
    elif cmd == "mine":
        s = load_session()
        print(json.dumps(my_posts(nick=s.get("name", ""), user_id=str(s.get("user_id") or "")),
                         ensure_ascii=False, indent=1))
    elif cmd == "exist":
        print(json.dumps(circle_exist(), ensure_ascii=False)[:800])
    else:
        print("未知命令")
