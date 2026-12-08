#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""狐友 × DeepSeek 运营面板 v2（侧边导航 + 分标签）

启动：双击 start.bat 或 `python webui.py`（默认 http://127.0.0.1:8899）

页面结构
--------
侧边栏：概览 / 运营循环 / 操作 / 帖子 / 日志 / 模型 / 设置
后端接口
--------
GET  /api/state                       全部状态
GET  /api/logs?type=&limit=&q=        分类日志（支持关键词过滤）
GET  /api/stats/week                  周统计
POST /api/ops/start | /api/ops/stop   循环启停
POST /api/check | /api/reply          检查 / 回复一轮
POST /api/post_n  {n}                 连发 n 条
POST /api/weekly | /api/weekly_image  周报（文字 / 图片）
POST /api/snapshot                    记录快照
POST /api/dm      {user_id, text}     发私信
POST /api/follow  {user_id}           关注
POST /api/feeds/reload                从 App 数据库重导 feedId
POST /api/logs/clear {type}           清日志
POST /api/state/reset                 重置运行状态
POST /api/model/test                  测试模型润色
POST /api/settings {..}               更新配置（打补丁）
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(ROOT, "core")
sys.path.insert(0, CORE)

import logbus  # noqa: E402

SETTINGS = os.path.join(CORE, "settings.json")
STATE = os.path.join(CORE, "state.json")
SNAP = os.path.join(CORE, "snapshots.json")
WEEKLY = os.path.join(CORE, "weekly_history.json")
FEEDS = os.path.join(CORE, "own_feeds.json")
REPORTS = os.path.join(ROOT, "data", "reports")
PY = sys.executable or "python"

_ops_proc: subprocess.Popen | None = None
_ops_lock = threading.Lock()
_stats_cache: dict = {}
_stats_thread = threading.Event()
STATS_TTL = 180.0          # 统计缓存（秒）：15 秒一轮的页面轮询只读缓存
OPS_LOG = os.path.join(ROOT, "logs", "ops.log")


def load(p, d):
    if os.path.exists(p):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            pass
    return d


def save(p, d) -> None:
    json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def run(cmd, timeout=300) -> dict:
    try:
        p = subprocess.run([PY] + cmd, cwd=CORE, capture_output=True, timeout=timeout)
        return {"ok": p.returncode == 0,
                "out": (p.stdout or b"").decode("utf-8", "ignore")[-4000:],
                "err": (p.stderr or b"").decode("utf-8", "ignore")[-800:]}
    except Exception as e:
        return {"ok": False, "out": "", "err": str(e)}


def ops_running() -> bool:
    return _ops_proc is not None and _ops_proc.poll() is None


def countdown() -> dict:
    cfg, st = load(SETTINGS, {}), load(STATE, {})
    loop = int(cfg.get("loop_seconds") or 900)
    last = float(st.get("last_loop_at") or 0)
    left = max(0, int(last + loop - time.time())) if last else loop
    bu = float(st.get("backoff_until") or 0)
    return {"loop_seconds": loop, "next_in": left, "ops_running": ops_running(),
            "last_loop_at": datetime.fromtimestamp(last).strftime("%H:%M:%S") if last else "",
            "paused": st.get("paused") or "",
            "backoff": float(st.get("backoff") or 0),
            "backoff_left": max(0, int(bu - time.time())) if bu else 0,
            "fails": int(st.get("fails") or 0)}


def _stats_worker() -> None:
    """后台跑一次统计，写缓存（页面轮询不会因为统计卡住 10 秒）。"""
    global _stats_cache
    try:
        r = run(["stats.py", "current"], timeout=180)
        out = r.get("out") or ""
        data = json.loads(out[out.find("{"):]) if "{" in out else {}
        posts, acc = data.get("posts") or [], data.get("account") or {}
        stats = {"followers": acc.get("followers"), "visitors": acc.get("visitors"),
                 "follows": acc.get("follows"), "posts": len(posts),
                 "comments": sum(p.get("comments", 0) for p in posts),
                 "exposure": sum(p.get("exposure", 0) for p in posts),
                 "account_error": acc.get("error") or "", "at": data.get("at") or ""}
        if acc.get("followers") is None and acc.get("error") and _stats_cache.get("data"):
            old = dict(_stats_cache["data"])
            old.update({"stale": True, "account_error": acc["error"]})
            _stats_cache = {"at": time.time(), "data": old}
        else:
            _stats_cache = {"at": time.time(), "data": stats}
    except Exception as e:  # noqa: BLE001
        if _stats_cache.get("data"):
            _stats_cache["at"] = time.time()
            _stats_cache["data"] = dict(_stats_cache["data"], stale=True, account_error=str(e)[:120])
    finally:
        _stats_thread.clear()


def quick_stats(force: bool = False) -> dict:
    """账号/帖子统计。**带缓存 + 后台刷新**：面板每 15 秒轮询一次 /api/state，
    绝不能每次都去打狐友（stats.py current 一次 6 个请求、按 2 秒间隔就是十几秒）。
    force=True（面板「刷新统计」按钮/发帖后）才同步等结果。
    """
    fresh = _stats_cache.get("data") and time.time() - _stats_cache.get("at", 0) < STATS_TTL
    if fresh and not force:
        return dict(_stats_cache["data"], cached=True)
    if force:
        _stats_worker()
        return dict(_stats_cache.get("data") or {}, cached=False)
    if not _stats_thread.is_set():
        _stats_thread.set()
        threading.Thread(target=_stats_worker, daemon=True).start()
    if _stats_cache.get("data"):
        return dict(_stats_cache["data"], cached=True)
    return {"pending": True}


def model_polish(text: str) -> str:
    cfg = (load(SETTINGS, {}) or {}).get("model") or {}
    if not cfg.get("enabled") or not cfg.get("api_key"):
        return text
    base = (cfg.get("base_url") or "https://api.deepseek.com").rstrip("/")
    url = (base if base.endswith("/v1") else base + "/v1") + "/chat/completions"
    payload = {"model": cfg.get("default") or (cfg.get("models") or [{}])[0].get("id") or "deepseek-chat",
               "messages": [{"role": "system", "content":
                             "你是狐友上的『饭饭鲸溟月』，鲸鱼娘，社恐但话多，爱干饭摸鱼，口语化短句，不用敬语。"},
                            {"role": "user", "content": "改写成她的口吻，不超过 40 字：\n" + text}],
               "temperature": 0.9, "max_tokens": 200}
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + cfg["api_key"]})
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read().decode("utf-8", "ignore"))
    return (d.get("choices") or [{}])[0].get("message", {}).get("content", text).strip()


def _adb() -> str:
    """找 adb：优先 ANDROID_HOME / ANDROID_SDK_ROOT，再退回本机默认安装路径。"""
    env = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or ""
    cands = [os.path.join(env, "platform-tools", "adb.exe")] if env else []
    cands += [r"%USERPROFILE%\AppData\Local\Android\Sdk\platform-tools\adb.exe"]
    for c in cands:
        if c and os.path.exists(c):
            return c
    return "adb"


def reload_feeds() -> dict:
    """从 App 数据库重导自己帖子的 feedId（需要 root 过的模拟器/真机 + adb）。"""
    try:
        import sqlite3
        db = os.path.join(CORE, "_hy.db")
        sh = _adb()
        uid = str((load(os.path.join(CORE, "session.json"), {}) or {}).get("user_id") or "")
        if not uid:
            return {"ok": False, "out": "session.json 缺 user_id，先跑 refresh_token.py"}
        r = subprocess.run([sh, "root"], capture_output=True, timeout=30)
        if r.returncode != 0:
            return {"ok": False, "out": "adb 不可用：%s（装 platform-tools 或填 ANDROID_HOME）" % sh}
        name = "%s_hy-db" % uid
        got = subprocess.run([sh, "pull", "/data/data/com.sohu.sohuhy/databases/" + name, db],
                             capture_output=True, timeout=90)
        if got.returncode != 0:
            return {"ok": False, "out": "拉数据库失败：" + (got.stderr or b"").decode("utf-8", "ignore")[:160]}
        subprocess.run([sh, "pull", "/data/data/com.sohu.sohuhy/databases/" + name + "-wal", db + "-wal"],
                       capture_output=True, timeout=90)
        con = sqlite3.connect(db)
        out = []
        for fid, sf in con.execute("SELECT feedId, sourceFeed FROM feeds"):
            try:
                d = json.loads(sf or "{}")
            except Exception:
                continue
            if "饭饭" in str(d.get("userName") or ""):
                out.append({"feedId": str(fid), "content": str(d.get("content") or "")[:40]})
        con.close()
        out.sort(key=lambda x: x["feedId"], reverse=True)
        save(FEEDS, out[:40])
        logbus.write("system", "重导帖子列表：%d 条" % len(out))
        return {"ok": True, "out": "导到 %d 条帖子" % len(out)}
    except Exception as e:
        logbus.write("system", "重导帖子失败: " + str(e)[:80], ok=False)
        return {"ok": False, "out": "失败: " + str(e)[:200]}


PAGE = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>狐友 × DeepSeek 运营面板</title>
<style>
:root{--bg:#0e1014;--side:#12151b;--card:#171a21;--line:#232935;--fg:#e6e9ef;--dim:#8b94a7;--acc:#4c8dff;--ok:#37d67a;--bad:#ff5c5c;--warn:#ffb020}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.6 -apple-system,"Segoe UI",system-ui,sans-serif}
.wrap{display:flex;min-height:100vh}
aside{width:196px;flex:0 0 196px;background:var(--side);border-right:1px solid var(--line);padding:16px 10px;position:sticky;top:0;height:100vh}
aside .brand{font-weight:700;font-size:15px;padding:6px 10px 14px}
aside a{display:flex;align-items:center;gap:9px;padding:9px 11px;border-radius:9px;color:var(--dim);text-decoration:none;font-size:13px;margin-bottom:2px;cursor:pointer}
aside a:hover{background:#1b202a;color:var(--fg)}aside a.on{background:var(--acc);color:#fff}
aside .foot{position:absolute;bottom:14px;left:10px;right:10px;font-size:11px;color:var(--dim)}
main{flex:1;min-width:0;padding:16px 22px 60px}
.top{display:flex;gap:10px;align-items:center;margin-bottom:14px;flex-wrap:wrap}
.pill{padding:3px 10px;border-radius:99px;border:1px solid var(--line);font-size:12px;color:var(--dim)}
.pill.on{color:var(--ok);border-color:#25452f}
.pane{display:none}.pane.on{display:block}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(148px,1fr));gap:11px;margin-bottom:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:13px}
.card .k{color:var(--dim);font-size:12px}.card .v{font-size:20px;font-weight:600;margin-top:3px}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:15px;margin-bottom:14px}
section h2{font-size:12.5px;margin:0 0 11px;color:var(--dim);letter-spacing:.06em}
button{background:#1e2530;color:var(--fg);border:1px solid var(--line);border-radius:9px;padding:7px 13px;cursor:pointer;font-size:13px}
button:hover{border-color:var(--acc)}button.primary{background:var(--acc);border-color:var(--acc);color:#fff}
button.danger{border-color:#5a2a2a;color:#ff9a9a}button.ghost{background:transparent}
.row{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.sw{display:inline-flex;align-items:center;gap:8px;padding:7px 12px;border:1px solid var(--line);border-radius:10px}
.sw input{width:36px;height:19px;accent-color:var(--acc)}
input,select,textarea{background:#111722;border:1px solid var(--line);color:var(--fg);border-radius:8px;padding:7px 10px;font-size:13px;font-family:inherit}
textarea{width:100%;min-height:70px;resize:vertical}
label.f{display:inline-flex;align-items:center;gap:8px;margin:6px 16px 6px 0;color:var(--dim)}
pre{background:#0a0d12;border:1px solid var(--line);border-radius:10px;padding:12px;overflow:auto;max-height:420px;font-size:12px;color:#b9c2d4;white-space:pre-wrap}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line)}th{color:var(--dim);font-weight:500}
.tabs{display:flex;gap:6px;margin-bottom:10px;flex-wrap:wrap}
.tabs button{padding:5px 12px;font-size:12px}.tabs button.act{background:var(--acc);border-color:var(--acc);color:#fff}
.hint{color:var(--dim);font-size:12px}
.mcard{background:#141820;border:1px solid var(--line);border-radius:12px;padding:16px}
.mcard .k{color:var(--fg);font-size:13px;font-weight:600}
.mlist{display:flex;flex-direction:column;gap:8px}
.mrow{display:flex;gap:8px;align-items:center}
.mrow input{flex:1}
.mrow .del{color:var(--bad);cursor:pointer;padding:0 6px}
.mrow.def input{border-color:var(--acc)}
.hide{display:none}
</style></head><body><div class="wrap">
<aside>
  <div class="brand">🐳 狐友 × DeepSeek</div>
  <a data-t="overview" class="on">📊 概览</a>
  <a data-t="loop">🔁 运营循环</a>
  <a data-t="ops">⚡ 操作</a>
  <a data-t="posts">📝 帖子</a>
  <a data-t="logs">📜 日志</a>
  <a data-t="model">🤖 模型</a>
  <a data-t="test">🧪 测试</a>
  <a data-t="settings">⚙️ 设置</a>
  <div class="foot">127.0.0.1:8899<br><span id="clock"></span></div>
</aside>
<main>
 <div id="errbar" style="display:none;background:#3a1d1d;border:1px solid #5a2a2a;color:#ffb3b3;padding:8px 12px;border-radius:9px;margin-bottom:10px;font-size:12px"></div>
 <div class="top">
   <span class="pill" id="p_run">循环未运行</span>
   <span class="pill" id="p_cd">—</span>
   <span class="pill" id="p_who"></span>
   <span class="pill" id="p_day"></span>
 </div>

 <div class="pane on" id="pane-overview">
   <div class="grid" id="cards"></div>
   <section><h2>趋势</h2>
     <div class="row" style="margin-bottom:8px">
       <select id="chart_metric" onchange="drawChart()">
         <option value="followers">粉丝</option>
         <option value="visitors">访客</option>
         <option value="circle_exposure">圈子曝光</option>
         <option value="posts_exposure">我的帖子曝光</option>
       </select>
       <span class="hint" id="chart_hint"></span>
       <button class="ghost" onclick="drawChart()">刷新</button>
     </div>
     <div id="chart" style="width:100%;height:220px"></div>
   </section>
   <section><h2>本周</h2><div class="grid" id="week"></div>
     <div class="row"><button onclick="act('snapshot')">记录快照</button><button onclick="loadWeek()">刷新周统计</button></div>
   </section>
 </div>

 <div class="pane" id="pane-loop">
   <section><h2>运营循环</h2>
     <div class="row">
       <button class="primary" onclick="act('ops/start')">启动循环</button>
       <button class="danger" onclick="act('ops/stop')">一键结束</button>
       <span class="hint">间隔 <b id="cd_loop">—</b> 秒，下次动作 <b id="cd_next">—</b></span>
     </div>
     <div class="row" style="margin-top:8px">
       <button onclick="act('run_once')">跑一轮（真发）</button>
       <button onclick="act('run_once',{dry:true})">跑一轮（演练）</button>
       <button onclick="act('resume')">解除暂停</button>
       <span class="hint" id="gate_hint">—</span>
     </div>
     <pre id="out-loop" style="margin-top:12px">就绪。</pre>
     <h2 style="margin-top:14px">今日发帖计划（6–8 条）</h2>
     <div class="row" style="margin-bottom:8px">
       <button onclick="act('plan/rebuild')">重算今日计划</button>
       <span class="hint" id="plan_hint">—</span>
     </div>
     <table id="plan"><tbody></tbody></table>
     <h2 style="margin-top:14px">任务表</h2>
     <table id="tasks"><tbody></tbody></table>
     <h2 style="margin-top:14px">循环输出（logs/ops.log）</h2>
     <pre id="ops_log">（还没有输出）</pre>
   </section>
 </div>

 <div class="pane" id="pane-ops">
   <section><h2>评论</h2><div class="row">
     <button onclick="act('check')">检查待回复</button>
     <button class="primary" onclick="act('reply')">回复一轮</button>
     <button onclick="act('followup/scan')">扫描楼中楼追问</button>
     <button onclick="act('followup/ui')">界面回填追问</button>
   </div>
   <div class="hint" style="margin-top:8px">狐友接口只返回顶层评论（子回复只能看 replyCount），所以追问由「扫描」入队、由「界面回填」实际发送。</div></section>
   <section><h2>发帖</h2><div class="row">
     <button onclick="act('post_n',{n:1})">发 1 条</button>
     <button onclick="act('post_n',{n:2})">发 2 条</button>
     <button onclick="act('weekly')">发周报(文字)</button>
     <button onclick="act('weekly_image')">生成周报图片</button>
   </div></section>
   <section><h2>私信</h2>
     <label class="f">对方 userId <input id="dm_uid" style="width:220px" placeholder="如 1467225493135894016"></label>
     <textarea id="dm_text" placeholder="唔，本鲸在的[呲牙]"></textarea>
     <div class="row" style="margin-top:8px">
       <button class="primary" onclick="act('dm',{user_id:$('dm_uid').value.trim(),text:$('dm_text').value})">发送</button>
       <span class="hint">支持平台表情码，如 [呲牙] [狗头]</span>
     </div>
   </section>
   <section><h2>关注 / 维护</h2><div class="row">
     <label class="f">userId <input id="fl_uid" style="width:220px"></label>
     <button onclick="act('follow',{user_id:$('fl_uid').value.trim()})">关注</button>
     <button onclick="act('feeds/reload')">重导帖子列表</button>
     <button class="ghost" onclick="act('state/reset')">重置运行状态</button>
   </div>
   <div class="row" style="margin-top:8px">
     <button onclick="act('follow_back',{dry:true})">回关（演练）</button>
     <button onclick="act('follow_back')">回关一轮</button>
     <button onclick="act('comment_others',{dry:true})">评论别人（演练）</button>
     <button onclick="act('comment_others')">评论别人一轮</button>
   </div></section>
   <section><h2>输出</h2><pre id="out">就绪。</pre></section>
 </div>

 <div class="pane" id="pane-posts">
   <section><h2>我的帖子（own_feeds.json）</h2>
     <div class="row" style="margin-bottom:8px"><button onclick="act('feeds/reload')">从 App 重导</button></div>
     <table id="feeds"><tbody></tbody></table>
   </section>
 </div>

 <div class="pane" id="pane-logs">
   <section><h2>日志</h2>
     <div class="tabs" id="logtabs"></div>
     <div class="row" style="margin-bottom:8px">
       <input id="logq" placeholder="关键词过滤" style="width:200px" oninput="renderLog()">
       <select id="loglimit" onchange="renderLog()"><option>30</option><option selected>80</option><option>200</option></select>
       <button class="ghost" onclick="clearLog()">清空该分类</button>
     </div>
     <pre id="logbox">（无）</pre>
   </section>
 </div>

 <div class="pane" id="pane-model">
   <section>
     <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px">
       <div style="font-weight:600">DeepSeek <span class="pill" id="m_state" style="margin-left:6px">● 未配置</span></div>
       <button id="m_edit" onclick="toggleEdit()">编辑</button>
     </div>
     <div class="mcard">
       <div style="display:flex;align-items:center;gap:8px;margin-bottom:14px">
         <b>DeepSeek</b><span class="hint">deepseek-official</span>
       </div>
       <div class="k" style="margin-bottom:6px">API 密钥 <span class="hint">?</span></div>
       <input id="m_key" type="password" placeholder="留空使用已保存凭据" style="width:100%">
       <div style="margin:16px 0 6px" class="hint" onclick="this.nextElementSibling.classList.toggle('hide')" role="button">▾ 自定义设置</div>
       <div id="m_custom">
         <div class="k" style="margin:10px 0 6px">API 地址</div>
         <input id="m_base" style="width:100%" placeholder="https://api.deepseek.com（默认）">
         <div class="hint" style="margin:6px 0 14px">填写 OpenAI 兼容地址；Anthropic 协议填 https://api.deepseek.com/anthropic</div>
         <div class="k" style="margin-bottom:6px">模型目录</div>
         <div id="m_list" class="mlist"></div>
         <div class="row" style="margin-top:10px">
           <input id="m_newid" placeholder="模型 id，如 deepseek-chat" style="width:220px">
           <input id="m_newname" placeholder="显示名（可空）" style="width:180px">
           <button onclick="addModel()">+ 添加模型</button>
           <button class="primary" onclick="fetchModels()">一键获取模型</button>
         </div>
       </div>
     </div>
     <div class="row" style="justify-content:flex-end;margin-top:14px">
       <button class="ghost" onclick="load()">取消</button>
       <button onclick="verifyModel()">校验连接</button>
       <button class="primary" onclick="saveModel()">保存</button>
     </div>
     <pre id="m_out" style="margin-top:12px">未配置时走内置人设模板。</pre>
   </section>
 </div>

 <div class="pane" id="pane-test">
   <section><h2>上下文（保证所有帖子的语气一致）</h2>
     <div class="row" style="margin-bottom:8px">
       <label class="f">当前帖子 feedId <input id="t_feed" style="width:220px" placeholder="留空则不带帖子上下文"></label>
       <button onclick="loadCtx()">刷新上下文</button>
     </div>
     <pre id="t_ctx">加载中…</pre>
   </section>

   <section><h2>AI 生成测试</h2>
     <div class="row" style="margin-bottom:8px">
       <select id="t_kind" onchange="hintTask()">
         <option value="post">生成帖子</option>
         <option value="reply">生成评论回复</option>
         <option value="followup">生成楼中楼跟进</option>
         <option value="dm">生成私信回复</option>
       </select>
       <span class="hint" id="t_hint"></span>
     </div>
     <textarea id="t_prompt" placeholder="给模型的想法或对方原话，例如：今天食堂的番茄炒蛋蛋比番茄多"></textarea>
     <div class="row" style="margin-top:8px">
       <button class="primary" onclick="genTest()">生成</button>
       <button onclick="genAndPost()">生成并 dry-run 发帖参数</button>
       <span class="hint" id="t_meta"></span>
     </div>
     <pre id="t_out">等待生成…</pre>
   </section>

   <section><h2>接口自检</h2>
     <div class="row">
       <button onclick="apiTest('read')">读接口（feeds/show）</button>
       <button onclick="apiTest('dry_post')">发帖 dry-run</button>
       <button onclick="apiTest('dry_comment')">评论 dry-run</button>
       <button onclick="apiTest('dry_dm')">私信 dry-run</button>
       <button onclick="apiTest('stats')">统计</button>
       <button onclick="apiTest('followup')">追问队列</button>
     </div>
     <pre id="t_api">选择一项测试…</pre>
   </section>
 </div>

 <div class="pane" id="pane-settings">
   <section><h2>运营参数</h2><div id="forms1"></div></section>
   <section><h2>开关</h2><div id="switches"></div></section>
   <section><h2>圈子与人设</h2><div id="forms2"></div></section>
   <div class="row"><button class="primary" onclick="saveCfg()">保存设置</button></div>
 </div>
</main></div>
<script>
let S={},LOGTYPE='reply';
const $=id=>document.getElementById(id);
const CARDS=[['followers','粉丝'],['visitors','访客'],['follows','关注'],['posts','我的帖子'],['comments','评论总数'],['exposure','累计浏览']];
document.querySelectorAll('aside a').forEach(a=>a.onclick=()=>{
  document.querySelectorAll('aside a').forEach(x=>x.classList.remove('on'));a.classList.add('on');
  document.querySelectorAll('.pane').forEach(p=>p.classList.remove('on'));
  $('pane-'+a.dataset.t).classList.add('on');
});
async function load(){
  const r=await fetch('/api/state');S=await r.json();
  const st=S.state||{},cd=S.countdown||{},sp=S.stats||{};
  $('clock').textContent=new Date().toLocaleTimeString('zh-CN');
  $('p_who').textContent=S.settings.persona_name||'';
  $('p_run').textContent=cd.ops_running?'循环运行中':'循环未运行';
  $('p_run').className='pill '+(cd.ops_running?'on':'');
  $('p_day').textContent=`今日 发帖 ${st.posts_today??0}/${S.settings.max_posts_per_day??2} · 写 ${st.writes_today??0}`;
  const txt=cd.ops_running?`下次动作 ${cd.next_in}s`:(cd.last_loop_at?`上次 ${cd.last_loop_at}`:'—');
  $('p_cd').textContent=txt;$('cd_next').textContent=txt;$('cd_loop').textContent=cd.loop_seconds||'-';
  $('gate_hint').textContent = cd.paused ? ('⛔ 已暂停：'+cd.paused+'（点「解除暂停」）')
    : (cd.backoff_left>0 ? ('⏳ 退避中 '+cd.backoff_left+'s（第 '+cd.fails+' 次失败）')
    : ('正常'+(cd.fails?(' · 连续失败 '+cd.fails):'')));
  if($('ops_log')) $('ops_log').textContent=(S.ops_log&&S.ops_log.length)?S.ops_log.join('\n'):'（还没有输出）';
  if(S.followup_queue!==undefined){const el=$('p_who');el.title='待回填追问 '+S.followup_queue+' 条';}
  $('cards').innerHTML=CARDS.map(([k,n])=>`<div class="card"><div class="k">${n}</div><div class="v">${sp[k]??'-'}</div></div>`).join('')
   +`<div class="card"><div class="k">已回复</div><div class="v">${(st.replied||[]).length}</div></div>`
   +`<div class="card"><div class="k">快照/周报</div><div class="v">${S.snapshots??0}/${(S.weekly||[]).length}</div></div>`
   +(st.paused?`<div class="card"><div class="k">⚠ 熔断</div><div class="v" style="font-size:13px;color:var(--bad)">${st.paused}</div></div>`:'');
  const editing=!!(document.activeElement&&document.activeElement.id&&/^(cfg_|m_)/.test(document.activeElement.id));
  const sw=[['auto_reply','自动回复'],['auto_post','自动发帖'],['auto_followup','楼中楼跟进'],['weekly_report','周报'],['model_polish','模型润色']];
  if(!editing){
  $('switches').innerHTML=sw.map(([k,n])=>`<label class="sw"><input type="checkbox" ${S.settings[k]?'checked':''} onchange="toggle('${k}',this.checked)"><span>${n}</span></label>`).join(' ');
  const f1=[['max_posts_per_day','每日发帖上限','number'],['max_writes_per_day','每日写上限','number'],
            ['max_replies_per_round','每轮最多回几条','number'],
            ['min_gap_seconds','最小间隔(秒)','number'],['followup_limit','跟进上限','number'],['loop_seconds','循环间隔(秒)','number']];
  $('forms1').innerHTML=f1.map(([k,n,t])=>`<label class="f">${n}<input id="cfg_${k}" type="${t}" value="${S.settings[k]??''}"></label>`).join('');
  const f2=[['circle_id','圈子 id','text'],['post_times','发帖时段(逗号分隔)','text'],
            ['persona_name','人设名','text'],['persona_tone','人设语气','text']];
  $('forms2').innerHTML=f2.map(([k,n,t])=>{const v=Array.isArray(S.settings[k])?S.settings[k].join(','):(S.settings[k]??'');
    return `<label class="f">${n}<input id="cfg_${k}" type="${t}" value="${v}" style="width:260px"></label>`}).join('');
  }
  const m=S.settings.model||{};
  if(!editing){
  $('m_base').value=m.base_url||'https://api.deepseek.com';
  $('m_key').value='';
  if(m.api_key)$('m_key').placeholder='已保存 · 留空不修改';
  renderModels(m.models||[], m.default||'');
  }
  const mst=$('m_state');
  if(mst && !$('m_key').dataset.editing){
    if(!m.api_key){mst.textContent='● 未配置';mst.className='pill';mst.style.color='';mst.style.borderColor='';}
    else if(m.last_error){mst.textContent='● '+(m.last_error.indexOf('HTTP')>=0?'密钥无效':'连接异常');mst.className='pill';mst.title=m.last_error;mst.style.color='#ff5c5c';mst.style.borderColor='#5a2a2a';}
    else {mst.textContent='● 已配置';mst.className='pill on';mst.style.color='';mst.style.borderColor='';}
  }
  const kEl=$('m_key');
  if(kEl && !kEl.dataset.bound){
    kEl.dataset.bound='1';
    kEl.addEventListener('input',function(){var s=$('m_state');if(!s)return;
      if(this.value.trim()){this.dataset.editing='1';s.textContent='● 待保存';s.className='pill';s.style.color='#ffb020';s.style.borderColor='#5a4a20';}
      else{delete this.dataset.editing;}});
  }
  $('logtabs').innerHTML=['reply','post','dm','system'].map(t=>`<button class="${t===LOGTYPE?'act':''}" onclick="LOGTYPE='${t}';renderLog()">${({reply:'回复',post:'发帖',dm:'私信',system:'系统'})[t]}</button>`).join('');
  renderLog();
  const tb=$('feeds').querySelector('tbody');
  tb.innerHTML='<tr><th>feedId</th><th>内容</th></tr>'+(S.feeds||[]).map(x=>`<tr><td>${x.feedId}</td><td>${x.content}</td></tr>`).join('');
  renderPlan();
}
function renderPlan(){
  const p=S.plan||{}, rows=p.posts||[];
  if($('plan_hint')) $('plan_hint').textContent=p.day?`${p.day} · ${p.count} 条`:'还没有计划（点「重算今日计划」或启动调度）';
  const tb=$('plan')&&$('plan').querySelector('tbody');
  if(tb) tb.innerHTML='<tr><th>时间</th><th>时段</th><th>状态</th><th>文案</th></tr>'+rows.map(x=>{
    const t=(x.at||'').slice(11,16);
    const state=x.done?'<span style="color:var(--ok)">已发</span>':(x.missed?'<span style="color:var(--warn)">错过</span>':'<span class="hint">待发</span>');
    return `<tr><td>${t}</td><td>${x.label||x.scene}${x.when?'·'+({early:'早',late:'晚'})[x.when]:''}</td><td>${state}</td><td>${(x.text||'').slice(0,30)}</td></tr>`;
  }).join('');
  const tt=$('tasks')&&$('tasks').querySelector('tbody');
  const names={plan:'生成计划',post:'按时发帖',reply:'回复评论',comment:'去别人帖下评论',follow_back:'回关新粉',followup_scan:'追问入队',feeds_refresh:'刷新我的帖子',snapshot:'记快照'};
  const tasks=S.tasks||{};
  if(tt) tt.innerHTML='<tr><th>任务</th><th>上次</th><th>上次结果</th></tr>'+Object.keys(names).map(k=>{
    const t=tasks[k]||{};
    return `<tr><td>${names[k]}</td><td>${t.at||'—'}</td><td class="hint">${(t.result||'—').slice(0,60)}</td></tr>`;
  }).join('');
}
function renderLog(){
  const arr=(S.logs||{})[LOGTYPE]||[];
  const q=($('logq').value||'').trim();
  const lim=Number($('loglimit').value||80);
  const flt=arr.filter(x=>!q||JSON.stringify(x).includes(q)).slice(0,lim);
  $('logbox').textContent=flt.length?flt.map(x=>`${x.at}  ${x.ok?'✓':'✗'}  ${x.msg}`).join('\n'):'（暂无）';
  document.querySelectorAll('#logtabs button').forEach((b,i)=>b.className=(['reply','post','dm','system'][i]===LOGTYPE)?'act':'');
}
async function clearLog(){
  await fetch('/api/logs/clear',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:LOGTYPE})});
  load();
}
function svgLine(series,color,W,H,pmin,pmax){
  if(!series.length)return '';
  const step=series.length>1?W/(series.length-1):W;
  const pts=series.map((v,i)=>[i*step, H-((v-pmin)/(pmax-pmin||1))*(H-8)-4]);
  const d=pts.map((p,i)=>(i?'L':'M')+p[0].toFixed(1)+' '+p[1].toFixed(1)).join(' ');
  const area=d+` L ${W} ${H} L 0 ${H} Z`;
  return `<path d="${area}" fill="${color}" opacity="0.10"/><path d="${d}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round"/>`
   + pts.map(p=>`<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="2.5" fill="${color}"/>`).join('');
}
async function drawChart(){
  const r=await fetch('/api/series');const s=await r.json();
  const key=$('chart_metric').value, data=s[key]||[];
  $('chart_hint').textContent=data.length?`${data.length} 个快照 · 最新 ${data[data.length-1]}`:'还没有快照，点「记录快照」累积数据';
  if(!data.length){$('chart').innerHTML='<div class="hint" style="padding:40px;text-align:center">暂无数据</div>';return;}
  const W=960,H=200,pad=6;
  const mn=Math.min(...data),mx=Math.max(...data);
  const lo=mn===mx?mn-1:mn, hi=mn===mx?mx+1:mx;
  const colors={followers:'#4c8dff',visitors:'#37d67a',circle_exposure:'#ffb020',posts_exposure:'#b07cff'};
  $('chart').innerHTML=`<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="width:100%;height:200px">
     <line x1="0" y1="${H-1}" x2="${W}" y2="${H-1}" stroke="#232935"/>
     ${svgLine(data,colors[key]||'#4c8dff',W,H,lo,hi)}
   </svg>`;
}
async function loadWeek(){
  const r=await fetch('/api/stats/week');const w=await r.json();
  const items=[['粉丝',w.account?.followers],['粉丝增量',w.fans_new],['访客',w.account?.visitors],
               ['本周发帖',w.posts_week],['回复评论',w.comments_total],['本周浏览',w.exposure_week],
               ['累计浏览',w.exposure_total],['校园圈新帖',w.circle_posts_week],['校园圈浏览',w.circle_exposure_week]];
  $('week').innerHTML=items.map(([n,v])=>`<div class="card"><div class="k">${n}</div><div class="v">${v??'-'}</div></div>`).join('');
}
async function act(path,body){
  const box=document.querySelector('.pane.on pre')||$('out');
  box.textContent='运行中…';
  const r=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})});
  const j=await r.json();
  box.textContent=(j.out||j.err||JSON.stringify(j)).slice(-3000);
  if(path==='model/test')$('m_out').textContent=box.textContent;
  load();
}
async function toggle(k,v){await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({[k]:v})});load();}
async function saveCfg(){
  const o={};
  ['max_posts_per_day','max_writes_per_day','min_gap_seconds','followup_limit','loop_seconds'].forEach(k=>{const e=$('cfg_'+k);if(e)o[k]=Number(e.value)});
  ['circle_id','persona_name','persona_tone'].forEach(k=>{const e=$('cfg_'+k);if(e)o[k]=e.value.trim()});
  const pt=$('cfg_post_times');if(pt)o.post_times=pt.value.split(',').map(s=>s.trim()).filter(Boolean);
  await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(o)});
  $('out').textContent='设置已保存';load();
}
async function toggleEdit(){const c=$('m_custom');c.classList.toggle('hide');}
function renderModels(models,def){
  $('m_list').innerHTML=(models||[]).map(m=>`
    <div class="mrow ${m.id===def?'def':''}" onclick="setDefault('${m.id}')" style="cursor:pointer">
      <span style="width:18px;text-align:center;color:${m.id===def?'var(--acc)':'var(--dim)'}">${m.id===def?'●':'○'}</span>
      <input value="${m.id}" readonly onclick="event.stopPropagation()">
      <input value="${m.name||m.id}" onchange="renameModel('${m.id}',this.value)" onclick="event.stopPropagation()">
      <span class="del" title="删除" onclick="event.stopPropagation();delModel('${m.id}')">🗑</span>
      <span class="hint" style="width:64px;text-align:right">${m.id===def?'当前使用':'点我切换'}</span>
    </div>`).join('')||'<div class="hint">还没有模型，点「一键获取模型」或手动添加</div>';
}
async function addModel(){
  const id=$('m_newid').value.trim(); if(!id) return;
  const name=$('m_newname').value.trim()||id;
  await fetch('/api/model/add',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,name})});
  $('m_newid').value='';$('m_newname').value='';load();
}
async function delModel(id){
  await fetch('/api/model/remove',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});load();
}
async function renameModel(id,name){
  await fetch('/api/model/rename',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,name})});
}
async function setDefault(id){
  await fetch('/api/model/default',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});load();
}
async function fetchModels(){
  $('m_out').textContent='正在获取模型列表…';
  const body={api_key:$('m_key').value.trim(),base_url:$('m_base').value.trim()};
  const r=await fetch('/api/models',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const j=await r.json();
  $('m_out').textContent=j.out||j.err||'';
  load();
}
async function verifyModel(){
  $('m_out').textContent='正在校验连接…';
  const body={api_key:$('m_key').value.trim(),base_url:$('m_base').value.trim()};
  const r=await fetch('/api/model/verify',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const j=await r.json();
  $('m_out').textContent=(j.ok?'✅ ':'❌ ')+(j.out||'');
  delete $('m_key').dataset.editing; load();
}
async function saveModel(){
  const m=S.settings.model||{};
  const k=$('m_key').value.trim();
  if(k){ m.api_key=k; m.enabled=true; }
  m.base_url=$('m_base').value.trim()||'https://api.deepseek.com';
  await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:m})});
  delete $('m_key').dataset.editing;
  $('m_out').textContent='已保存，正在校验…';
  await verifyModel();
}
const HINTS={post:'写一条 80 字以内的动态',reply:'回一句 30 字以内的评论',followup:'接着回 25 字以内',dm:'回一条 30 字以内的私信'};
function hintTask(){$('t_hint').textContent=HINTS[$('t_kind').value]||'';}
async function loadCtx(){
  const f=$('t_feed').value.trim();
  const r=await fetch('/api/test/context?feed_id='+encodeURIComponent(f));const j=await r.json();
  $('t_ctx').textContent=(j.system||j.err||'（空）');
}
async function genTest(){
  const body={kind:$('t_kind').value,prompt:$('t_prompt').value,feed_id:$('t_feed').value.trim()};
  $('t_out').textContent='生成中…';
  const r=await fetch('/api/test/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const j=await r.json();
  $('t_out').textContent=j.ok?(j.text+'\n\n— '+j.ms+'ms · '+j.context_brief):('失败：'+j.err+(j.text?('\n\n'+j.text):''));
}
async function genAndPost(){
  const body={kind:'post',prompt:$('t_prompt').value,feed_id:$('t_feed').value.trim()};
  const r=await fetch('/api/test/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const j=await r.json();
  if(!j.ok){$('t_out').textContent='生成失败：'+j.err;return;}
  const d=await fetch('/api/test/dry_post',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:j.text})});
  const jd=await d.json();
  $('t_out').textContent=j.text+'\n\n— dry-run 参数 —\n'+(jd.out||jd.err||'');
}
async function apiTest(kind){
  $('t_api').textContent='测试中…';
  const body={feed_id:$('t_feed').value.trim(), text:$('t_prompt').value, kind:kind};
  const r=await fetch('/api/test/'+kind,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const j=await r.json();
  $('t_api').textContent=(j.out||j.err||JSON.stringify(j)).slice(0,4000);
}
window.onerror=function(m,s,l){var b=document.getElementById('errbar');if(b){b.style.display='block';b.textContent='脚本错误：'+m+'（第 '+l+' 行）';}return false;};
function safe(fn){try{var r=fn();if(r&&r.catch)r.catch(function(e){console.error(e);var b=document.getElementById('errbar');if(b){b.style.display='block';b.textContent='请求失败：'+e.message;}});}catch(e){console.error(e);}}
safe(load);safe(loadWeek);safe(hintTask);safe(loadCtx);
setInterval(function(){safe(load);},15000);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj):
        self._send(200, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json")

    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        p = u.path
        if p in ("/", "/index.html"):
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif p == "/api/state":
            st = api_state()
            st["snapshots"] = len(load(SNAP, {}))
            self._json(st)
        elif p == "/api/logs":
            qs = parse_qs(u.query)
            t = (qs.get("type") or ["reply"])[0]
            try:
                n = max(1, min(1000, int((qs.get("limit") or ["80"])[0])))
            except (TypeError, ValueError):
                n = 80
            self._json({"type": t, "items": logbus.read(t, n)})
        elif p == "/api/stats":
            qs = parse_qs(u.query)
            force = (qs.get("force") or ["0"])[0] in ("1", "true", "yes")
            self._json({"stats": quick_stats(force=force), "ttl": STATS_TTL})
        elif p == "/api/test/context":
            qs = parse_qs(u.query)
            fid = (qs.get("feed_id") or [""])[0]
            r = run(["-c", "import json,context;print(json.dumps(context.build(%r),ensure_ascii=False))" % fid], timeout=60)
            try:
                self._json(json.loads(r["out"][r["out"].find("{"):]))
            except Exception:
                self._json({"err": r.get("err") or "构造失败"})
        elif p == "/api/series":
            snaps = load(SNAP, {})
            items = sorted(snaps.items())
            ser = {"at": [], "followers": [], "visitors": [], "circle_exposure": [], "posts_exposure": []}
            for at, v in items[-30:]:
                ser["at"].append(at[5:16].replace("T", " "))
                ser["followers"].append(int(v.get("followers") or 0))
                ser["visitors"].append(int(v.get("visitors") or 0))
                ser["circle_exposure"].append(sum((v.get("circle") or {}).values()))
                ser["posts_exposure"].append(int(v.get("posts_exposure") or 0))
            self._json(ser)
        elif p == "/api/stats/week":
            r = run(["stats.py", "week"], timeout=180)
            try:
                self._json(json.loads(r["out"][r["out"].find("{"):]))
            except Exception:
                self._json({"error": r.get("err") or "统计失败"})
        elif p.startswith("/reports/"):
            f = os.path.join(REPORTS, os.path.basename(p))
            if os.path.exists(f):
                self._send(200, open(f, "rb").read(), "image/png")
            else:
                self._send(404, b"no", "text/plain")
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):  # noqa: N802
        global _ops_proc
        p = urlparse(self.path).path
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        except Exception:
            body = {}
        name = p[5:] if p.startswith("/api/") else ""

        if name == "settings":
            cfg = load(SETTINGS, {})
            newm = body.get("model")
            if isinstance(newm, dict) and newm.get("api_key"):
                newm["last_error"] = ""          # 换了新 key，旧错误作废
            # 数值项夹进合理区间：面板填 0 或 99999 都不该把节奏打穿
            for k, (lo, hi) in {"max_posts_per_day": (0, 12), "max_writes_per_day": (0, 400),
                                "max_replies_per_round": (1, 60), "min_gap_seconds": (2, 600),
                                "fail_limit": (1, 20), "followup_limit": (0, 10),
                                "max_comments_per_hour": (0, 20), "max_follows_per_hour": (0, 30),
                                "posts_per_day_min": (1, 10), "posts_per_day_max": (1, 12),
                                "loop_seconds": (15, 86400)}.items():
                if k in body:
                    try:
                        body[k] = max(lo, min(hi, int(float(body[k]))))
                    except (TypeError, ValueError):
                        body.pop(k, None)
            cfg.update(body)
            save(SETTINGS, cfg)
            _stats_cache.clear()
            logbus.write("system", "设置更新: " + ", ".join(body.keys()))
            return self._json({"ok": True})

        if name == "stats/refresh":
            return self._json({"ok": True, "stats": quick_stats(force=True)})

        if name == "logs/clear":
            t = body.get("type") or "system"
            f = os.path.join(ROOT, "logs", "%s.jsonl" % t)
            if os.path.exists(f):
                open(f, "w").close()
            logbus.write("system", "清空日志: " + t)
            return self._json({"ok": True, "out": "已清空 " + t})

        if name == "ops/start":
            with _ops_lock:
                if ops_running():
                    return self._json({"ok": True, "out": "循环已在运行"})
                loop = str(int(load(SETTINGS, {}).get("loop_seconds") or 60))
                os.makedirs(os.path.dirname(OPS_LOG), exist_ok=True)
                logf = open(OPS_LOG, "ab")
                _ops_proc = subprocess.Popen([PY, "scheduler.py", "--loop", "--tick", loop], cwd=CORE,
                                             stdout=logf, stderr=subprocess.STDOUT)
            logbus.write("system", "运营调度已启动（tick %s 秒）" % loop)
            return self._json({"ok": True, "out": "调度已启动，tick %s 秒（输出写 logs/ops.log）" % loop})

        if name == "run_once":
            # 跑一轮调度（到点任务各一次）；dry=true 只演练
            args = ["scheduler.py", "--once"] + (["--dry"] if body.get("dry") else [])
            r = run(args, timeout=900)
            logbus.write("system", "跑一轮%s → %s" % ("（演练）" if body.get("dry") else "",
                                                     "OK" if r.get("ok") else "失败"), r.get("ok", False))
            return self._json(r)

        if name == "plan/rebuild":
            r = run(["scheduler.py", "--plan"], timeout=120)
            return self._json(r)

        if name == "follow_back":
            code = ("import json,engagement;print(json.dumps(engagement.do_follow_back(dry=%s),"
                    "ensure_ascii=False))") % ("True" if body.get("dry") else "False")
            r = run(["-c", code], timeout=600)
            return self._json(r)

        if name == "comment_others":
            code = ("import json,engagement;print(json.dumps(engagement.do_comment_others(dry=%s),"
                    "ensure_ascii=False))") % ("True" if body.get("dry") else "False")
            r = run(["-c", code], timeout=600)
            return self._json(r)

        if name == "resume":
            r = run(["daily_ops.py", "--resume"], timeout=60)
            return self._json(r)

        if name == "ops/stop":
            with _ops_lock:
                if _ops_proc and _ops_proc.poll() is None:
                    _ops_proc.terminate()
                    try:
                        _ops_proc.wait(timeout=8)
                    except Exception:
                        _ops_proc.kill()
                _ops_proc = None
            logbus.write("system", "运营循环已结束")
            return self._json({"ok": True, "out": "循环已结束"})

        if name == "state/reset":
            save(STATE, {"day": "", "posts_today": 0, "writes_today": 0, "replied": [],
                         "followups": {}, "thread_rc": {}, "posted": [], "posted_log": [],
                         "paused": "", "paused_at": 0.0, "fails": 0,
                         "backoff": 0.0, "backoff_until": 0.0})
            logbus.write("system", "运行状态已重置（含暂停与退避）")
            return self._json({"ok": True, "out": "状态已重置"})

        if name == "feeds/reload":
            return self._json(reload_feeds())

        if name == "dm":
            uid, text = (body.get("user_id") or "").strip(), (body.get("text") or "").strip()
            if not uid or not text:
                return self._json({"ok": False, "out": "需要 user_id 和 text"})
            if (load(SETTINGS, {}).get("model_polish")):
                code = ("import sys;sys.path.insert(0,'.');import model,json;from huyou_write_proto import dm_send;"
                        "t=model.polish(%r,'dm');print(json.dumps({'text':t,'resp':dm_send(%r,t,dry=False)},ensure_ascii=False))") % (text, uid)
            else:
                code = ("import json;from huyou_write_proto import dm_send;"
                        "print(json.dumps({'resp':dm_send(%r,%r,dry=False)},ensure_ascii=False))") % (uid, text)
            r = run(["-c", code])
            ok = '"status": 100000' in (r.get("out") or "")
            logbus.write("dm", "→ %s：%s" % (uid, text[:24]), ok)
            return self._json({"ok": ok, "out": r.get("out") or r.get("err")})

        if name == "follow":
            uid = (body.get("user_id") or "").strip()
            if not uid:
                return self._json({"ok": False, "out": "需要 user_id"})
            code = ("import json;from huyou_client import load_session;from huyou_write_proto import send;"
                    "s=load_session();print(json.dumps(send('/330000/v6/user_relations/create',"
                    "{'follower_user_id':s['user_id'],'follow_user_id':%r,'relation_type':1,"
                    "'app_key_vs':'6.23.1','flyer':__import__('time').strftime('%%s')+'000',"
                    "'log_user_id':s['user_id'],'appid':'330000'},dry=False),ensure_ascii=False))" % uid)
            r = run(["-c", code])
            ok = '"status": 100000' in (r.get("out") or "")
            logbus.write("system", "关注 %s → %s" % (uid, "OK" if ok else "失败"), ok)
            return self._json({"ok": ok, "out": r.get("out") or r.get("err")})

        if name == "post_n":
            cnt = int(body.get("n") or 1)
            r = run(["daily_ops.py", "--post", str(cnt)])
            logbus.write("post", "发帖 x%d → %s" % (cnt, "OK" if r.get("ok") else "失败"), r.get("ok", False))
            return self._json(r)

        cmds = {"check": ["daily_ops.py", "--check"], "reply": ["daily_ops.py", "--reply"],
                "weekly": ["weekly_report.py"], "weekly_image": ["report_image.py"],
                "snapshot": ["stats.py", "snapshot"],
                "followup/scan": ["followup.py", "scan"],
                "followup/ui": ["ui_followup.py"]}
        if name in cmds:
            r = run(cmds[name])
            tag = {"check": "system", "reply": "reply", "weekly": "post",
                   "weekly_image": "system", "snapshot": "system",
                   "followup/scan": "reply", "followup/ui": "reply"}[name]
            logbus.write(tag, "%s → %s" % (name, "OK" if r.get("ok") else "失败"), r.get("ok", False))
            return self._json(r)

        if name == "model/verify":
            cfg_all = load(SETTINGS, {})
            m = cfg_all.get("model") or {}
            key = (body.get("api_key") or "").strip() or m.get("api_key") or ""
            base = (body.get("base_url") or m.get("base_url") or "https://api.deepseek.com").rstrip("/")
            cand = base if base.endswith("/v1") else base + "/v1"
            ok, detail, models = False, "", []
            if not key:
                detail = "没有 api_key"
            else:
                try:
                    req = urllib.request.Request(cand + "/models",
                                                 headers={"Authorization": "Bearer " + key})
                    with urllib.request.urlopen(req, timeout=20) as r:
                        d = json.loads(r.read().decode("utf-8", "ignore"))
                    models = [x.get("id") for x in (d.get("data") or []) if x.get("id")]
                    ok = True
                    detail = "连接正常，可用模型 %d 个" % len(models)
                except urllib.error.HTTPError as e:
                    detail = "HTTP %d：%s" % (e.code, "密钥无效或已过期" if e.code in (401, 403) else "服务端拒绝")
                except Exception as e:
                    detail = "连接失败：" + str(e)[:120]
            m["last_error"] = "" if ok else detail
            if ok and models:
                old = m.get("models") or []
                names = {x.get("id"): (x.get("name") or x.get("id")) for x in old}
                m["models"] = [{"id": i, "name": names.get(i, i)} for i in models] + \
                              [x for x in old if x.get("id") not in models]
                if m.get("default") not in models:
                    m["default"] = models[0]
            cfg_all["model"] = m
            save(SETTINGS, cfg_all)
            logbus.write("system", "模型校验：" + detail, ok)
            return self._json({"ok": ok, "out": detail, "models": models})

        if name == "models":
            cfg = (load(SETTINGS, {}) or {}).get("model") or {}
            key = (body.get("api_key") or "").strip() or cfg.get("api_key") or ""
            base = (body.get("base_url") or cfg.get("base_url") or "https://api.deepseek.com").rstrip("/")
            cand = base if base.endswith("/v1") else base + "/v1"
            got, err = [], ""
            try:
                req = urllib.request.Request(cand + "/models",
                                             headers={"Authorization": "Bearer " + key} if key else {})
                with urllib.request.urlopen(req, timeout=20) as r:
                    d = json.loads(r.read().decode("utf-8", "ignore"))
                got = [{"id": m.get("id"), "name": m.get("id")} for m in (d.get("data") or []) if m.get("id")]
            except Exception as e:
                err = str(e)[:120]
            if not got:
                got = [{"id": "deepseek-chat", "name": "DeepSeek-Chat"},
                       {"id": "deepseek-reasoner", "name": "DeepSeek-Reasoner"},
                       {"id": "deepseek-v4-pro", "name": "DeepSeek-V4-Pro"},
                       {"id": "deepseek-flash", "name": "DeepSeek-Flash"}]
                err = (err + " · 已回退内置候选") if err else "已回退内置候选"
            m = dict(cfg)
            old_ids = [x.get("id") for x in (m.get("models") or [])]
            new_ids = [x["id"] for x in got]
            merged = list(got) if new_ids else (m.get("models") or [])
            keep = [x for x in (m.get("models") or []) if x.get("id") not in set(new_ids)]
            m["models"] = merged + keep
            if m.get("default") not in {x.get("id") for x in m["models"]}:
                m["default"] = got[0]["id"] if got else ""
            m["base_url"] = base
            m.setdefault("enabled", True)
            m["last_error"] = err if ("401" in err or "403" in err or "Invalid" in err) else ""
            cfg_all = load(SETTINGS, {})
            cfg_all["model"] = m
            save(SETTINGS, cfg_all)
            logbus.write("system", "获取模型 %d 个%s" % (len(got), ("（" + err + "）") if err else ""))
            changed = len(set(new_ids) - set(old_ids))
            msg = "获取到 %d 个模型" % len(got)
            if changed:
                msg += "，新增 %d 个" % changed
            elif new_ids:
                msg += "（与已有目录一致，已按返回顺序刷新）"
            if err:
                msg += "；" + err
            return self._json({"ok": True, "out": msg, "models": got})

        if name == "model/rename":
            cfg_all = load(SETTINGS, {})
            m = cfg_all.get("model") or {}
            for x in (m.get("models") or []):
                if x.get("id") == (body.get("id") or ""):
                    x["name"] = (body.get("name") or x["name"])
            cfg_all["model"] = m
            save(SETTINGS, cfg_all)
            return self._json({"ok": True, "out": "已重命名"})

        if name in ("model/add", "model/remove", "model/default"):
            cfg_all = load(SETTINGS, {})
            m = cfg_all.get("model") or {}
            models = m.get("models") or []
            mid = (body.get("id") or "").strip()
            if name == "model/add" and mid:
                if mid not in {x.get("id") for x in models}:
                    models.append({"id": mid, "name": (body.get("name") or mid)})
                m["default"] = m.get("default") or mid
            elif name == "model/remove":
                models = [x for x in models if x.get("id") != mid]
                if m.get("default") == mid:
                    m["default"] = models[0]["id"] if models else ""
            elif name == "model/default":
                m["default"] = mid
            m["models"] = models
            m["enabled"] = True
            cfg_all["model"] = m
            save(SETTINGS, cfg_all)
            return self._json({"ok": True, "out": "已更新模型目录"})

        if name == "test/generate":
            kind = body.get("kind") or "reply"
            prompt = body.get("prompt") or ""
            fid = body.get("feed_id") or ""
            code = ("import json,model;"
                    "print(json.dumps(model.generate(%r,%r,%r),ensure_ascii=False))" % (kind, prompt, fid))
            r = run(["-c", code], timeout=120)
            try:
                self._json(json.loads(r["out"][r["out"].find("{"):]))
            except Exception:
                self._json({"ok": False, "err": (r.get("err") or r.get("out") or "调用失败")[:300]})
            return

        if name == "test/read":
            fid = body.get("feed_id") or "1490202348155517696"
            r = run(["-c", "import json;from huyou_client import call;"
                            "d=call('/v7/feeds/show',{'feed_id':%r});"
                            "sf=(d.get('data') or {}).get('sourceFeed') or {};"
                            "print(json.dumps({'status':d.get('status'),'content':(sf.get('content') or '')[:80],"
                            "'exposure':sf.get('exposureCount'),'comments':sf.get('commentCount')},ensure_ascii=False))" % fid], timeout=60)
            return self._json({"out": r.get("out") or r.get("err")})

        if name in ("test/dry_post", "test/dry_comment", "test/dry_dm"):
            text = body.get("text") or body.get("prompt") or "测试文案"
            if name == "test/dry_post":
                code = ("import json;from huyou_write_proto import post_text;"
                        "print(json.dumps(post_text(%r,dry=True),ensure_ascii=False)[:1200])" % text)
            elif name == "test/dry_comment":
                fid = body.get("feed_id") or "1490202348155517696"
                code = ("import json;from huyou_write_proto import comment;"
                        "print(json.dumps(comment(%r,%r,dry=True),ensure_ascii=False)[:1200])" % (fid, text))
            else:
                code = ("import json;from huyou_write_proto import dm_send;"
                        "print(json.dumps(dm_send('1467225493135894016',%r,dry=True),ensure_ascii=False)[:1200])" % text)
            r = run(["-c", code], timeout=60)
            return self._json({"out": r.get("out") or r.get("err")})

        if name == "test/stats":
            r = run(["stats.py", "week"], timeout=180)
            return self._json({"out": r.get("out") or r.get("err")})

        if name == "test/followup":
            import io
            q = load(os.path.join(CORE, "followup_queue.json"), [])
            return self._json({"out": json.dumps(q, ensure_ascii=False, indent=1)[:3000]})

        if name == "model/test":
            cfg = (load(SETTINGS, {}) or {}).get("model") or {}
            if not cfg.get("api_key"):
                return self._json({"ok": False, "out": "未配置 api_key"})
            try:
                out = model_polish("今天食堂的饭很好吃")
                logbus.write("system", "模型测试成功")
                return self._json({"ok": True, "out": out})
            except Exception as e:
                logbus.write("system", "模型测试失败: " + str(e)[:80], ok=False)
                return self._json({"ok": False, "out": "调用失败: " + str(e)[:200]})

        self._send(404, b"not found", "text/plain")

    def log_message(self, *a):
        return


def _tail_file(path: str, n: int = 12) -> list:
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            return [ln.rstrip("\n") for ln in f.readlines()[-n:]]
    except Exception:
        return []


def api_state() -> dict:
    cfg = load(SETTINGS, {})
    q = load(os.path.join(CORE, "followup_queue.json"), [])
    st = load(STATE, {})
    plan = load(os.path.join(CORE, "plan_today.json"), {})
    return {"settings": cfg, "state": st,
            "feeds": [{"feedId": f.get("feedId"), "content": (f.get("content") or "")[:30]}
                      for f in load(FEEDS, [])],
            "stats": quick_stats(), "logs": logbus.tail(20), "countdown": countdown(),
            "weekly": load(WEEKLY, [])[-3:],
            "reports": sorted(os.listdir(REPORTS))[-6:] if os.path.isdir(REPORTS) else [],
            "followup_queue": len(q) if isinstance(q, list) else 0,
            "ops_log": _tail_file(OPS_LOG, 8),
            "plan": plan if isinstance(plan, dict) else {},
            "tasks": st.get("tasks") or {},
            "emoji_count": len((load(os.path.join(CORE, "emoji_codes.json"), {}) or {}).get("all") or [])}


def main() -> None:
    port = 8899
    if "--port" in sys.argv:
        port = int(sys.argv[sys.argv.index("--port") + 1])
    print("狐友运营面板 v2: http://127.0.0.1:%d" % port, flush=True)
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    threading.Thread(target=quick_stats, daemon=True).start()   # 预热统计缓存
    srv.serve_forever()


if __name__ == "__main__":
    main()
