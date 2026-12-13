# -*- coding: utf-8 -*-
"""统一配置：所有环境变量与路径在**一个地方**读取，其它模块只 import。"""
import os
from pathlib import Path

BASE = Path(os.environ.get("SM_ROOT", "/srv/agentbox"))
INBOX = BASE / "inbox"
OUTBOX = BASE / "outbox"
WORK = BASE / "work"
AUDIT = BASE / "audit"
PROCESSED = INBOX / "processed"
CANCEL = BASE / "cancel"
AGENTS_MD = BASE / "AGENTS.md"
SKILLS_DIR = Path(os.environ.get("SM_SKILLS_DIR", "/srv/serverManager/skills"))

LLM_BASE = os.environ.get("SM_LLM_BASE", "http://127.0.0.1:8787/v1")
LLM_KEY = os.environ.get("SM_LLM_KEY", "local-proxy")
MODEL = os.environ.get("SM_MODEL", "deepseek-chat")
MODEL_HARD = os.environ.get("SM_MODEL_HARD", "deepseek-reasoner")
MODEL_PLANNER = os.environ.get("SM_MODEL_PLANNER", "deepseek-reasoner")
EGRESS = os.environ.get("SM_EGRESS", "http://127.0.0.1:8788/_fetch")
MAX_STEPS = int(os.environ.get("SM_MAX_STEPS", "32"))
MAX_TASK_SEC = int(os.environ.get("SM_MAX_TASK_SEC", "900"))
MAX_STEPS_FAST = int(os.environ.get("SM_MAX_STEPS_FAST", "16"))
MAX_STEPS_DEEP = int(os.environ.get("SM_MAX_STEPS_DEEP", "28"))
BUDGET_FAST = float(os.environ.get("SM_BUDGET_FAST", "0.3"))
BUDGET_STANDARD = float(os.environ.get("SM_BUDGET_STANDARD", "1.0"))
BUDGET_DEEP = float(os.environ.get("SM_BUDGET_DEEP", "2.5"))
SHELL_TIMEOUT = int(os.environ.get("SM_SHELL_TIMEOUT", "180"))
MAX_OUTPUT = 12000
DELEGATE_MAX_STEPS = int(os.environ.get("SM_DELEGATE_MAX_STEPS", "8"))
DELEGATE_MAX_WORKERS = int(os.environ.get("SM_DELEGATE_MAX", "3"))
STREAM = os.environ.get("SM_STREAM", "1") not in ("0", "false", "no")
SM_MODE = os.environ.get("SM_MODE", "standard")   # standard | full
ADMIND_SOCK = os.environ.get("SM_ADMIND_SOCK", "/run/sm-admind.sock")
SUPERVISOR_SOCK = os.environ.get("SM_SUPERVISOR_SOCK", "/run/sm-supervisor.sock")
SUPERVISOR_ENABLED = os.environ.get("SM_SUPERVISOR", "1") not in ("0", "false", "no")

# DeepSeek 定价（USD / 1M tokens，2026 粗略值；仅用于展示估算）
PRICE_IN = float(os.environ.get("SM_PRICE_IN", "0.27"))
PRICE_OUT = float(os.environ.get("SM_PRICE_OUT", "1.10"))
USD_CNY = 7.2

for d in (INBOX, OUTBOX, WORK, AUDIT, PROCESSED, CANCEL):
    d.mkdir(parents=True, exist_ok=True)

# ---------- 记忆模块（可拔插后端） ----------
MEMORY_BACKEND = os.environ.get("SM_MEMORY_BACKEND", "sqlite")
MEMORY_DB = Path(os.environ.get("SM_MEMORY_DB", str(BASE / "memory" / "memory.db")))
MEMORY_CONTEXT_CHARS = int(os.environ.get("SM_MEMORY_CONTEXT_CHARS", "1800"))

# ---------- 自动事实抽取 / 工具缓存 ----------
AUTO_FACTS_ENABLED = os.environ.get("SM_AUTO_FACTS", "1") not in ("0", "false", "no")
AUTO_FACTS_MODEL = os.environ.get("SM_AUTO_FACTS_MODEL", "deepseek-chat")
PROBE_CACHE_SEC = int(os.environ.get("SM_PROBE_CACHE_SEC", "30"))

# ---------- 每日花费预算 ----------
DAILY_BUDGET_SOFT = float(os.environ.get("SM_DAILY_BUDGET_SOFT", "5"))
DAILY_BUDGET_HARD = float(os.environ.get("SM_DAILY_BUDGET_HARD", "10"))
ALERT_DIR = BASE / "alert"
