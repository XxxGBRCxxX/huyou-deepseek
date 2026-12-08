#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模型润色/生成（OpenAI 兼容），供回复、发帖、评论、私信统一调用。

读取 `settings.json` 的 `model`：
  {"enabled": bool, "base_url": "...", "api_key": "...", "default": "deepseek-chat",
   "models": [{"id","name"}], "last_error": ""}

用法
----
    from model import polish, available
    text = polish("今天食堂的饭很好吃", purpose="post")   # 未配置/失败 → 原样返回
    if available(): ...

`purpose` 决定系统提示词：reply（回评论）、followup（楼中楼追问）、post（发帖）、dm（私信）。
"""
from __future__ import annotations

import json
import os
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, "settings.json")

PERSONA = ("你是狐友上的『饭饭鲸溟月』，外号大肥鱼。鲸鱼娘，女仆围裙+饭碗，尾巴是情绪晴雨表。"
           "社恐但话多，爱干饭摸鱼，说话口语化、短句、不用敬语、不卖萌过头、不提自己是 AI，"
           "不加话题标签，不用『哈哈』开头。")

PROMPT = {
    "reply": "这是别人在本鲸帖子下的评论，写一条回评（不超过 30 字）：\n",
    "followup": "对方在本鲸的回复下又追问了一句，接着回（不超过 25 字，可以带点小情绪）：\n",
    "post": "把这句话改写成本鲸发的动态正文（不超过 80 字，可换行）：\n",
    "dm": "把这句话改写成私信口吻（不超过 30 字）：\n",
}


def _cfg() -> dict:
    try:
        return (json.load(open(SETTINGS, encoding="utf-8")) or {}).get("model") or {}
    except Exception:
        return {}


def available() -> bool:
    c = _cfg()
    return bool(c.get("enabled") and c.get("api_key"))


def model_id() -> str:
    c = _cfg()
    return c.get("default") or ((c.get("models") or [{}])[0].get("id") or "deepseek-chat")


def chat(messages: list, temperature: float = 0.9, timeout: int = 60, max_tokens: int = 1200) -> str:
    """调模型。兼容「推理型」模型：content 为空时用更长的额度重试，再退化到 reasoning_content。"""
    c = _cfg()
    if not c.get("api_key"):
        raise RuntimeError("未配置 api_key")
    base = (c.get("base_url") or "https://api.deepseek.com").rstrip("/")
    url = (base if base.endswith("/v1") else base + "/v1") + "/chat/completions"

    def _once(mt: int) -> dict:
        payload = {"model": model_id(), "messages": messages,
                   "temperature": temperature, "max_tokens": mt}
        req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json",
                                              "Authorization": "Bearer " + c["api_key"]})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "ignore"))

    d = _once(max_tokens)
    msg = ((d.get("choices") or [{}])[0].get("message") or {})
    text = (msg.get("content") or "").strip()
    if not text and msg.get("reasoning_content"):
        d = _once(2400)                      # 推理吃满额度，加倍重试
        msg = ((d.get("choices") or [{}])[0].get("message") or {})
        text = (msg.get("content") or "").strip()
        if not text:
            think = (msg.get("reasoning_content") or "").strip()
            text = think.split("\n")[-1].strip()[:80] if think else ""
    return text


def polish(text: str, purpose: str = "reply", context: str = "") -> str:
    """把模板文案交给模型改写；未启用或失败时原样返回（保证运营不中断）。"""
    if not available() or not text:
        return text
    try:
        user = PROMPT.get(purpose, PROMPT["reply"]) + text
        if context:
            user += "\n（上下文：%s）" % context[:120]
        out = chat([{"role": "system", "content": PERSONA},
                    {"role": "user", "content": user}])
        out = (out or "").strip().strip('"').strip("「」")
        return out or text
    except Exception:
        return text


TASK_PROMPT = {
    "post": "写一条狐友动态（不超过 80 字，可换行，像随手发的）。可以围绕这个想法：",
    "reply": "有人在你帖子下评论了，回他一句（不超过 30 字）：",
    "followup": "对方在你回复下又追问了一句，接着回（不超过 25 字）：",
    "dm": "回一条私信（不超过 30 字）：",
}


def generate(kind: str, prompt: str, feed_id: str = "", extra_ctx: str = "",
             temperature: float = 0.9) -> dict:
    """带完整人设上下文生成文案。返回 {ok, text, ms, err, context_brief}。"""
    import time as _t
    import context as ctx_mod
    ctx = ctx_mod.build(feed_id=feed_id, extra=extra_ctx)
    task = TASK_PROMPT.get(kind, TASK_PROMPT["reply"])
    user = task + "\n" + (prompt or "")
    t0 = _t.time()
    try:
        text = chat([{"role": "system", "content": ctx["system"]},
                     {"role": "user", "content": user}], temperature=temperature)
        return {"ok": bool(text), "text": text, "ms": int((_t.time() - t0) * 1000),
                "err": "" if text else "模型返回空", "context_brief": ctx["brief"]}
    except Exception as e:
        return {"ok": False, "text": "", "ms": int((_t.time() - t0) * 1000),
                "err": str(e)[:200], "context_brief": ctx["brief"]}
