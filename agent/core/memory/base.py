# -*- coding: utf-8 -*-
"""记忆后端抽象：所有后端实现同一组方法，核心逻辑只依赖这个接口。

要新增后端（如向量记忆、远程记忆服务）：
1. 继承 MemoryBackend 实现方法；
2. 在 core.memory 里 register_backend("名字", 类)；
3. 设 SM_MEMORY_BACKEND=名字 即可切换，无需改 agent 核心代码。
"""


class MemoryBackend:
    name = "base"

    def init(self) -> None:
        """建表/加载索引等。"""

    def remember(self, key: str, value: str, tag: str = "", source: str = "agent",
                 trust: int = 1) -> dict:
        raise NotImplementedError

    def forget(self, key: str) -> dict:
        raise NotImplementedError

    def recall(self, query: str = "", limit: int = 8,
               trusted_only: bool = False) -> dict:
        raise NotImplementedError

    def record_task(self, task_id: str, task: str, status: str, summary: str,
                    result: str = "", steps: int = 0, elapsed_sec: float = 0.0) -> None:
        raise NotImplementedError

    def build_context(self, task: str = "", max_chars: int = None) -> str:
        raise NotImplementedError

    def stats(self) -> dict:
        raise NotImplementedError
