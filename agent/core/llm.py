# -*- coding: utf-8 -*-
"""LLM 客户端与流式调用（流式 delta 写入审计）。"""
import json

from openai import OpenAI

from core.config import *  # noqa: F401,F403
from core.audit import Audit

client = OpenAI(base_url=LLM_BASE, api_key=LLM_KEY, timeout=300.0, max_retries=2)

def _is_reasoner(model: str) -> bool:
    return "reasoner" in (model or "").lower()


def call_model(messages, tools, model, audit: Audit, step: int):
    """返回 (content, tool_calls, usage)。流式时把 delta 写入审计。"""
    if _is_reasoner(model):
        # reasoner 不支持 tools/temperature 等参数（保守处理）
        resp = client.chat.completions.create(model=model, messages=messages)
        msg = resp.choices[0].message
        content = msg.content or ""
        if content:
            audit.log("delta", step=step, text=content[:4000])
        return content, [], getattr(resp, "usage", None)

    kwargs = dict(model=model, messages=messages, temperature=0.2,
                  tool_choice="auto", stream=STREAM)
    if tools:
        kwargs["tools"] = tools
    if STREAM:
        kwargs["stream_options"] = {"include_usage": True}
    try:
        stream = client.chat.completions.create(**kwargs)
        content_parts, tcs, usage = [], {}, None
        delta_buf, delta_logged = "", 0
        for chunk in stream:
            if getattr(chunk, "usage", None):
                usage = chunk.usage
            if not getattr(chunk, "choices", None):
                continue
            delta = chunk.choices[0].delta
            if getattr(delta, "content", None):
                content_parts.append(delta.content)
                delta_buf += delta.content
                if len(delta_buf) >= 60 and delta_logged < 6000:
                    audit.log("delta", step=step, text=delta_buf[:500])
                    delta_logged += len(delta_buf)
                    delta_buf = ""
            for tc in (getattr(delta, "tool_calls", None) or []):
                idx = getattr(tc, "index", 0) or 0
                slot = tcs.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if getattr(tc, "id", None):
                    slot["id"] = tc.id
                if getattr(tc, "function", None):
                    if tc.function.name:
                        slot["name"] = tc.function.name
                    if tc.function.arguments:
                        slot["arguments"] += tc.function.arguments
        if delta_buf and delta_logged < 6000:
            audit.log("delta", step=step, text=delta_buf[:500])
        calls = [{"id": tcs[i]["id"] or f"call_{i}", "name": tcs[i]["name"],
                  "arguments": tcs[i]["arguments"]} for i in sorted(tcs)]
        calls = [c for c in calls if c["name"]]
        content = "".join(content_parts)
        if content:
            audit.log("model", step=step, content=content,
                      tool_calls=[c["name"] for c in calls])
        return content, calls, usage
    except Exception as e:
        audit.log("stream_fallback", step=step, error=str(e)[:300])
        resp = client.chat.completions.create(
            model=model, messages=messages, tools=tools or None,
            temperature=0.2, tool_choice="auto" if tools else None)
        msg = resp.choices[0].message
        calls = []
        for tc in (msg.tool_calls or []):
            calls.append({"id": tc.id, "name": tc.function.name,
                          "arguments": tc.function.arguments})
        return msg.content or "", calls, getattr(resp, "usage", None)
