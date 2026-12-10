# -*- coding: utf-8 -*-
"""技能工具：按需加载 skills/*.md。"""
from pathlib import Path

from core.config import *  # noqa: F401,F403
from core.skills import SKILLS
from .paths import truncate_output

def tool_skill(name: str):
    meta = SKILLS.get(name)
    if not meta:
        return {"error": f"没有技能：{name}", "available": list(SKILLS)}
    try:
        text = Path(meta["path"]).read_text(encoding="utf-8")
    except Exception as e:
        return {"error": f"读取技能失败：{e}"}
    return {"name": name, "content": truncate_output(text, 8000)}
