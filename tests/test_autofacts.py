#!/usr/bin/env python3
"""自动事实抽取 + probe 缓存 测试（无需 LLM 网络）"""
import json
import os
import sys
import tempfile

sys.path.insert(0, "/srv/serverManager/agent")

tmp = tempfile.mktemp(suffix=".db")
os.environ["SM_MEMORY_DB"] = tmp
os.environ["SM_MEMORY_BACKEND"] = "sqlite"
os.environ["SM_AUTO_FACTS"] = "1"

import memory  # noqa: E402
import core.memory as cm  # noqa: E402
from core.memory import autofacts  # noqa: E402

PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"[FAIL] {name} {detail}")


memory.init()

# ---------- 1. 解析 + 信任映射 ----------
FAKE = json.dumps([
    {"key": "project:code", "value": "本机项目代号 XYZ-9，部署在 Debian 13", "tag": "project", "source": "user"},
    {"key": "env:python", "value": "服务用 /opt/sm-venv/bin/python", "tag": "env", "source": "observed"},
], ensure_ascii=False)

facts = autofacts.extract("记住：本机项目代号 XYZ-9，部署在 Debian 13", "已记录", call_llm=lambda p: FAKE)
check("抽取事实", len(facts) == 2, f"条数={len(facts)}")

n = autofacts.store(facts)
check("写入记忆", n == 2, f"写入={n}")

r1 = memory.recall("项目代号", limit=5)
user_fact = [f for f in r1.get("facts", []) if f["key"] == "project:code"]
check("user 来源 trust=1", bool(user_fact) and user_fact[0]["trust"] == 1)

r2 = memory.recall("sm-venv", limit=5)
obs = [f for f in r2.get("facts", []) if f["key"] == "env:python"]
check("observed 来源 trust=0", bool(obs) and obs[0]["trust"] == 0)

ctx = memory.build_context("项目代号")
check("上下文只注入 user 事实", "XYZ-9" in ctx and "sm-venv" not in ctx, f"上下文 {len(ctx)} 字")

# ---------- 2. 敏感内容丢弃 ----------
bad = json.dumps([{"key": "secret:token", "value": "SM_CONSOLE_TOKEN=ed545e1f09d56ac019084ae168dccac38f",
                   "tag": "secret", "source": "observed"}])
facts_bad = autofacts.extract("读配置", "输出", call_llm=lambda p: bad)
check("含密钥事实被丢弃", facts_bad == [], f"结果={facts_bad}")

# ---------- 3. 非法 JSON / 空 ----------
check("非法输出 → 空", autofacts.extract("任务", "结果", call_llm=lambda p: "不是 JSON") == [])
check("空数组 → 空", autofacts.extract("任务", "结果", call_llm=lambda p: "[]") == [])

# ---------- 4. probe 任务内缓存 ----------
from core import loop, state  # noqa: E402
from core.config import PROBE_CACHE_SEC  # noqa: E402

check("probe 缓存配置存在", PROBE_CACHE_SEC > 0, f"PROBE_CACHE_SEC={PROBE_CACHE_SEC}")
state._CURRENT["task_id"] = "test-probe-cache"
state._CURRENT["probe_cache"] = {}
tc = {"name": "probe", "arguments": json.dumps({"area": "system"})}
r_first = loop._run_tool_call(tc)
r_second = loop._run_tool_call(tc)
check("probe 首次未缓存", not r_first.get("cached"), f"error={r_first.get('error')}")
check("probe 二次命中缓存", bool(r_second.get("cached")), f"age={r_second.get('cache_age_sec')}")
tc2 = {"name": "probe", "arguments": json.dumps({"area": "storage"})}
r_other = loop._run_tool_call(tc2)
check("不同区域不串缓存", not r_other.get("cached"))

# 清理
try:
    os.unlink(tmp)
except Exception:
    pass

print(f"\n结果: PASS={PASS} FAIL={FAIL}")
sys.exit(0 if FAIL == 0 else 1)
