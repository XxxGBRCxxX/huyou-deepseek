#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""spawn 模式注入：先挂起启动 App，装好 hook 再放行，保证不错过启动阶段的请求。

    python run_spawn.py hook_http4.js out_log.txt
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
    hook = sys.argv[1] if len(sys.argv) > 1 else "hook_http4.js"
    log_path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "spawn_log.txt")
    dev = frida.get_device_manager().add_remote_device("127.0.0.1:27042")
    pid = dev.spawn([PKG])
    print("spawned pid", pid)
    session = dev.attach(pid)
    script = session.create_script(open(os.path.join(HERE, hook), encoding="utf-8").read())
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
        dev.resume(pid)
        print("resumed, log ->", log_path)
        while True:
            time.sleep(1)


if __name__ == "__main__":
    main()
