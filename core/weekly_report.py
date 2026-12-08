#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""狐友周报：每周日 12:00 以人设发一条数据总结帖。

    python weekly_report.py --dry      # 只打印文案，不发
    python weekly_report.py            # 真发（并写 history）

数据来自 `stats.py week`；文案走人设（鲸鱼娘 / 大肥鱼），不用模板腔。
和日常循环共用一套安全闸：`auto_reply/auto_post` 不管它，但**暂停/退避生效**
（`daily_ops.gate`），发出去的这一条也计入 `writes_today`（不然周报会绕过每日写上限）。
"""
from __future__ import annotations

import json
import os
import random
import sys

from huyou_write_proto import post_text
import stats

HERE = os.path.dirname(os.path.abspath(__file__))
HIST = os.path.join(HERE, "weekly_history.json")
FEEDS = os.path.join(HERE, "own_feeds.json")


def _load(p, d):
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return d


def _save(p, d) -> None:
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def fmt(n) -> str:
    return "0" if n is None else str(n)


def compose(w: dict) -> str:
    acc = w.get("account") or {}
    fans, fans_new = int(acc.get("followers") or 0), int(w.get("fans_new") or 0)
    vis, vis_new = int(acc.get("visitors") or 0), int(w.get("visitors_new") or 0)
    lines = ["唔，本周小结，本鲸自己报个数。"]

    if acc.get("error"):
        lines.append("这周的账号数本鲸没读到（接口没回），先记个大概。")
    elif w.get("has_base") and fans_new:
        lines.append("粉丝 %s 个，比上周多了 %s 个——谢谢你们愿意看本鲸吃饭。" % (fans, fans_new))
    else:
        lines.append("粉丝 %s 个，访客 %s 位。数字不大，但每一个都是真的。" % (fans, vis))

    lines.append("这周发了 %s 条帖子，回了 %s 条评论，被看见 %s 次。"
                 % (fmt(w.get("posts_week")), fmt(w.get("comments_total")), fmt(w.get("exposure_week"))))
    lines.append("到现在为止，本鲸的帖子一共被看了 %s 次。" % fmt(w.get("exposure_total")))

    if w.get("circle_posts_week"):
        lines.append("顺带看了眼校园圈：这周新冒出来 %s 条帖子，加起来被看了 %s 次。"
                     % (w["circle_posts_week"], fmt(w.get("circle_exposure_week"))))
    else:
        lines.append("校园圈这周有点安静，本鲸先去逛两圈。")

    lines.append(random.choice([
        "下周继续干饭，继续吞 token，尾巴一直摇着。",
        "数据是冷的，饭是热的。下周见。",
        "本鲸没什么大志向，只希望碗里别空。",
    ]))
    return "\n".join(lines)


def main() -> None:
    dry = "--dry" in sys.argv
    import daily_ops
    daily_ops.start_round()
    st = daily_ops.load_state()
    why = daily_ops.gate(st)
    if why and not dry:
        print("暂停/退避中（%s），本周不发。" % why)
        return
    w = stats.week()
    text = compose(w)
    print(text)
    if dry:
        return
    if int(st.get("writes_today", 0)) >= int(daily_ops._CFG.get("max_writes_per_day") or 40):
        print("达到今日写上限，本周不发。")
        return
    r = post_text(text, dry=False)
    resp = r.get("resp") or {}
    ok = isinstance(resp, dict) and resp.get("status") == 100000
    print("发布:", "OK" if ok else resp)
    if not ok:
        daily_ops.note_fail(st, "weekly:" + str((resp or {}).get("status")))
        daily_ops.save_json(daily_ops.STATE, st)
        return
    fid = str((resp.get("data") or {}).get("newFeedId") or "")
    st["writes_today"] = int(st.get("writes_today", 0)) + 1
    daily_ops.note_success(st)
    daily_ops.save_json(daily_ops.STATE, st)
    hist = _load(HIST, [])
    hist.append({"at": w["at"], "feedId": fid, "stats": w, "text": text})
    _save(HIST, hist[-52:])
    if fid:
        feeds = [f for f in _load(FEEDS, []) if f.get("feedId") != fid]
        _save(FEEDS, ([{"feedId": fid, "content": "本周小结"}] + feeds)[:40])


if __name__ == "__main__":
    main()
