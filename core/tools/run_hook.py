#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 hook_http.js 注入正在运行的狐友，实时把 HTTP 请求写到日志文件。

    python run_hook.py [日志路径]
"""
from __future__ import annotations

import json
import os
import sys
import time

import frida

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = "com.sohu.sohuhy"


def main() -> None:
    log_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "http_log.txt")
    dev = frida.get_device_manager().add_remote_device("127.0.0.1:27042")
    session = dev.attach(PKG)
    script = session.create_script(open(os.path.join(HERE, "hook_http.js"), encoding="utf-8").read())

    with open(log_path, "a", encoding="utf-8") as f:
        def on_message(msg, data):
            if msg.get("type") == "send":
                f.write(json.dumps(msg["payload"], ensure_ascii=False) + "\n")
                f.flush()
            elif msg.get("type") == "error":
                f.write("[error] " + str(msg.get("description")) + "\n")
                f.flush()

        script.on("message", on_message)
        script.load()
        print("hooked, log ->", log_path)
        while True:
            time.sleep(1)


if __name__ == "__main__":
    main()
