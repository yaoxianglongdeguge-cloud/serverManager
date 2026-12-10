# -*- coding: utf-8 -*-
"""子代理工具：delegate（独立上下文执行子任务）。"""
import re

from core.config import *  # noqa: F401,F403
from core.state import _CURRENT

def tool_delegate(task: str, name: str = ""):
    from core.tools import TOOLS
    from core.loop import execute_loop
    label = re.sub(r"[^a-zA-Z0-9_\-]", "", name or "")[:20] or "sub"
    audit = _CURRENT.get("audit")
    if not audit:
        return {"error": "delegate 不可用（无审计上下文）"}
    sub_audit = audit.sub(label)
    sub_tools = [t for t in TOOLS
                 if t["function"]["name"] in
                 ("shell", "read", "grep", "glob", "list_dir", "http_fetch",
                  "recall", "skill")]
    try:
        res = execute_loop(
            task, sub_audit, tools=sub_tools, max_steps=DELEGATE_MAX_STEPS,
            model=MODEL, system_extra=SUBAGENT_PROMPT, allow_delegate=False,
            inject_memory=False,
        )
        return {"agent": label, "status": res.get("status"),
                "result": (res.get("result") or res.get("error") or "")[:6000]}
    except Exception as e:
        return {"agent": label, "error": f"子代理失败：{e}"}
