# -*- coding: utf-8 -*-
"""技能库：加载 skills/*.md，向系统提示提供技能列表。"""
from core.config import *  # noqa: F401,F403
import re

def load_skills() -> dict:
    out = {}
    try:
        for f in sorted(SKILLS_DIR.glob("*.md")):
            try:
                text = f.read_text(encoding="utf-8")
            except Exception:
                continue
            desc = ""
            for line in text.splitlines():
                s = line.strip().lstrip("#").strip()
                if s and not s.startswith("---"):
                    desc = s[:120]
                    break
            out[f.stem] = {"path": str(f), "description": desc}
    except Exception:
        pass
    return out


SKILLS = load_skills()


def skills_note() -> str:
    if not SKILLS:
        return ""
    lines = ["可用技能（用 skill(name) 加载后按步骤执行）："]
    for name, meta in SKILLS.items():
        lines.append(f"- {name}: {meta['description']}")
    return "\n".join(lines)
