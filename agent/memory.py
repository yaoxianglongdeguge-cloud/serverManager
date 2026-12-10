# -*- coding: utf-8 -*-
"""向后兼容层：记忆实现已迁移到 core/memory（可拔插后端）。

现有代码 `import memory; memory.remember(...)` 保持可用；
新增后端请改 core/memory，并用 SM_MEMORY_BACKEND 切换。
"""
from core.memory import (  # noqa: F401
    MemoryBackend,
    available_backends,
    backend,
    build_context,
    forget,
    init,
    recent_tasks,
    recall,
    record_task,
    register_backend,
    remember,
    reset,
    stats,
)
