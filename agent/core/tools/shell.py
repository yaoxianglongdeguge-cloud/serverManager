# -*- coding: utf-8 -*-
"""shell 工具。"""
import re
import subprocess

from core import redact
from core.config import *  # noqa: F401,F403
from core.policy import blocked_reason, command_mutates
from .paths import truncate_output
from core import approvals
from core.state import _CURRENT

def tool_shell(command: str, cwd: str = None, timeout: int = None):
    if SM_MODE != "full":
        reason = blocked_reason(command)
        if reason:
            return {"error": reason, "command": command}
    workdir = str(safe_path(cwd)) if cwd else str(WORK)
    if not Path(workdir).is_dir():
        return {"error": f"cwd 不是目录：{workdir}"}
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": str(WORK),
        "LANG": "C.UTF-8",
        "TERM": "dumb",
        "SM_FROM_AGENT": "1",
    }
    # 标准模式下需要 root 的操作：人工审批（批准后由 sm-approved 以 root 执行）
    if SM_MODE != "full":
        priv = re.search(r"(^|[;&|]\s*)(systemctl\s+(start|stop|restart|reload|enable|disable|mask|unmask)|"
                         r"service\s+\S+\s+(start|stop|restart|reload)|apt(-get)?|dpkg\s+-i|"
                         r"mount|umount|useradd|usermod|passwd|crontab|nft|iptables|ufw|"
                         r"hostnamectl|timedatectl|loginctl\s+(enable-linger|disable-linger)|"
                         r"chown|chmod|tee\s+/etc)", command)
        if priv:
            r = approvals.request("shell", {"command": command, "cwd": workdir,
                                            "timeout": min(int(timeout or SHELL_TIMEOUT), 600)},
                                  f"标准模式需要 root 权限：{command[:120]}",
                                  _CURRENT.get("task_id", ""))
            if not r.get("approved"):
                return {"error": f"需要你审批（未批准）：{r.get('reason')}", "approval": True}
            out = r.get("result") or {}
            return {"exit_code": out.get("exit_code", 0), "output": out.get("output", ""),
                    "approved": True, "mutated": True}
    tmo = min(int(timeout or SHELL_TIMEOUT), 600)
    try:
        p = subprocess.run(["bash", "-lc", command], cwd=workdir, capture_output=True,
                           text=True, timeout=tmo, env=env)
        out = p.stdout
        if p.stderr:
            out += "\n[stderr]\n" + p.stderr
        redacted = 0
        if redact.ENABLED:
            out, redacted = redact.redact_text(out)
        res = {"exit_code": p.returncode, "output": truncate_output(out),
               "mutated": command_mutates(command)}
        if redacted:
            res["redacted_count"] = redacted
            res["redacted_note"] = "输出中的密钥/密码样式已被脱敏（***）"
        return res
    except subprocess.TimeoutExpired:
        return {"error": f"命令超时（>{tmo}s）", "command": command, "mutated": True}
