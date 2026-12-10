# -*- coding: utf-8 -*-
"""路径解析与输出截断。"""
from pathlib import Path

from core.config import *  # noqa: F401,F403

def read_path(p: str) -> Path:
    """读类工具路径：允许任意可读路径（标准模式只读，不改系统）。"""
    candidate = Path(p)
    return (WORK / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()


def safe_path(p: str) -> Path:
    root = WORK.resolve()
    candidate = Path(p)
    pp = (root / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()
    if SM_MODE == "full":
        return pp
    if pp != root and root not in pp.parents:
        raise PermissionError(f"路径越界：只允许 {root} 之下")
    return pp


def truncate_output(text: str, limit: int = MAX_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    head = limit // 2
    tail = limit // 2
    return text[:head] + f"\n...[中间省略 {len(text) - head - tail} 字符]...\n" + text[-tail:]
