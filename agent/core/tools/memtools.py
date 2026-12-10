# -*- coding: utf-8 -*-
"""记忆工具：remember / recall / forget。"""
import memory

def tool_remember(key: str, value: str, tag: str = "", trusted: bool = True):
    return memory.remember(key, value, tag=tag, source="agent", trust=1 if trusted else 0)


def tool_recall(query: str = "", limit: int = 8):
    return memory.recall(query, limit=limit)


def tool_forget(key: str):
    return memory.forget(key)
