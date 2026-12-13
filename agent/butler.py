#!/usr/bin/env python3
"""serverManager 管家入口（组合根）。

职责只剩：
1. 轮询 inbox 任务文件（按模式过滤）；
2. 调 core.loop 执行任务（规划/执行/验证由 core 包完成）；
3. 写 outbox / 记录记忆 / 写审计。

具体能力位于 agent/core/ 包：
- config.py   统一环境变量
- prompts.py  提示词
- policy.py   命令策略
- audit.py    审计
- usage.py    用量
- skills.py   技能库
- context.py  上下文工程
- llm.py      模型调用
- planner.py  规划器
- delegate.py 子代理
- loop.py     执行循环
- tools/      工具包
"""
import json
import os
import time
import traceback

from core.config import *  # noqa: F401,F403
from core.audit import Audit, now
from core.loop import execute_loop
from core.planner import plan_task, should_plan
from core.prompts import REASONING_NOTE
from core.skills import SKILLS
from core.state import _CURRENT
from core.tools import TOOLS, DISPATCH
from core.tools.disk_report import tool_disk_report  # 兼容旧测试引用

import memory

memory.init()

def run_task(task: str, task_id: str, audit: Audit, reasoning: str = "standard") -> dict:
    reasoning = reasoning if reasoning in ("fast", "standard", "deep") else "standard"
    audit.log("reasoning", level=reasoning)
    todos = []
    model = MODEL
    if reasoning == "fast":
        max_steps = MAX_STEPS_FAST
    elif reasoning == "deep":
        max_steps = MAX_STEPS_DEEP
    else:
        max_steps = MAX_STEPS
    budget_cny = {"fast": BUDGET_FAST, "standard": BUDGET_STANDARD,
                  "deep": BUDGET_DEEP}.get(reasoning, BUDGET_STANDARD)
    if reasoning != "fast" and should_plan(task):
        todos = plan_task(task, audit)
    system_extra = REASONING_NOTE.get(reasoning, "")
    if todos:
        lines = ["【规划器给出的步骤】"]
        for i, t in enumerate(todos, 1):
            lines.append(f"{i}. {t['content']}")
        system_extra += "\n" + "\n".join(lines) + "\n请按计划执行，并用 todo_write 更新每项状态。"
    res = execute_loop(task, audit, tools=TOOLS, max_steps=max_steps, model=model,
                       system_extra=system_extra, allow_delegate=True,
                       budget_cny=budget_cny)
    res["model"] = model
    res["reasoning"] = reasoning
    if todos:
        res["plan"] = todos
    # 清理取消标记
    try:
        (CANCEL / f"{task_id}.json").unlink()
    except FileNotFoundError:
        pass
    return res


def main():
    print(f"[butler] v2 started, pid={os.getpid()}, root={BASE}, mode={SM_MODE}, "
          f"model={MODEL}, hard={MODEL_HARD}, skills={list(SKILLS)}", flush=True)
    while True:
        try:
            for f in sorted(INBOX.glob("*.json")):
                try:
                    job = json.loads(f.read_text(encoding="utf-8"))
                except Exception as e:
                    f.rename(PROCESSED / f.name)
                    print(f"[butler] 无效任务文件 {f.name}: {e}", flush=True)
                    continue
                task_id = str(job.get("id") or f.stem)
                job_mode = str(job.get("mode") or "standard")
                if job_mode != SM_MODE:
                    continue
                task = str(job.get("task") or "")
                reasoning = str(job.get("reasoning") or "standard")
                # 每日花费预算：软上限降级为 fast，硬上限拒绝执行
                try:
                    today = time.strftime("%Y-%m-%d")
                    spent = 0.0
                    for of in OUTBOX.glob("*.json"):
                        try:
                            od = json.loads(of.read_text(encoding="utf-8"))
                        except Exception:
                            continue
                        if str(od.get("finished_at") or "")[:10] == today:
                            spent += float(od.get("cost_cny") or 0)
                    if spent >= DAILY_BUDGET_HARD:
                        (OUTBOX / f"{task_id}.json").write_text(json.dumps({
                            "id": task_id, "task": task, "status": "budget",
                            "error": f"今日已花费 ¥{spent:.2f}，达到硬上限 ¥{DAILY_BUDGET_HARD}，任务未执行",
                            "steps": 0, "cost_cny": 0, "finished_at": now()},
                            ensure_ascii=False), encoding="utf-8")
                        f.rename(PROCESSED / f.name)
                        print(f"[butler] daily hard budget hit: {spent:.2f}", flush=True)
                        continue
                    if spent >= DAILY_BUDGET_SOFT and reasoning != "fast":
                        reasoning = "fast"
                        try:
                            ALERT_DIR.mkdir(parents=True, exist_ok=True)
                            (ALERT_DIR / f"daily-soft-{today}.flag").write_text(
                                f"今日已花费 ¥{spent:.2f}，超过软上限 ¥{DAILY_BUDGET_SOFT}，新任务已降级为 fast 模式",
                                encoding="utf-8")
                        except Exception:
                            pass
                        print(f"[butler] daily soft budget: {spent:.2f} -> fast", flush=True)
                except Exception as e:
                    print(f"[butler] daily budget error: {e}", flush=True)
                audit = Audit(task_id)
                audit.log("task_start", task=task, reasoning=reasoning)
                _CURRENT["task_id"] = task_id
                _CURRENT["task_text"] = task
                print(f"[butler] task {task_id} start (reasoning={reasoning})", flush=True)
                t0 = time.time()
                try:
                    res = run_task(task, task_id, audit, reasoning=reasoning)
                except Exception as e:
                    audit.log("task_exception", error=str(e),
                              trace=traceback.format_exc()[-2000:])
                    res = {"status": "error", "error": str(e)}
                usage = res.get("usage") or {}
                out = {
                    "id": task_id, "task": task,
                    "status": res.get("status"),
                    "result": res.get("result"),
                    "error": res.get("error"),
                    "steps": res.get("steps"),
                    "plan": res.get("plan") or [],
                    "model": res.get("model") or MODEL,
                    "reasoning": res.get("reasoning") or reasoning,
                    "tokens_in": usage.get("tokens_in", 0),
                    "tokens_out": usage.get("tokens_out", 0),
                    "cost_cny": usage.get("cost_cny", 0),
                    "elapsed_sec": round(time.time() - t0, 2),
                    "finished_at": now(),
                }
                (OUTBOX / f"{task_id}.json").write_text(
                    json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
                f.rename(PROCESSED / f.name)
                try:
                    memory.record_task(
                        task_id, task, str(out.get("status") or ""),
                        summary=(out.get("result") or out.get("error") or ""),
                        result=(out.get("result") or ""),
                        steps=out.get("steps") or 0,
                        elapsed_sec=out.get("elapsed_sec") or 0.0)
                except Exception as e:
                    print(f"[butler] memory record error: {e}", flush=True)
                # 自动事实抽取（失败不影响任务）
                try:
                    from core.memory import autofacts as _autofacts
                    facts = _autofacts.run(task, out.get("result") or "", audit=audit)
                    if facts:
                        print(f"[butler] facts auto-extracted: {len(facts)}", flush=True)
                except Exception as e:
                    print(f"[butler] autofacts error: {e}", flush=True)
                audit.log("usage", **usage)
                audit.log("task_end", status=out["status"],
                          elapsed_sec=out["elapsed_sec"], model=out["model"])
                print(f"[butler] task {task_id} {out['status']} in {out['elapsed_sec']}s "
                      f"tokens={out['tokens_in']}/{out['tokens_out']}", flush=True)
        except Exception as e:
            print(f"[butler] loop error: {e}", flush=True)
        time.sleep(1)


if __name__ == "__main__":
    main()
