# -*- coding: utf-8 -*-
"""记忆模块（可拔插）。

核心 agent 只调用本模块的统一接口，不关心后端实现：
- 默认后端：sqlite（facts/tasks + FTS5 全文索引）
- 切换后端：SM_MEMORY_BACKEND=名字（先 register_backend 注册）
- 新增后端：继承 core.memory.base.MemoryBackend 并注册即可，无需改 agent 核心
"""
import os

from core.memory.base import MemoryBackend

_BACKENDS = {}
_backend = None


def register_backend(name: str, factory) -> None:
    _BACKENDS[str(name)] = factory


def available_backends():
    return sorted(_BACKENDS)


def _build():
    name = (os.environ.get("SM_MEMORY_BACKEND") or "sqlite").strip().lower()
    if name not in _BACKENDS:
        raise RuntimeError(f"未知记忆后端 {name!r}，可用：{available_backends()}")
    return _BACKENDS[name]()


def backend():
    global _backend
    if _backend is None:
        _backend = _build()
        _backend.init()
    return _backend


def reset():
    """测试用：丢弃当前后端实例。"""
    global _backend
    _backend = None


# ---------- 统一接口（agent 核心只依赖这些） ----------
def init():
    return backend()


def remember(key, value, tag="", source="agent", trust=1, trusted=None):
    # 兼容旧接口：trusted=True/False 等价于 trust=1/0
    if trusted is not None:
        trust = 1 if trusted else 0
    return backend().remember(key, value, tag=tag, source=source, trust=trust)


def forget(key):
    return backend().forget(key)


def recall(query="", limit=8, trusted_only=False):
    return backend().recall(query, limit=limit, trusted_only=trusted_only)


def record_task(task_id, task, status, summary, result="", steps=0, elapsed_sec=0.0):
    return backend().record_task(task_id, task, status, summary,
                                 result=result, steps=steps, elapsed_sec=elapsed_sec)


def recent_tasks(n=3):
    return backend().recent_tasks(n)


def build_context(task="", max_chars=None):
    return backend().build_context(task, max_chars=max_chars)


def stats():
    try:
        return backend().stats()
    except Exception as e:
        return {"error": str(e)}


# ---------- 内置后端注册（懒加载，避免循环依赖） ----------
def _sqlite_factory():
    from core.memory.sqlite_backend import SQLiteMemory
    return SQLiteMemory()


register_backend("sqlite", _sqlite_factory)
