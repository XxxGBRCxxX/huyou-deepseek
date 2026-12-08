#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""周报数据卡片（PNG）生成。

    python report_image.py            # 生成到 data/reports/weekly-YYYYMMDD.png
    python report_image.py --preview  # 只打印路径

样式：深色卡片 + 鲸蓝强调色，左列指标右列数字，底部一句人设收尾。
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "data", "reports")

BG = (17, 20, 26)
CARD = (23, 26, 33)
FG = (230, 233, 239)
DIM = (139, 148, 167)
ACCENT = (76, 141, 255)
OK = (55, 214, 122)


def _font(size: int, bold: bool = False):
    cands = [
        r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\simhei.ttf",
    ]
    for p in cands:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def build(w: dict, name: str = "饭饭鲸溟月") -> str:
    os.makedirs(OUT, exist_ok=True)
    W, H = 900, 980
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)

    # 顶部
    d.rounded_rectangle([40, 40, W - 40, H - 40], radius=24, fill=CARD)
    d.text((72, 74), "本周小结", font=_font(34, True), fill=FG)
    d.text((72, 122), "%s · %s" % (name, datetime.now().strftime("%Y.%m.%d")), font=_font(18), fill=DIM)

    rows = [
        ("粉丝", str(w["account"].get("followers", 0)), ("+%d" % w["fans_new"]) if w.get("has_base") else ""),
        ("访客", str(w["account"].get("visitors", 0)), ("+%d" % w["visitors_new"]) if w.get("has_base") else ""),
        ("本周发帖", str(w.get("posts_week", 0)), ""),
        ("回复评论", str(w.get("comments_total", 0)), ""),
        ("本周浏览", str(w.get("exposure_week", 0)), ""),
        ("累计浏览", str(w.get("exposure_total", 0)), ""),
        ("校园圈新帖", str(w.get("circle_posts_week", 0)), ""),
        ("校园圈浏览", str(w.get("circle_exposure_week", 0)), ""),
    ]
    y = 180
    for i, (k, v, extra) in enumerate(rows):
        if i % 2 == 0:
            d.rounded_rectangle([72, y - 12, W - 72, y + 58], radius=14, fill=(20, 24, 31))
        d.text((100, y + 6), k, font=_font(20), fill=DIM)
        vf = _font(26, True)
        tw = d.textlength(v, font=vf)
        d.text((W - 110 - tw, y + 2), v, font=vf, fill=FG)
        if extra:
            d.text((W - 130 - tw - d.textlength(extra, font=_font(16)), y + 12), extra,
                   font=_font(16), fill=OK)
        y += 70

    d.text((72, H - 128), "数据是冷的，饭是热的。", font=_font(22), fill=ACCENT)
    d.text((72, H - 88), "下周继续干饭，继续吞 token，尾巴一直摇着。", font=_font(17), fill=DIM)

    path = os.path.join(OUT, "weekly-%s.png" % datetime.now().strftime("%Y%m%d-%H%M"))
    img.save(path, "PNG")
    return path


def main() -> None:
    import stats
    w = stats.week()
    p = build(w)
    print(p)


if __name__ == "__main__":
    main()
