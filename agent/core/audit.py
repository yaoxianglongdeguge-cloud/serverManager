# -*- coding: utf-8 -*-
"""审计：每个任务一个 JSONL，记录模型输出/工具调用/裁决/结果。"""
from datetime import datetime, timezone
import json

from core.config import *  # noqa: F401,F403

def now():
    return datetime.now(timezone.utc).isoformat()


class Audit:
    def __init__(self, task_id, label="main"):
        self.task_id = task_id
        self.label = label
        self.path = AUDIT / f"{task_id}.jsonl"
        self.todos = []

    def log(self, kind, **kw):
        rec = {"ts": now(), "kind": kind, "agent": self.label, **kw}
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception as e:
            print(f"[audit-error] {e}", flush=True)

    def sub(self, label):
        a = Audit(self.task_id, label=label)
        a.todos = self.todos
        return a

    def set_todos(self, todos):
        self.todos = todos
        self.log("plan", todos=todos)
