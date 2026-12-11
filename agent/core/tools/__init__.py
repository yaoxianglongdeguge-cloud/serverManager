# -*- coding: utf-8 -*-
"""工具注册表：TOOLS 定义 + DISPATCH 分发 + 并行安全集合。"""
from core.config import *  # noqa: F401,F403

from .paths import read_path, safe_path, truncate_output
from .shell import tool_shell
from .files import (tool_read, tool_write_file, tool_edit, tool_list_dir,
                    tool_glob, tool_grep)
from .net import tool_http_fetch
from .memtools import tool_remember, tool_recall, tool_forget
from .skill_tool import tool_skill
from .todo_tool import tool_todo_write
from .admin_tool import tool_admin
from .probe_tool import tool_probe
from .disk_report import tool_disk_report
from .mail_tool import tool_send_mail
from core.delegate import tool_delegate

def _tool(name, desc, props, required=None):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props,
                       "required": required or list(props)}}}


TOOLS = [
    _tool("shell", "在工作区执行 bash 命令（可访问网络读白名单）。返回 exit_code 与输出（自动截断）。",
          {"command": {"type": "string"},
           "cwd": {"type": "string", "description": "工作目录，默认 /srv/agentbox/work"},
           "timeout": {"type": "integer", "description": "超时秒数，默认 180，最大 600"}},
          ["command"]),
    _tool("read", "读取文本文件（带行号/分页）。标准模式可直接读系统路径（只读）；写入仍限工作区。",
          {"path": {"type": "string"}, "offset": {"type": "integer", "default": 1},
           "limit": {"type": "integer", "default": 400}}, ["path"]),
    _tool("write_file", "写入/覆盖文件（目录自动创建）。修改已有文件优先用 edit。",
          {"path": {"type": "string"}, "content": {"type": "string"}}),
    _tool("edit", "精确替换文件片段：old_string 必须唯一出现；replace_all=true 时全部替换。",
          {"path": {"type": "string"}, "old_string": {"type": "string"},
           "new_string": {"type": "string"}, "replace_all": {"type": "boolean", "default": False}},
          ["path", "old_string", "new_string"]),
    _tool("list_dir", "列出目录内容。", {"path": {"type": "string", "default": "."}}),
    _tool("glob", "按 glob 模式查找文件（如 **/*.py）。标准模式可搜索系统路径（只读）。",
          {"pattern": {"type": "string"}, "path": {"type": "string", "default": "."}},
          ["pattern"]),
    _tool("grep", "按正则搜索文件内容（返回 file/line/text）。标准模式可搜索系统路径（只读）。",
          {"pattern": {"type": "string"}, "path": {"type": "string", "default": "."},
           "include": {"type": "string", "description": "可选文件名 glob，如 *.py"}},
          ["pattern"]),
    _tool("probe",
          "只读机器探针：采集结构化信息（比零散 shell 更全更准）。area: system|hardware|network|"
          "storage|service|package|security|logs|cron|power|cert|inventory|all；"
          "inventory=全量快照并与上次比较（变化检测，自动更新 MACHINE.md 机器档案）。",
          {"area": {"type": "string", "default": "system"},
           "detail": {"type": "boolean", "default": False}}),
    _tool("http_fetch", "通过出口代理访问网络：白名单域名任意方法，其它站点仅 GET/HEAD。",
          {"url": {"type": "string"}, "method": {"type": "string", "default": "GET"},
           "body": {"type": "string", "description": "请求体（仅白名单域名允许）"},
           "headers": {"type": "object"}}, ["url"]),
    _tool("todo_write", "写入/更新任务计划（阶段清单）。多步任务开始前先调用。",
          {"todos": {"type": "array", "items": {"type": "object", "properties": {
              "content": {"type": "string"},
              "status": {"type": "string", "enum": ["pending", "in_progress", "completed"]}},
              "required": ["content"]}}}),
    _tool("skill", "加载一个技能（Markdown 流程说明）并按其步骤执行。",
          {"name": {"type": "string"}}),
    _tool("delegate", "委派一个独立子任务给子代理（独立上下文，可并行）。返回子代理结论。",
          {"task": {"type": "string", "description": "自包含的子任务描述"},
           "name": {"type": "string", "description": "子代理名字，用于审计，如 research"}},
          ["task"]),
    _tool("remember", "写入/更新长期事实（key 唯一）；不要存密码/密钥。",
          {"key": {"type": "string"}, "value": {"type": "string"},
           "tag": {"type": "string", "default": ""},
           "trusted": {"type": "boolean", "default": True}}, ["key", "value"]),
    _tool("recall", "按关键词检索长期事实与历史任务。",
          {"query": {"type": "string", "default": ""},
           "limit": {"type": "integer", "default": 8}}),
    _tool("forget", "删除一条长期事实。", {"key": {"type": "string"}}, ["key"]),
    _tool("disk_report", "只读磁盘报告：各挂载点容量/已用/可用/使用率、根分区 inode 使用率、"
                         "根分区占用 Top N 目录（默认 5）。不使用 sudo，不修改任何文件。",
          {"top_n": {"type": "integer", "description": "Top 目录数量，默认 5，范围 1~20",
                     "default": 5}}),
]

if SM_MODE == "full":
    TOOLS.append(_tool(
        "admin", "受控提权助手：apt 安装/更新/卸载软件包。action: apt_update | apt_install | "
                 "apt_remove | apt_upgrade | apt_list；安装/卸载需 packages 列表。",
        {"action": {"type": "string"},
         "packages": {"type": "array", "items": {"type": "string"}}}, ["action"]))

DISPATCH = {
    "shell": tool_shell, "read": tool_read, "write_file": tool_write_file,
    "edit": tool_edit, "list_dir": tool_list_dir, "glob": tool_glob,
    "grep": tool_grep, "probe": tool_probe, "http_fetch": tool_http_fetch, "todo_write": tool_todo_write,
    "skill": tool_skill, "delegate": tool_delegate, "remember": tool_remember,
    "recall": tool_recall, "forget": tool_forget, "disk_report": tool_disk_report,
}
if SM_MODE == "full":
    DISPATCH["admin"] = tool_admin

PARALLEL_SAFE = {"read", "list_dir", "glob", "grep", "http_fetch", "recall", "skill",
                 "delegate", "probe"}

# 当前任务状态（供 todo_write / delegate 使用；单进程串行处理任务）

TOOLS.append(_tool(
    "send_mail",
    "给用户发邮件（可带附件）。收件人限制在邮件白名单（默认只有用户自己）。",
    {"to": {"type": "string", "description": "收件人，默认用户自己"},
     "subject": {"type": "string"},
     "body": {"type": "string"},
     "attachments": {"type": "array", "items": {"type": "string"},
                     "description": "本地文件路径列表，总大小<=20MB"}},
    ["subject"]))
DISPATCH["send_mail"] = tool_send_mail
