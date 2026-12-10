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


def command_mutates(command: str) -> bool:
    """粗略判断命令是否会改变系统状态；读取类命令不强制验证。"""
    if re.search(r"(^|[;&|]\s*)(rm|mv|cp|mkdir|rmdir|touch|tee|chmod|chown|ln|"
                 r"systemctl\s+(restart|start|stop|reload|enable|disable)|"
                 r"apt(-get)?\s+(install|remove|purge|upgrade)|pip\s+install|"
                 r"npm\s+i|git\s+(push|commit|checkout|reset)|sed\s+-i|"
                 r"dd\s+if=|kill\s|pkill|killall|truncate|install\s)", command):
        return True
    first = command.strip().split()
    if not first:
        return False
    if first[0] in ("for", "while", "if", "case", "until", "do", "then", "else",
                    "fi", "done", "{", "(", "!"):
        return False  # 控制结构本身不写系统；内部命令由上方正则判断
    cmd = first[0]
    # 去掉 shell 分隔符/重定向等标点（如 "uptime;"），并跳过 FOO=bar 形式的环境变量前缀
    for tok in first:
        m = re.match(r"^[A-Za-z0-9_.\-]+", tok)
        if not m:
            continue
        cand = m.group(0)
        if "=" in tok and cand and tok.split("=", 1)[0].isidentifier():
            continue
        cmd = cand
        break
    if cmd in ("python3", "python") and re.search(r"\bopen\([^)]*,\s*['\"][wa]", command):
        return True
    return cmd not in READ_ONLY_CMDS
