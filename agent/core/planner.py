# -*- coding: utf-8 -*-
"""规划器：复杂任务先拆步骤（deepseek-reasoner）。"""
import json
import re

from core.config import *  # noqa: F401,F403
from core.audit import Audit
from core.prompts import PLANNER_PROMPT
from core.llm import client

def plan_task(task: str, audit: Audit):
    """复杂任务：用规划器生成 todo 列表。失败不影响任务。"""
    try:
        resp = client.chat.completions.create(
            model=MODEL_PLANNER,
            messages=[{"role": "system", "content": PLANNER_PROMPT},
                      {"role": "user", "content": task}],
        )
        text = (resp.choices[0].message.content or "").strip()
        start, end = text.find("["), text.rfind("]")
        if start >= 0 and end > start:
            data = json.loads(text[start:end + 1])
            todos = []
            for t in data[:8]:
                if isinstance(t, dict) and t.get("content"):
                    todos.append({"content": str(t["content"])[:200],
                                  "status": "pending"})
            if todos:
                audit.set_todos(todos)
                return todos
    except Exception as e:
        audit.log("plan_error", error=str(e)[:300])
    return []


def should_plan(task: str) -> bool:
    t = (task or "").strip()
    # 简单问答（短问题/要求简短）不规划，直接回答（省时省钱）
    if len(t) <= 70 and re.search(
            r"(为什么|什么|是否|正常吗|怎么样|如何|多少|哪|谁|几点|吗[？?]?|"
            r"简短|一句话|只回复|只回答|状态如何)", t):
        return False
    if len(t) > 220:
        return True
    if re.search(r"(分析|排查|设计|架构|方案|规划|优化|对比|调研|为什么|诊断|修复|部署|"
                 r"检查|隐患|清单|评估|巡检|体检|盘点|梳理|报告|全面|整体|所有|全部|每项|每个)", t):
        return True
    domains = ("磁盘|存储|内存|cpu|负载|网络|网卡|路由|dns|端口|服务|进程|日志|安全|"
               "证书|备份|电源|电池|温度|硬件|用户|权限|定时")
    return len(re.findall(domains, task, re.I)) >= 2
