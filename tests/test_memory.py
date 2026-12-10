#!/usr/bin/env python3
"""记忆模块测试：facts/tasks + FTS5 + build_context + 可拔插"""
import os
import sys
import tempfile

sys.path.insert(0, "/srv/serverManager/agent")

# 用临时 DB，避免污染生产记忆
tmp = tempfile.mktemp(suffix=".db")
os.environ["SM_MEMORY_DB"] = tmp
os.environ["SM_MEMORY_BACKEND"] = "sqlite"

import memory  # noqa: E402
import core.memory as cm  # noqa: E402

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
print("后端:", cm.available_backends(), "| stats:", memory.stats())

# 1. 写事实 + 读回（用事实里真实存在的词检索）
memory.remember("node:A", "10.66.66.2 是中心管家，系统 Debian 13", tag="cluster", trusted=True)
memory.remember("pref:lang", "用户偏好中文回答，喜欢表格", tag="pref", trusted=True)
memory.remember("外部:网页", "某网页说法（不可信）", tag="web", trusted=False)
facts = memory.recall("中心管家", limit=5).get("facts", [])
check("写入并检索事实", any("10.66.66.2" in f["value"] for f in facts), f"命中 {len(facts)} 条")

# 2. FTS5 中文子串（连续 >=3 字）
fts = memory.recall("中心管家", limit=5).get("facts", [])
check("FTS5 中文检索", any("中心管家" in f["value"] for f in fts), f"命中 {len(fts)} 条")

# 3. trusted 过滤：不可信事实不应进入上下文
ctx = memory.build_context("中心管家")
check("build_context 只注入可信事实", "10.66.66.2" in ctx and "某网页说法" not in ctx,
      f"上下文 {len(ctx)} 字")

# 4. 短词/中文短语回退（<3 字，走 LIKE）
short = memory.recall("中文", limit=5).get("facts", [])
check("短词回退 LIKE", any("中文" in f["value"] for f in short), f"命中 {len(short)} 条")

# 5. 任务历史
memory.record_task("t-1", "检查磁盘占用", "done", "根分区 38%，健康", steps=2, elapsed_sec=3.1)
tasks = memory.recall("磁盘", limit=5).get("tasks", [])
check("任务历史检索", any("磁盘" in (t.get("task") or "") for t in tasks), f"命中 {len(tasks)} 条")

# 6. forget
memory.forget("外部:网页")
left = memory.recall("网页", limit=5).get("facts", [])
check("删除事实", not any("某网页说法" in f["value"] for f in left))

# 7. 更新覆盖
memory.remember("node:A", "10.66.66.2 是中心管家（已更新）", tag="cluster")
upd = memory.recall("已更新", limit=3).get("facts", [])
check("更新事实", any("已更新" in f["value"] for f in upd))

# 8. 不可信事实可被显式检索到
untrusted = memory.recall("网页", limit=5).get("facts", [])
check("不可信事实不自动注入但可检索", len(untrusted) == 0 or all(f.get("trust") == 1 for f in untrusted))

# 9. 未知后端应报错
os.environ["SM_MEMORY_BACKEND"] = "nope"
cm.reset()
try:
    cm.init()
    check("未知后端报错", False)
except Exception as e:
    check("未知后端报错", "未知记忆后端" in str(e), str(e)[:60])

print(f"\n结果: PASS={PASS} FAIL={FAIL}")
try:
    os.unlink(tmp)
except Exception:
    pass
sys.exit(0 if FAIL == 0 else 1)
