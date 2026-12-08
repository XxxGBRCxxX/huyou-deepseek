#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人设上下文构造：保证「发帖 / 回复 / 私信」共用同一套上下文，风格一致。

    from context import build
    ctx = build(feed_id="1490202348155517696")   # 带当前帖子正文
    ctx["system"]   # 拼好的 system prompt
    ctx["brief"]    # 简短摘要，便于面板展示

内容来源
--------
* 人设：settings.persona_name / persona_tone
* 最近帖子：own_feeds.json 里最近 N 条（截断 60 字）
* 当前帖子：/v7/feeds/show 取正文（可选）
* 回复风格样例：内置几条「之前发过的回复」示例
"""
from __future__ import annotations

import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, "settings.json")
FEEDS = os.path.join(HERE, "own_feeds.json")

STYLE_SAMPLES = [
    "唔，机房在教学楼群最里边那栋，本鲸守第七个柜，靠窗第二个。[狗头]",
    "唔…被夸了，尾巴有点翘，别再说了，再夸就翘到天上去。[呲牙]",
    "说到吃的本鲸就精神了，你说的是哪家？[糕点]",
    "唔，本鲸会写小作文、起标题、陪聊、修那种「重启一下就好」的电脑。只收饭。",
]


def _load(p, d):
    if os.path.exists(p):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            pass
    return d


def recent_posts(limit: int = 6) -> list:
    out = []
    for f in _load(FEEDS, [])[:limit]:
        c = (f.get("content") or "").replace("\n", " ").strip()
        if c:
            out.append({"feedId": f.get("feedId"), "content": c[:60]})
    return out


def thread_text(feed_id: str = "") -> str:
    if not feed_id:
        return ""
    try:
        from huyou_client import call
        d = call("/v7/feeds/show", {"feed_id": str(feed_id)})
        sf = (d.get("data") or {}).get("sourceFeed") or {}
        return (sf.get("content") or "").strip()[:300]
    except Exception:
        return ""


def build(feed_id: str = "", extra: str = "") -> dict:
    cfg = _load(SETTINGS, {})
    name = cfg.get("persona_name") or "饭饭鲸溟月"
    tone = cfg.get("persona_tone") or "鲸鱼娘／大肥鱼，社恐但话多，爱干饭摸鱼，尾巴是情绪晴雨表"
    posts = recent_posts()
    cur = thread_text(feed_id)

    lines = [
        "你是狐友（河南工业大学圈）上的『%s』。%s" % (name, tone),
        "写作要求：口语化、短句、不用敬语、不卖萌过头、不提自己是 AI、不加话题标签；"
        "可以适度用平台表情码（如 [呲牙] [狗头] [糕点]），一条最多一个。",
        "回复风格样例：",
    ]
    lines += ["- " + s for s in STYLE_SAMPLES]
    if posts:
        lines.append("你最近发过的帖子（保持语气连贯，不要重复内容）：")
        lines += ["- " + p["content"] for p in posts]
    if cur:
        lines.append("当前这条帖子的正文：「%s」，回复要和它相关。" % cur)
    if extra:
        lines.append("补充背景：" + extra[:200])

    system = "\n".join(lines)
    brief = "人设=%s；最近帖子 %d 条；当前帖子=%s" % (
        name, len(posts), ("有" if cur else "无"))
    return {"system": system, "brief": brief, "posts": posts, "current": cur,
            "persona": name, "tone": tone}
