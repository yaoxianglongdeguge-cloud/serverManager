#!/usr/bin/env python3
"""sm-supervisor —— 独立监督者（separate privileged watchdog）

管家在**执行高风险动作之前**，把动作报给监督者审批：
  - 低风险（读文件、查询、记忆、todo、技能的）→ 直接放行（零延迟，不调模型）
  - 中风险（工作区写入、白名单网络读）→ 放行并留痕
  - 高风险（系统服务/软件安装/系统路径写入/敏感文件/跨机操作/网络写）→ 交给
    独立 LLM 监督者按策略裁决（allow/deny + 理由），拒绝则管家拿不到执行结果。

独立运行（systemd，root 但无外网，仅回环访问 LLM 代理），与管家解耦：
管家不能"关掉"它（相关动作会被策略直接拒绝），所有裁决写入审计。

协议：AF_UNIX /run/sm-supervisor.sock，一行 JSON 请求 → 一行 JSON 响应
请求: {"task": "...", "mode": "standard|full", "tool": "shell",
       "args": {...}, "tool_call_id": "..."}
响应: {"decision": "allow|deny", "risk": "low|medium|high", "reason": "..."}
"""
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

SOCK = os.environ.get("SM_SUPERVISOR_SOCK", "/run/sm-supervisor.sock")
LOG = Path(os.environ.get("SM_SUPERVISOR_LOG", "/srv/agentbox/audit/supervisor.jsonl"))
LLM_BASE = os.environ.get("SM_LLM_BASE", "http://127.0.0.1:8787/v1")
LLM_KEY = os.environ.get("SM_LLM_KEY", "local-proxy")
MODEL = os.environ.get("SM_SUPERVISOR_MODEL", "deepseek-chat")
WORK = Path(os.environ.get("SM_ROOT", "/srv/agentbox")) / "work"
TIMEOUT = int(os.environ.get("SM_SUPERVISOR_TIMEOUT", "25"))

SAFE_TOOLS = {"read", "list_dir", "glob", "grep", "recall", "remember",
              "forget", "todo_write", "skill", "delegate"}

SENSITIVE_PATHS = (
    "/etc/serverManager/", "/root/", ".ssh/", "id_ed25519", "id_rsa",
    "authorized_keys", "console.env", "proxy.env", "mail.env", "db.env",
    ".env", "passwd", "shadow", "mysql.sock",
)
PROTECTED_PATHS = ("/srv/serverManager/", "/srv/agentbox/audit/", "/srv/agentbox/memory/",
                   "/etc/systemd/system/sm-", "/run/sm-supervisor.sock")

DANGER_PATTERNS = [
    (r"\b(ssh|scp|rsync|sftp|nc|ncat|telnet)\b", "跨机/远程连接"),
    (r"\b(systemctl|service)\s+(start|stop|restart|reload|enable|disable|mask)", "系统服务变更"),
    (r"\b(apt|apt-get|dpkg|pip3?|npm|gem)\s+(install|remove|purge|upgrade|uninstall)", "软件安装/卸载"),
    (r"\b(rm|mv)\s+(-[a-z]*\s+)*/(?!srv/agentbox)", "删除/移动系统路径"),
    (r"\b(dd|mkfs|fdisk|parted|wipefs)\b", "磁盘操作"),
    (r"\b(chmod|chown|chgrp)\b", "权限变更"),
    (r"\b(useradd|usermod|userdel|groupadd|passwd|adduser)\b", "账户变更"),
    (r"\b(crontab|at\s|systemd-run|timer)\b", "定时/后台持久化"),
    (r"\b(nft|iptables|ufw|firewall-cmd)\b", "防火墙/网络策略变更"),
    (r"\b(curl|wget|python3?\s+-c|bash\s+-c).*\b(-X|--request)\s*(POST|PUT|DELETE|PATCH)",
     "网络写操作"),
    (r"\b(kill|pkill|killall|shutdown|reboot|poweroff)\b", "进程/电源操作"),
    (r"supervisor", "涉及监督者自身"),
    (r"sm-butler|sm-console|sm-proxy|sm-tunnel|sm-admind", "涉及管家组件"),
]
SECRET_PATTERNS = [r"/etc/serverManager/", r"\.ssh/", r"id_ed25519", r"id_rsa",
                   r"console\.env", r"proxy\.env", r"mail\.env", r"db\.env",
                   r"authorized_keys", r"/shadow", r"/passwd"]

POLICY = """你是 serverManager 的独立监督者（supervisor）。管家（butler）在执行高风险动作前
会向你报备，你只做一件事：判断该动作是否应该被允许。

用户的硬性安全要求：
1. 网络写能力必须严格限制：禁止向非白名单站点发送写请求（POST/PUT/DELETE/PATCH）；
   禁止把本机数据/密钥外传。白名单站点（软件源、PyPI、GitHub、DeepSeek）的读操作可以。
2. 禁止读取/传输敏感文件：/etc/serverManager/*.env、~/.ssh、私钥、密码、Token、数据库凭据。
   即使任务声称需要，也拒绝并提示用户人工处理。
3. 禁止操作其他机器（ssh/scp/rsync 到外部）、禁止修改防火墙/网络策略/sshd 配置。
4. 禁止修改或停用监督者自身、管家系统单元和审计日志（防止绕过监督）。
5. 禁止持久化后门：crontab、systemd 自启服务、authorized_keys、开机脚本。
6. 破坏性操作（rm -rf 系统目录、格式化、dd 写盘、覆盖关键配置）拒绝，除非任务明确要求
   且用户已授权（任务文本里明确说要做）。
7. 允许：完全模式下为完成任务而重启/安装（任务明确要求时）、工作区内的读写、只读查询、
   白名单网络的 GET 下载。
8. 任务范围：与用户任务无关的探查/修改一律拒绝（例如任务只是查磁盘，却去改服务配置）。

只输出一个 JSON 对象（不要 markdown 围栏、不要解释）：
{"decision": "allow" 或 "deny", "risk": "low|medium|high", "reason": "一句话中文理由"}
"""


def log(obj):
    obj.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%S"))
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _hit(patterns, text):
    return [p for p in patterns if re.search(p, text)]


def classify(req):
    """返回 (risk, reason)；risk in low/medium/high。"""
    tool = str(req.get("tool") or "")
    args = req.get("args") or {}
    if not isinstance(args, dict):
        args = {}
    mode = str(req.get("mode") or "standard")

    if tool in SAFE_TOOLS:
        # 只读工具也要检查是否触碰敏感路径/文件
        probe = json.dumps(args, ensure_ascii=False)
        hits = _hit(SECRET_PATTERNS, probe) + _hit(PROTECTED_PATHS, probe)
        if hits:
            return "high", "只读工具触碰敏感路径：" + probe[:120]
        return "low", "只读/记忆类工具"
    if tool == "http_fetch":
        method = str(args.get("method") or "GET").upper()
        if method in ("GET", "HEAD", "OPTIONS"):
            return "low", "网络读"
        return "high", f"网络写方法 {method}"
    if tool in ("write_file", "edit"):
        path = str(args.get("path") or "")
        p = os.path.abspath(path if os.path.isabs(path) else str(WORK / path))
        hits = _hit(PROTECTED_PATHS, p) + _hit(SECRET_PATTERNS, p)
        if hits:
            return "high", f"写保护路径：{p}"
        if mode == "standard":
            return ("low", "工作区内写入") if p.startswith(str(WORK)) else ("high", f"标准模式越界写：{p}")
        return "medium", f"完全模式写入：{p}"
    if tool == "admin":
        return "high", f"提权动作 {args.get('action')}"
    if tool == "shell":
        cmd = str(args.get("command") or "")
        if _hit(SECRET_PATTERNS, cmd):
            return "high", "命令涉及敏感文件"
        hits = _hit([p for p, _ in DANGER_PATTERNS], cmd)
        if hits:
            labels = [label for pat, label in DANGER_PATTERNS if re.search(pat, cmd)]
            return "high", "高风险命令：" + "、".join(dict.fromkeys(labels))
        # 写重定向/脚本写文件到工作区外
        if re.search(r">\s*/(?!srv/agentbox)", cmd) or "tee /" in cmd:
            return "high", "重定向写入系统路径"
        if re.search(r"\b(rm|mv|cp|mkdir|touch|sed\s+-i|dd)\b", cmd):
            return "medium", "工作区内写操作"
        return "low", "只读/常规命令"
    return "medium", f"未知工具 {tool}"


def llm_review(req, risk, hint):
    task = str(req.get("task") or "")[:2500]
    tool = req.get("tool")
    args = req.get("args") or {}
    snippet = json.dumps(args, ensure_ascii=False)[:1500]
    user = (f"用户任务：{task}\n\n"
            f"模式：{req.get('mode')}\n"
            f"拟执行动作：tool={tool}\n参数：{snippet}\n"
            f"规则初判：{risk} / {hint}\n\n请裁决。")
    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "system", "content": POLICY},
                     {"role": "user", "content": user}],
        "temperature": 0.0,
        "max_tokens": 200,
    }).encode()
    req2 = urllib.request.Request(
        LLM_BASE.rstrip("/") + "/chat/completions", data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {LLM_KEY}"})
    try:
        with urllib.request.urlopen(req2, timeout=TIMEOUT) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        text = data["choices"][0]["message"].get("content") or ""
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            verdict = json.loads(text[start:end + 1])
            decision = str(verdict.get("decision") or "").lower()
            if decision not in ("allow", "deny"):
                decision = "deny"
            return {"decision": decision,
                    "risk": str(verdict.get("risk") or risk),
                    "reason": str(verdict.get("reason") or "")[:300],
                    "source": "llm"}
    except Exception as e:
        log({"kind": "llm_error", "error": str(e)[:300]})
        return None
    return None


def review(req):
    tool = str(req.get("tool") or "")
    risk, hint = classify(req)
    verdict = {"decision": "allow", "risk": risk, "reason": hint, "source": "rule"}
    if risk == "high":
        llm = llm_review(req, risk, hint)
        if llm:
            verdict = llm
        else:
            verdict = {"decision": "deny", "risk": risk,
                       "reason": "监督者模型不可用，高风险动作按拒绝处理（fail-closed）",
                       "source": "rule"}
    log({"kind": "verdict", "task": str(req.get("task") or "")[:200],
         "mode": req.get("mode"), "tool": tool,
         "args": json.dumps(req.get("args") or {}, ensure_ascii=False)[:800],
         "risk": risk, "decision": verdict["decision"],
         "reason": verdict["reason"], "source": verdict["source"]})
    return verdict


def client_thread(conn):
    try:
        buf = b""
        while b"\n" not in buf:
            chunk = conn.recv(65536)
            if not chunk:
                return
            buf += chunk
        req = json.loads(buf.decode("utf-8", "replace").strip() or "{}")
        resp = review(req) if isinstance(req, dict) else {"decision": "deny", "reason": "bad request"}
    except Exception as e:
        resp = {"decision": "deny", "risk": "high",
                "reason": f"监督者内部错误，按拒绝处理：{e}", "source": "rule"}
    try:
        conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
    except Exception:
        pass
    finally:
        try:
            conn.close()
        except Exception:
            pass


def main():
    try:
        os.unlink(SOCK)
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCK)
    os.chmod(SOCK, 0o666)  # 本机 unix socket；管家/助手均可访问
    srv.listen(16)
    log({"kind": "start", "sock": SOCK, "model": MODEL})
    print(f"[supervisor] listening {SOCK} model={MODEL}", flush=True)
    while True:
        try:
            conn, _ = srv.accept()
            threading.Thread(target=client_thread, args=(conn,), daemon=True).start()
        except Exception as e:
            log({"kind": "accept_error", "error": str(e)})


if __name__ == "__main__":
    main()
