# -*- coding: utf-8 -*-
"""用量与成本估算。"""
from core.config import *  # noqa: F401,F403

class Usage:
    def __init__(self):
        self.tokens_in = 0
        self.tokens_out = 0

    def add(self, usage):
        if not usage:
            return
        self.tokens_in += int(getattr(usage, "prompt_tokens", 0) or 0)
        self.tokens_out += int(getattr(usage, "completion_tokens", 0) or 0)

    def snap(self):
        cost = (self.tokens_in * PRICE_IN + self.tokens_out * PRICE_OUT) / 1_000_000 * USD_CNY
        return {"tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
                "cost_cny": round(cost, 4)}


USAGE_TOTAL = Usage()  # 进程级累计（自检/监控用）
