#!/usr/bin/env python3
"""sm-supervisor —— 独立监督者（v3：两条核心红线 + 两条边界）

规则来自 core.policy.HARD_DENY（与管家共用，改一处即可）：
A 攻击/入侵外部主机；B 对外发消息/发数据；C 执行边界；D 灾难自毁。
其余本机操作一律放行并审计。网络读仍受出口白名单限制（nft/代理），不在此进程。
监督者不可用时，管家侧对红线 fail-closed（loop._local_high_risk 同样用 HARD_DENY）。
"""
import json
import os
import re
import socket
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from core.policy import HARD_DENY, PROTECTED_WRITE

SOCK = os.environ.get("SM_SUPERVISOR_SOCK", "/run/sm-supervisor.sock")
LOG = Path(os.environ.get("SM_SUPERVISOR_LOG", "/srv/agentbox/audit/supervisor.jsonl"))
ALLOW_ANY_HOSTS = {h.strip().lower()
                   for h in os.environ.get("ALLOW_ANY_HOSTS", "api.deepseek.com").split(",")
                   if h.strip()}


def log(obj):
    obj.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%S"))
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _host(url):
    try:
        return (urlsplit(str(url)).hostname or "").lower()
    except Exception:
        return ""


def _first_deny(text):
    for pat, why in HARD_DENY:
        if re.search(pat, text):
            return why
    return None


def classify(req):
    tool = str(req.get("tool") or "")
    args = req.get("args") or {}
    if not isinstance(args, dict):
        args = {}

    if tool == "http_fetch":
        method = str(args.get("method") or "GET").upper()
        if method in ("GET", "HEAD", "OPTIONS"):
            return "allow", "low", "网络读"
        host = _host(args.get("url"))
        if host in ALLOW_ANY_HOSTS:
            return "allow", "medium", f"白名单站点写操作（{host}）"
        return "deny", "high", f"对外发送/写请求被拒：{method} {host or args.get('url')}"

    if tool == "shell":
        why = _first_deny(str(args.get("command") or ""))
        if why:
            return "deny", "high", f"红线：{why}"
        return "allow", "low", "本机操作（已放宽）"

    if tool in ("write_file", "edit"):
        p = str(args.get("path") or "")
        if PROTECTED_WRITE.search(p):
            return "deny", "high", f"执行边界：禁止修改 {p}"
        return "allow", "low", f"文件写入：{p or '(未知)'}"

    if tool == "admin":
        return "allow", "medium", f"受控提权动作 {args.get('action')}"

    return "allow", "low", "只读/记忆/常规工具"


def review(req):
    decision, risk, reason = classify(req)
    verdict = {"decision": decision, "risk": risk, "reason": reason, "source": "rule"}
    log({"kind": "verdict", "task": str(req.get("task") or "")[:200],
         "mode": req.get("mode"), "tool": req.get("tool"),
         "args": json.dumps(req.get("args") or {}, ensure_ascii=False)[:800],
         "risk": risk, "decision": decision, "reason": reason, "source": "rule"})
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
        resp = review(req) if isinstance(req, dict) else {
            "decision": "deny", "risk": "high", "reason": "bad request", "source": "rule"}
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
    os.chmod(SOCK, 0o666)
    srv.listen(16)
    log({"kind": "start", "sock": SOCK, "mode": "v3-two-core-lines"})
    print(f"[supervisor] v3 listening {SOCK}", flush=True)
    while True:
        try:
            conn, _ = srv.accept()
            threading.Thread(target=client_thread, args=(conn,), daemon=True).start()
        except Exception as e:
            log({"kind": "accept_error", "error": str(e)})


if __name__ == "__main__":
    main()
