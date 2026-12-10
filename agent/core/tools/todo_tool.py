# -*- coding: utf-8 -*-
"""计划工具：todo_write。"""
from core.state import _CURRENT

def tool_todo_write(todos):
    if not isinstance(todos, list):
        return {"error": "todos 必须是数组"}
    clean = []
    for t in todos[:12]:
        if isinstance(t, dict) and t.get("content"):
            status = str(t.get("status") or "pending")
            if status not in ("pending", "in_progress", "completed"):
                status = "pending"
            clean.append({"content": str(t["content"])[:200], "status": status})
        elif isinstance(t, str):
            clean.append({"content": t[:200], "status": "pending"})
    _CURRENT["todos"] = clean
    return {"ok": True, "todos": clean,
            "pending": sum(1 for t in clean if t["status"] != "completed")}
