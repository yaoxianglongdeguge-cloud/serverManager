# -*- coding: utf-8 -*-
"""命令策略：危险命令拦截 + 只读/变更判断。"""
import re

DENY_CMDS = [
    r"\bsudo\b", r"\bsu\s", r"\bmount\b", r"\bumount\b", r"\bnft\b",
    r"\biptables\b", r"\bip6?tables\b", r"\bdd\s+if=", r"\bmkfs",
    r"\brm\s+-rf\s+/(?!srv/agentbox)", r"\bchown\b", r"\bchmod\b.*\s/\b",
    r"\bshutdown\b", r"\breboot\b", r"\bpoweroff\b", r"\bhalt\b",
]
SVC_WRITE = (r"\b(start|stop|restart|reload|try-restart|force-reload|reload-or-restart|"
             r"enable|disable|mask|unmask|kill|isolate|set-property|daemon-reload|"
             r"daemon-reexec|link|preset)\b")


def blocked_reason(command: str):
    for pat in DENY_CMDS:
        if re.search(pat, command):
            return f"命令被策略拒绝（匹配 {pat}）"
    if re.search(r"\bsystemctl\b", command) and re.search(SVC_WRITE, command):
        return "systemctl 写操作被拒绝（标准模式只允许 status/is-active/list/show 等只读命令）"
    if re.search(r"\bservice\s+\S+\s+(start|stop|restart|reload)\b", command):
        return "service 写操作被拒绝（只读命令请用 systemctl status）"
    return None


# 判断 shell 命令是否产生变更（用于是否强制验证）
READ_ONLY_CMDS = {
    "ls", "cat", "head", "tail", "grep", "rg", "find", "stat", "file", "wc",
    "df", "du", "free", "ps", "uptime", "ss", "ip", "ifconfig", "journalctl",
    "date", "hostname", "uname", "nproc", "id", "whoami", "pwd", "echo", "env",
    "printenv", "which", "type", "command", "md5sum", "sha256sum", "sha1sum",
    "sort", "uniq", "cut", "awk", "sed", "diff", "cmp", "tree", "lsof", "vmstat",
    "iostat", "mpstat", "sensors", "lsblk", "blkid", "mountpoint", "getent",
    "dig", "nslookup", "host", "ping", "traceroute", "curl", "wget", "test",
    "true", "false", "sleep", "seq", "tr", "xargs", "jq", "python3", "pip",
    "pip3", "npm", "node", "git", "apt-cache", "apt", "dpkg", "systemctl",
    "dmesg", "findmnt", "hostnamectl", "timedatectl", "loginctl", "lsblk",
    "blkid", "netstat", "ethtool", "sar", "lscpu", "lsmem", "lsmod", "lspci",
    "lsusb", "dmidecode", "smartctl", "who", "w", "last", "lastlog", "users",
    "groups", "getconf", "locale", "ulimit", "systemd-analyze", "awk", "sed",
    "iw", "nmcli", "resolvectl", "upower", "sensors", "sensor", "lshw", "hwinfo",
    "systemd-detect-virt", "aa-status", "apparmor_status", "readlink", "basename",
    "dirname", "realpath", "stat", "df", "free", "lsns", "loginctl", "journalctl",
    "ss", "ip", "ping", "dig", "host", "nslookup", "getent", "hostname", "date",
    "ls", "cat", "grep", "head", "tail", "wc", "find", "sort", "uniq", "cut",
    "tr", "xargs", "jq", "awk", "sed", "file", "strings", "od", "md5sum",
    "sha256sum", "diff", "cmp", "tree", "lsof", "vmstat", "iostat", "mpstat",
}


SAFE_BUILTINS = {
    "cd", "pushd", "popd", "export", "set", "unset", "alias", "unalias",
    "source", ".", "printf", "read", "let", "shift", "return", "break",
    "continue", "wait", "jobs", "fg", "bg", "history", "true", "false",
    ":", "[", "test", "echo", "eval", "exec",
}


def _verb(segment: str):
    """取一个简单命令的动词（跳过 FOO=bar 前缀、路径）。"""
    for tok in segment.split():
        m = re.match(r"^[A-Za-z0-9_.\-/]+", tok)
        if not m:
            continue
        cand = m.group(0)
        if "=" in tok and cand.split("=")[0].isidentifier():
            continue
        return cand.rsplit("/", 1)[-1]
    return None


def command_mutates(command: str) -> bool:
    """判断 shell 命令是否会改变系统状态（逐段判断，读取类不强制验证）。"""
    if not command:
        return False
    # 明确写操作
    if re.search(r"(^|[;&|]\s*)(rm|mv|cp|mkdir|rmdir|touch|tee|chmod|chown|ln|"
                 r"systemctl\s+(restart|start|stop|reload|enable|disable)|"
                 r"apt(-get)?\s+(install|remove|purge|upgrade)|pip\s+install|"
                 r"npm\s+i|git\s+(push|commit|checkout|reset)|sed\s+-i|"
                 r"dd\s+if=|kill\s|pkill|killall|truncate|install\s)", command):
        return True
    # 重定向写文件（> / >>，排除 >/dev/null 与 2>&1）
    for m in re.finditer(r"(?<![0-9])>>?\s*([^\s;&|]+)", command):
        target = m.group(1)
        if target in ("/dev/null", "&1", "&2"):
            continue
        return True
    # 按 ; && || | & 分段，逐段看动词
    for seg in re.split(r"\s*(?:;|&&|\|\||\||&)\s*", command):
        seg = seg.strip()
        if not seg:
            continue
        cmd = _verb(seg)
        if not cmd:
            continue
        if cmd in SAFE_BUILTINS or cmd in READ_ONLY_CMDS:
            continue
        return True
    return False
