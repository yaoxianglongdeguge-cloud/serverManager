# -*- coding: utf-8 -*-
"""网络工具：http_fetch（经本地出口代理执行策略）。"""
import json
import urllib.error
import urllib.request

from core import redact
from core.config import *  # noqa: F401,F403
from .paths import truncate_output

def tool_http_fetch(url: str, method: str = "GET", body=None, headers=None):
    payload = json.dumps({"url": url, "method": method, "body": body,
                          "headers": headers or {}}).encode()
    req = urllib.request.Request(EGRESS, data=payload, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            data = json.loads(raw)
        except Exception:
            data = {"error": raw[:2000]}
        data["proxy_status"] = e.code
    except Exception as e:
        return {"error": f"出口代理请求失败：{e}"}
    if isinstance(data.get("body"), str):
        body, redacted = redact.redact_text(data["body"])
        data["body"] = truncate_output(body, MAX_OUTPUT * 2)
        if redacted:
            data["redacted_count"] = redacted
    return data
