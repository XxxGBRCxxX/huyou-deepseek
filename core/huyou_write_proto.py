#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""狐友写接口（协议层）—— 2026-10-25 打通、2026-10-27 复核整理。

一句话口径
---------
写接口和读接口**同一套签名**：`sig = md5(排序后的 "k=v" 直接拼接 + "1m0960g2530s03t3")`，
签名集合里并入 `S-PID(userId) / S-PPID(passportId@sohu.com) / S-CID(cid)` 三个身份项；
参数一律放 **query**，POST body 为空。`sig` 传空串会被边缘挡成
`401 {"desc":"","status":200003}` —— 这就是早期「写接口全线失败」的唯一原因。

已实测可用的调用
----------------
    POST /330000/v7/feeds/text              发文字帖         ✅ 回 data.newFeedId
    POST /330000/v8/comment/text            评论 / 楼中楼     ✅ 回评论对象
    POST /330000/v6/user_relations/create   关注             ✅
    POST https://dm-ol.sns.sohu.com/dm/api/v2/message   私信（业务字段走 multipart，签名走 query）✅

评论参数（顶层）
----------------
    bump_user_id=&circle_id=<圈子id>&vcode_token=&app_key_vs=6.23.1
    content=<正文>&tid=<毫秒>&feed_id=<feedId>&flyer=<同一毫秒>
    log_user_id=<userId>&at=&comment_type=comment&appid=330000
楼中楼：`comment_type=reply` 且多带 `reply_comment_id=<父评论 commentId>`。

未通（不要假装能用）
--------------------
    /330000/v5/upload/uploadFromFeed   图片上传：探参回 200001（限流），字段名未拿到
    /v8/comment/pic、/v8/comment/sticker  图片评论 / 表情评论
    以上三个函数在拿到字段契约前只做 dry 计划，真发会抛错。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from huyou_client import (BASE, CIRCLE_ID, S_VS, app_headers, identity, load_session,
                          sign_params)

COMMENT_PATH = "/330000/v8/comment/text"
FEED_TEXT_PATH = "/330000/v7/feeds/text"
FOLLOW_PATH = "/330000/v6/user_relations/create"
UPLOAD_PATH = "/330000/v5/upload/uploadFromFeed"
DM_HOST = "https://dm-ol.sns.sohu.com"
DM_PATH = "/dm/api/v2/message"
CIRCLE_ID_HAUT = CIRCLE_ID

#: 限流 / 身份类状态码 → 人话（面板与日志用同一套判断，别再各处手写字符串比较）
STATUS_TEXT = {
    100000: "成功",
    200002: "路径不存在或方法不对",
    200003: "缺参数，desc 里有字段名",
    200005: "该接口只收 POST",
    200001: "服务器有点累（限流）",
    300009: "身份与签名 appid 不同源 / 限流",
    400001: "签名错（参数没并进签名集合）",
    40110: "登录失败：token 或 S-PID 不对",
    411000: "访问过于频繁（限流）",
}


def _md5(x: str) -> str:
    import hashlib
    return hashlib.md5(x.encode("utf-8")).hexdigest()


def classify(r: dict) -> str:
    """把回包归成 ok / rate / auth / sig / missing / error，方便上层决定要不要退避。"""
    resp = r.get("resp") if isinstance(r.get("resp"), dict) else {}
    st = resp.get("status")
    if st == 100000:
        return "ok"
    if r.get("http") in (401, 403):          # 401/403 一律是身份问题（含「sig 空 + 200003」）
        return "auth"
    if st in (200001, 300009, 411000):
        return "rate"
    if st == 40110:
        return "auth"
    if st == 400001:
        return "sig"
    if st == 200003:
        return "missing"
    if st == 200005:
        return "method"
    if r.get("_err"):
        return "net"
    return "error"


def _biz(s: dict, extra: dict | None = None) -> dict:
    ms = str(int(time.time() * 1000))
    b = {"app_key_vs": S_VS, "flyer": ms, "log_user_id": str(s.get("user_id") or ""), "appid": "330000"}
    b.update(extra or {})
    return b


def _request(url: str, s: dict, body: bytes = b"", ctype: str = "") -> dict:
    h = app_headers(s)
    if ctype:
        h["Content-Type"] = ctype
    req = urllib.request.Request(url, data=body, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            raw, code = r.read().decode("utf-8", "ignore"), r.status
    except urllib.error.HTTPError as e:
        raw, code = e.read().decode("utf-8", "ignore"), e.code
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "http": 0, "resp": {}, "_err": str(e)[:160], "kind": "net"}
    try:
        data = json.loads(raw)
    except Exception:  # noqa: BLE001
        data = {}
    out = {"ok": isinstance(data, dict) and data.get("status") == 100000,
           "http": code, "resp": data or raw[:200]}
    out["kind"] = classify(out)
    return out


def send(path: str, biz: dict, dry: bool = True, base: str = BASE) -> dict:
    """签名 + 发请求（query 签名、空 body）。dry=True 只回计划，不出网。"""
    s = load_session()
    if not s.get("user_id") or not s.get("token"):
        return {"ok": False, "kind": "auth", "resp": {"status": 40110, "desc": "session.json 缺 user_id/token"}}
    params = sign_params(s, _biz(s, biz))
    url = base + path + "?" + urllib.parse.urlencode(params)
    if dry:
        return {"dry": True, "url": url, "headers": app_headers(s), "kind": "dry"}
    return _request(url, s)


def comment_params(text: str, feed_id: str, user_id: str, circle_id: str = CIRCLE_ID_HAUT,
                   reply_to: str = "") -> dict:
    """评论参数：`tid` 必须与 `flyer` 同毫秒，`comment_type` 是字符串 comment/reply。"""
    ms = str(int(time.time() * 1000))
    p = {
        "bump_user_id": "", "circle_id": circle_id, "vcode_token": "", "app_key_vs": S_VS,
        "content": text, "tid": ms, "feed_id": str(feed_id), "flyer": ms,
        "log_user_id": user_id, "at": "",
        "comment_type": "reply" if reply_to else "comment", "appid": "330000",
    }
    if reply_to:
        p["reply_comment_id"] = str(reply_to)
    return p


def feed_text_params(text: str, user_id: str, circle_id: str = CIRCLE_ID_HAUT) -> dict:
    """发帖参数。`/v7/feeds/text` 必须再带 `user_id`（少了回 200003 desc=user_id）。"""
    ms = str(int(time.time() * 1000))
    return {"content": text, "circle_id": circle_id, "app_key_vs": S_VS,
            "flyer": ms, "log_user_id": user_id, "appid": "330000", "user_id": user_id}


def comment(feed_id: str, text: str, reply_to: str = "", circle_id: str = CIRCLE_ID_HAUT,
            dry: bool = True) -> dict:
    s = load_session()
    return send(COMMENT_PATH, comment_params(text, feed_id, str(s.get("user_id") or ""), circle_id, reply_to), dry)


def post_text(text: str, circle_id: str = CIRCLE_ID_HAUT, dry: bool = True) -> dict:
    s = load_session()
    return send(FEED_TEXT_PATH, feed_text_params(text, str(s.get("user_id") or ""), circle_id), dry)


def follow(user_id: str, dry: bool = True) -> dict:
    """关注。实测要 follower/follow 两个 id + relation_type=1（只传 user_id 回 200003）。"""
    s = load_session()
    me = str(s.get("user_id") or "")
    return send(FOLLOW_PATH, {"follower_user_id": me, "follow_user_id": str(user_id),
                              "relation_type": 1}, dry)


# ---------------------------------------------------------------------------
# 私信（2026-10-25 实测打通）
#   签名放 query，业务字段走 multipart/form-data，body 里的 sig 留空串
# ---------------------------------------------------------------------------
def dm_send(to_user_id: str, message: str, dry: bool = True) -> dict:
    s = load_session()
    if not s.get("user_id") or not s.get("token"):
        return {"ok": False, "kind": "auth", "resp": {"status": 40110, "desc": "session.json 缺 user_id/token"}}
    ms = str(int(time.time() * 1000))
    q = sign_params(s, {"appid": "330000", "app_key_vs": S_VS, "flyer": ms,
                        "log_user_id": str(s["user_id"])})
    fields = {
        "message": message, "type": "0", "app_key_vs": S_VS, "flyer": ms, "sig": "",
        "log_user_id": str(s["user_id"]), "sticker_num": "0", "to_user_id": str(to_user_id),
        "appid": "330000", "audio_second": "0", "sticker_version": "0",
        "sticker_package_id": "0",
    }
    url = DM_HOST + DM_PATH + "?" + urllib.parse.urlencode(q)
    if dry:
        return {"dry": True, "url": url, "fields": fields, "headers": app_headers(s), "kind": "dry"}
    bnd = "----WebKitFormBoundary" + uuid.uuid4().hex
    parts = ["--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n"
             "Content-Type: text/plain; charset=UTF-8\r\n\r\n%s\r\n" % (bnd, k, v)
             for k, v in fields.items()]
    body = ("".join(parts) + "--%s--\r\n" % bnd).encode()
    return _request(url, s, body=body, ctype="multipart/form-data; boundary=%s" % bnd)


# ---------------------------------------------------------------------------
# 图片上传（**未打通**）：契约没拿到之前只给 dry 计划，真发抛错，免得面板假装成功
# ---------------------------------------------------------------------------
def upload_image(path: str, field: str = "file", extra: dict | None = None,
                 dry: bool = True) -> dict:
    """上传一张图，回 `{"url": ...}`（发图文帖用）。

    现状：`/330000/v5/upload/uploadFromFeed` 探参回 `200001 服务器有点累`（限流），
    字段名（`type` / `file` / `pic`）没有实证。**`dry=False` 时按 multipart 猜一次**，
    回包原样带回，成功判据仍是 `status==100000`；失败不许在面板上说「已上传」。
    """
    s = load_session()
    if not os.path.exists(path):
        return {"ok": False, "kind": "input", "resp": {"desc": "文件不存在：%s" % path}}
    biz = {"type": "1"}
    biz.update(extra or {})
    url = BASE + UPLOAD_PATH + "?" + urllib.parse.urlencode(sign_params(s, _biz(s, biz)))
    if dry:
        return {"dry": True, "url": url, "field": field, "kind": "dry",
                "note": "字段名未实证，先 dry 看一眼"}
    bnd = "----WebKitFormBoundary" + uuid.uuid4().hex
    with open(path, "rb") as f:
        blob = f.read()
    head = ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
            "Content-Type: application/octet-stream\r\n\r\n" % (bnd, field, os.path.basename(path))).encode()
    body = head + blob + ("\r\n--%s--\r\n" % bnd).encode()
    return _request(url, s, body=body, ctype="multipart/form-data; boundary=%s" % bnd)


if __name__ == "__main__":
    print(json.dumps(comment("1489950218861623936", "唔，本鲸试一句。", dry=True),
                     ensure_ascii=False, indent=1)[:800])
