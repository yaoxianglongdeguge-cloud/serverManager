# -*- coding: utf-8 -*-
"""路径解析与输出截断。"""
from pathlib import Path

from core.config import *  # noqa: F401,F403

def read_path(p: str) -> Path:
    """读类工具路径：允许任意可读路径（标准模式只读，不改系统）。"""
    candidate = Path(p)
    return (WORK / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()


def safe_path(p: str) -> Path:
    """写类工具路径：默认允许任意路径（安全模型=黑名单）。

    标准模式下系统目录只读由沙箱保证（写会返回权限错误）；
    完整模式由监督者按红线拦截（如监督者/审计/策略文件）。
    """
    candidate = Path(p)
    return (WORK / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()


def truncate_output(text: str, limit: int = MAX_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    head = limit // 2
    tail = limit // 2
    return text[:head] + f"\n...[中间省略 {len(text) - head - tail} 字符]...\n" + text[-tail:]
