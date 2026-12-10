# -*- coding: utf-8 -*-
"""自动事实抽取：任务结束后，从（任务, 结果）中抽取"稳定事实"写入长期记忆。

信任策略：
- source=user     → trust=1：用户在任务里明确说过的（偏好/约定/项目/环境），会注入上下文；
- source=observed → trust=0：工具观察到的（服务/路径/配置），可检索但不自动注入（可能过期）；
- 含密钥样式的条目直接丢弃（脱敏兜底 + 提示词约束，双保险）。

配置：SM_AUTO_FACTS=0 关闭；SM_AUTO_FACTS_MODEL 指定抽取模型（默认 deepseek-chat）。
"""
import json
import re

from core import redact
from core.config import AUTO_FACTS_ENABLED, AUTO_FACTS_MODEL

_PROMPT = """你是记忆整理助手。从下面一次运维任务中抽取值得长期记住的「稳定事实」。

规则：
- 最多 5 条；没有则输出 []
- 每条格式：{{"key": "域:名称", "value": "简短事实", "tag": "分类", "source": "user" 或 "observed"}}
- source=user：仅当用户在任务描述中明确说出（偏好/约定/项目/环境信息）
- source=observed：仅当工具输出明确证实（服务/路径/配置），可能过期
- 禁止记录：密码、token、密钥、私钥等敏感信息
- 禁止记录：临时数值（当前 CPU 负载、当前磁盘百分比、一次性状态）
- 不要编造；不确定就不输出

任务描述：
{task}

任务结果：
{result}

只输出 JSON 数组，不要任何解释。"""


def _parse(text: str):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.M).strip()
    try:
        arr = json.loads(t)
    except Exception:
        m = re.search(r"\[[\s\S]*\]", t)
        if not m:
            return []
        try:
            arr = json.loads(m.group(0))
        except Exception:
            return []
    if not isinstance(arr, list):
        return []
    out = []
    for f in arr[:5]:
        if not isinstance(f, dict):
            continue
        key = str(f.get("key") or "").strip()[:200]
        value = str(f.get("value") or "").strip()
        if not key or not value:
            continue
        if redact.redact_text(key)[1] or redact.redact_text(value)[1]:
            continue  # 含密钥样式，丢弃
        src = "user" if str(f.get("source") or "").lower() == "user" else "observed"
        out.append({"key": key, "value": value[:1000],
                    "tag": str(f.get("tag") or "auto")[:40], "source": src})
    return out


def extract(task: str, result: str, call_llm=None):
    """抽取事实（不写库）。call_llm 可注入（测试用）。"""
    if not AUTO_FACTS_ENABLED:
        return []
    task = (task or "")[:1500]
    result = (result or "")[:3000]
    if not task.strip():
        return []
    if call_llm is None:
        from core.llm import client

        def call_llm(prompt):
            resp = client.chat.completions.create(
                model=AUTO_FACTS_MODEL,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1, max_tokens=500)
            return resp.choices[0].message.content or ""
    try:
        return _parse(call_llm(_PROMPT.format(task=task, result=result)))
    except Exception:
        return []


def store(facts):
    """把事实写入记忆：user→trust=1，observed→trust=0。"""
    if not facts:
        return 0
    import memory
    n = 0
    for f in facts:
        try:
            memory.remember(f["key"], f["value"], tag=f["tag"],
                            source=f["source"], trust=1 if f["source"] == "user" else 0)
            n += 1
        except Exception:
            continue
    return n


def run(task: str, result: str, audit=None):
    """抽取 + 入库（失败不影响主流程），返回写入的事实列表。"""
    facts = extract(task, result)
    if not facts:
        return []
    n = store(facts)
    if audit and n:
        try:
            audit.log("facts_auto", count=n,
                      facts=[{"key": f["key"], "source": f["source"]} for f in facts])
        except Exception:
            pass
    return facts
