# -*- coding: utf-8 -*-
"""受控提权工具：admin（经 sm-admind unix socket 执行 apt）。"""
import json
import socket

from core.config import *  # noqa: F401,F403

def tool_admin(action: str, packages=None):
    payload = {"action": action}
    if packages:
        payload["packages"] = packages
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(900)
        s.connect(ADMIND_SOCK)
        s.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        s.close()
        return json.loads(buf.decode("utf-8", "replace").strip() or "{}")
    except Exception as e:
        return {"error": f"admind 调用失败：{e}"}
