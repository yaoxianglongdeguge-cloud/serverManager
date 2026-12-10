# -*- coding: utf-8 -*-
"""上下文工程：机器档案注入 + 上下文压缩。"""
from core.config import *  # noqa: F401,F403
from pathlib import Path

def agents_md_note() -> str:
    parts = []
    for label, path in (("项目上下文（AGENTS.md）", AGENTS_MD),
                        ("机器档案（MACHINE.md）", BASE / "MACHINE.md")):
        try:
            if path.is_file():
                text = path.read_text(encoding="utf-8")[:4000]
                if text.strip():
                    parts.append(f"【{label}】\n" + text.strip())
        except Exception:
            pass
    return "\n\n".join(parts)


def compact_messages(messages, limit=110000):
    """上下文压缩：总量超限时，压缩较早的非系统消息（保留最近 8 条）。"""
    total = sum(len(str(m.get("content") or "")) for m in messages)
    if total <= limit:
        return 0
    trimmed = 0
    for m in messages[1:-8]:
        c = m.get("content")
        if isinstance(c, str) and len(c) > 500:
            m["content"] = c[:300] + " ...[上下文已压缩]"
            trimmed += 1
    return trimmed
