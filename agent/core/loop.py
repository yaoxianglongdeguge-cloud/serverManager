# -*- coding: utf-8 -*-
"""执行循环：监督门禁 → 模型调用 → 工具执行（并行/串行）→ 验证收尾。"""
import concurrent.futures
import json
import re
import socket
import time
import traceback

import memory

from core.config import *  # noqa: F401,F403
from core.audit import Audit
from core.usage import Usage
from core.prompts import SYSTEM_PROMPT, MODE_NOTE
from core.skills import skills_note
from core.context import agents_md_note, compact_messages
from core.tools import DISPATCH, PARALLEL_SAFE
from core.state import _CURRENT
from core.llm import call_model
from core.policy import command_mutates

def supervisor_review(tool, args):
    """向独立监督者报备动作；返回 verdict dict 或 None（未启用/异常）。"""
    if not SUPERVISOR_ENABLED:
        return None
    payload = {"task": _CURRENT.get("task_text") or "", "mode": SM_MODE,
               "tool": tool, "args": args}
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(40)
        s.connect(SUPERVISOR_SOCK)
        s.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        s.close()
        return json.loads(buf.decode("utf-8", "replace").strip() or "{}")
    except Exception as e:
        return {"decision": "unavailable", "reason": str(e)[:200]}


def _local_high_risk(tool, args):
    """监督者不可用时的本地兜底：只拦绝对红线（默认允许）。"""
    if tool == "admin":
        return True
    if tool in ("write_file", "edit"):
        return bool(PROTECTED_WRITE.search(str(args.get("path") or "")))
    if tool == "shell":
        cmd = str(args.get("command") or "")
        return bool(hard_deny_reason(cmd))
    if tool == "http_fetch":
        return str(args.get("method") or "GET").upper() not in ("GET", "HEAD", "OPTIONS")
    return False


def _run_tool_call(tc):
    name = tc["name"]
    fn = DISPATCH.get(name)
    if not fn:
        return {"error": f"未知工具：{name}"}
    try:
        args = json.loads(tc.get("arguments") or "{}")
    except Exception:
        return {"error": "工具参数不是合法 JSON"}
    audit = _CURRENT.get("audit")
    verdict = supervisor_review(name, args)
    if verdict is not None:
        decision = str(verdict.get("decision") or "")
        if decision == "deny":
            if audit:
                audit.log("supervisor", tool=name, decision="deny",
                          risk=verdict.get("risk"), reason=verdict.get("reason"),
                          source=verdict.get("source"))
            return {"error": "监督者拒绝：" + str(verdict.get("reason") or "策略不允许"),
                    "supervisor": verdict}
        if decision == "unavailable":
            if _local_high_risk(name, args):
                if audit:
                    audit.log("supervisor", tool=name, decision="deny", risk="high",
                              reason="监督者不可用，高风险动作拒绝（fail-closed）",
                              source="local")
                return {"error": "监督者不可用，高风险动作已被拒绝（fail-closed）",
                        "supervisor": verdict}
        if audit:
            audit.log("supervisor", tool=name, decision="allow",
                      risk=verdict.get("risk"), reason=verdict.get("reason"),
                      source=verdict.get("source"))
    # 任务内 probe 缓存：同一任务 30 秒内重复采集直接复用（detail=true 不缓存）
    if name == "probe" and PROBE_CACHE_SEC > 0:
        try:
            area = str(args.get("area") or "system").lower()
            detail = bool(args.get("detail"))
            key = f"{area}:{detail}"
            cache = _CURRENT.setdefault("probe_cache", {})
            hit = cache.get(key)
            if hit and not detail and time.time() - hit[0] < PROBE_CACHE_SEC:
                res = dict(hit[1])
                res["cached"] = True
                res["cache_age_sec"] = round(time.time() - hit[0], 1)
                if audit:
                    audit.log("probe_cache_hit", area=area, age_sec=res["cache_age_sec"])
                return res
            out = fn(**args)
            if not detail and isinstance(out, dict) and not out.get("error"):
                cache[key] = (time.time(), out)
            return out
        except TypeError as e:
            return {"error": f"工具参数不匹配：{e}"}
        except Exception as e:
            return {"error": f"工具执行异常：{e}"}

    try:
        return fn(**args)
    except TypeError as e:
        return {"error": f"工具参数不匹配：{e}"}
    except Exception as e:
        return {"error": f"工具执行异常：{e}"}


def execute_loop(task, audit: Audit, tools, max_steps, model, system_extra="",
                 allow_delegate=True, inject_memory=True, budget_cny=1.0):
    _CURRENT["audit"] = audit
    _CURRENT["todos"] = audit.todos or []
    messages = [{"role": "system",
                 "content": SYSTEM_PROMPT + "\n\n" + MODE_NOTE + "\n\n" +
                            (skills_note() + "\n\n" if skills_note() else "") +
                            (agents_md_note() + "\n\n" if agents_md_note() else "") +
                            (system_extra or "")},
                {"role": "user", "content": task}]
    if inject_memory:
        try:
            ctx = memory.build_context(task)
            if ctx:
                messages.insert(1, {"role": "system", "content": ctx})
                audit.log("memory_injected", chars=len(ctx))
        except Exception as e:
            audit.log("memory_error", error=str(e))

    usage = Usage()
    todos = list(audit.todos or [])
    mutated = False
    nudged = {"verify": False, "todo": False, "deny": False}
    started = time.time()
    last_content = ""

    for step in range(1, max_steps + 1):
        if usage.snap()["cost_cny"] >= budget_cny:
            audit.log("budget_exceeded", cost_cny=usage.snap()["cost_cny"],
                      budget=budget_cny, step=step)
            return {"status": "budget",
                    "error": f"已达费用预算（¥{budget_cny}），提前收尾",
                    "result": last_content or "（未产生结论，预算已用完）",
                    "steps": step, "usage": usage.snap(), "todos": todos}
        if (CANCEL / f"{_CURRENT.get('task_id', '')}.json").exists() or (
                CANCEL / f"{audit.task_id}.json").exists():
            audit.log("canceled", step=step)
            return {"status": "canceled", "error": "任务已被用户取消", "steps": step,
                    "usage": usage.snap(), "todos": todos}
        if time.time() - started > MAX_TASK_SEC:
            return {"status": "timeout", "error": f"任务超时（>{MAX_TASK_SEC}s）",
                    "steps": step, "usage": usage.snap(), "todos": todos}
        try:
            n = compact_messages(messages)
            if n:
                audit.log("compact", step=step, trimmed=n)
            content, calls, u = call_model(messages, tools, model, audit, step)
        except Exception as e:
            audit.log("llm_error", step=step, error=str(e)[:500])
            return {"status": "llm_error", "error": f"模型调用失败：{e}",
                    "steps": step, "usage": usage.snap(), "todos": todos}
        usage.add(u)
        if content:
            last_content = content

        if not calls:
            # 完成前自检：变更过 / 计划未完成
            pending = [t for t in todos if t.get("status") != "completed"]
            if mutated and not nudged["verify"]:
                nudged["verify"] = True
                messages.append({"role": "assistant", "content": content or ""})
                messages.append({"role": "user", "content":
                    "【自检要求】你刚才修改了文件或执行了变更命令。请先用只读方式验证结果"
                    "（重读文件、运行检查命令、查看服务状态等），确认无误后给出最终答案，"
                    "并在答案中附上验证证据。"})
                audit.log("verify_nudge", step=step)
                continue
            if pending and not nudged["todo"] and len(pending) <= 6:
                nudged["todo"] = True
                messages.append({"role": "assistant", "content": content or ""})
                messages.append({"role": "user", "content":
                    "【计划检查】以下计划项还未完成：" +
                    "；".join(t["content"] for t in pending) +
                    "。若确实无法/无需完成请说明原因，否则请继续完成后再给最终答案。"})
                audit.log("todo_nudge", step=step)
                continue
            return {"status": "done", "result": content, "steps": step,
                    "usage": usage.snap(), "todos": todos}

        # 记录 assistant 消息（含 tool_calls）
        messages.append({"role": "assistant", "content": content or "",
                         "tool_calls": [{"id": c["id"], "type": "function",
                                         "function": {"name": c["name"],
                                                      "arguments": c["arguments"]}}
                                        for c in calls]})
        if not allow_delegate:
            calls = [c for c in calls if c["name"] != "delegate"]

        # 执行：只读/子代理类并行，其余串行
        results = [None] * len(calls)

        def _is_parallel_safe(c):
            if c["name"] in PARALLEL_SAFE:
                return True
            if c["name"] == "shell":
                try:
                    args = json.loads(c.get("arguments") or "{}")
                except Exception:
                    return False
                return not command_mutates(str(args.get("command") or ""))
            return False

        par_idx = [i for i, c in enumerate(calls) if _is_parallel_safe(c)]
        seq_idx = [i for i, c in enumerate(calls) if not _is_parallel_safe(c)]
        if par_idx:
            with concurrent.futures.ThreadPoolExecutor(
                    max_workers=min(4, len(par_idx))) as ex:
                futs = {ex.submit(_run_tool_call, calls[i]): i for i in par_idx}
                for fut in concurrent.futures.as_completed(futs):
                    results[futs[fut]] = fut.result()
        for i in seq_idx:
            results[i] = _run_tool_call(calls[i])

        for c, result in zip(calls, results):
            name = c["name"]
            if name == "todo_write":
                todos = _CURRENT.get("todos") or todos
                audit.set_todos(todos)
            if isinstance(result, dict) and result.get("mutated"):
                mutated = True
            if name in ("write_file", "edit"):
                mutated = True
            audit.log("tool", step=step, name=name,
                      args=(json.loads(c.get("arguments") or "{}")
                            if c.get("arguments", "").strip().startswith("{") else {}),
                      result=result)
            messages.append({"role": "tool", "tool_call_id": c["id"],
                             "content": json.dumps(result, ensure_ascii=False)})

        denied_now = any(
            isinstance(r, dict) and ("监督者拒绝" in str(r.get("error") or "")
                                     or "安全红线" in str(r.get("error") or ""))
            for r in results)
        _CURRENT["deny_streak"] = (int(_CURRENT.get("deny_streak") or 0) + 1) if denied_now else 0
        if _CURRENT["deny_streak"] >= 2 and not nudged.get("deny"):
            nudged["deny"] = True
            messages.append({"role": "user", "content": (
                "【停止尝试】连续操作被安全策略拒绝。不要换命令绕过、也不要反复重试；"
                "请基于已有信息直接回答，说明被拒绝原因，并给出替代方案"
                "（或请用户本人在主机上执行）。")})
            audit.log("deny_nudge", step=step, streak=_CURRENT["deny_streak"])
            continue

    # 步数用尽：强制收尾（基于已有信息给最终答案，不再调用工具）
    audit.log("max_steps_reached", steps=max_steps)
    try:
        final_msgs = list(messages) + [{
            "role": "user",
            "content": "步数已用尽。请基于以上全部信息直接给出最终答案（不要再调用工具），"
                       "并说明哪些部分尚未完成或未验证。"}]
        content, _, u = call_model(final_msgs, [], model, audit, max_steps + 1)
        usage.add(u)
        return {"status": "done", "result": content or last_content,
                "steps": max_steps, "usage": usage.snap(), "todos": todos,
                "note": "max_steps_reached"}
    except Exception as e:
        audit.log("final_summary_error", error=str(e)[:300])
        return {"status": "done", "result": last_content or "（步数用尽，无可用结论）",
                "steps": max_steps, "usage": usage.snap(), "todos": todos,
                "note": "max_steps_reached"}
