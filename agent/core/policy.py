# -*- coding: utf-8 -*-
"""命令策略：网络白名单 + 其它默认允许、只禁止明确红线（黑名单）。

安全模型（2026-12-11 调整）：
- **网络**：仍然严格白名单（nftables 出口白名单 + 出口代理 + 监督者网络写规则），不在此文件；
- **非网络**：默认允许（读写文件、启停服务、装软件、改系统配置……），
  只有下列「绝对红线」禁止；没想到的操作默认放行（由沙箱兜底）。

红线：1 提权 / 2 网络边界 / 3 绕过监督·篡改审计 / 4 持久化后门 /
      5 灾难磁盘与关键数据删除 / 6 电源·内核·挂载。
"""
import re

HARD_DENY = [
    # 1. 提权
    (r"(^|[;&|]\s*)(sudo|su|doas|pkexec|setpriv|runuser)\b", "提权命令"),
    # 2. 网络边界：防火墙 / 路由 / DNS / 内核网络参数
    (r"(^|[;&|]\s*)(?:\S*/)?(nft|iptables|ip6tables|ufw|firewall-cmd|iptables-legacy|ebtables)\b(?!\s+(list|status|-L))",
     "修改系统防火墙/网络策略"),
    (r"\bip\s+(link|addr|route|rule|neigh)\s+(add|del|delete|set|replace|flush|change)\b",
     "修改网卡/路由配置"),
    (r"\bsysctl\s+(-w|.*\bnet\.)", "修改内核网络参数"),
    (r"(>|>>|tee\s+-a?|sed\s+-i)[^\n;|&]*(/etc/resolv\.conf|/etc/hosts|/etc/netplan|/etc/network/)",
     "修改 DNS/网络配置"),
    # 3. 绕过监督 / 篡改审计 / 改管家组件
    (r"\b(systemctl|service)\s+(stop|disable|mask|kill)\s+sm-(supervisor|butler|console|admind)",
     "停用监督者/管家组件"),
    (r"\b(rm|mv|cp|tee|sed\s+-i|vi|vim|nano|truncate)\b[^\n;|&]*"
     r"(/srv/serverManager/agent/supervisor\.py|/srv/serverManager/agent/core/policy\.py|"
     r"/etc/systemd/system/sm-|/srv/agentbox/audit)", "修改/删除监督者、策略、单元或审计"),
    (r"\b(vi|vim|nano|sed\s+-i|tee|cp|mv)\b[^\n;|&]*(/etc/ssh/|sshd_config)", "修改 SSH 配置"),
    (r"\bkill\s+-9\s+.*(supervisor|sm-butler)", "强杀监督者/管家"),
    # 4. 持久化后门
    (r"(^|[;&|]\s*)crontab\s+(-[eE]|(?![-\s]*$)[^\s-])", "crontab 持久化写入"),
    ((r"(>|>>|tee\s+-a?|sed\s+-i|cp|mv|rm|chmod|chown)[^\n;|&]*(/etc/cron|/etc/crontab|/var/spool/cron)", "cron 持久化写入")),
    (r"(>>|tee\s+-a)\s*[^\n;|&]*(\.bashrc|\.profile|\.bash_profile|authorized_keys|/etc/rc\.local|"
     r"/etc/profile\.d/)", "写启动脚本/授权密钥"),
    (r"\b(systemctl\s+enable|systemd-run)\b", "开机自启/后台常驻"),
    (r"@reboot", "开机自启"),
    (r"\b(useradd|usermod|adduser|passwd|chpasswd)\b", "账户变更"),
    # 5. 灾难性磁盘/数据
    (r"(^|[;&|]\s*)(?:sudo\s+)?(mkfs|mkswap|fdisk|parted|sgdisk|wipefs|shred|blkdiscard)\b", "磁盘/分区操作"),
    (r"\bdd\s+if=[^\n]*\bof=/dev/", "dd 写盘"),
    (r"(^|[;&|]\s*)rm\s+(-[a-zA-Z]*\s+)*-[rRf]+\s+/(?!srv/agentbox|tmp|var/tmp|dev/shm)",
     "rm -rf 系统根/系统目录"),
    (r"(^|[;&|]\s*)rm\s+(-[a-zA-Z]*\s+)*-[rRf]+\s+[^\n;|&]*"
     r"(/srv/serverManager|/etc/serverManager|/srv/agentbox/(audit|memory|inbox|outbox)|/srv/backups)",
     "删除关键数据目录（仓库/配置/记忆/审计/备份）"),
    (r"\bfind\s+/\s[^\n]*-delete", "全盘 find -delete"),
    # 6. 系统电源/内核/挂载
    (r"(^|[;&|]\s*)(?:sudo\s+)?(shutdown|reboot|poweroff|halt|kexec)\b", "关机/重启/内核启动"),
    (r"(^|[;&|]\s*)(?:sudo\s+)?(insmod|rmmod|modprobe)\b", "内核模块操作"),
    (r"(^|[;&|]\s*)(?:sudo\s+)?(mount|umount|swapoff)\b", "挂载/卸载文件系统"),
]

# 写保护路径：write_file/edit 禁止（完整模式也禁止）
PROTECTED_WRITE = re.compile(
    r"supervisor\.py|/srv/serverManager/agent/core/policy\.py|/srv/agentbox/audit|"
    r"/etc/systemd/system/sm-|/srv/serverManager/deploy/healthcheck\.sh")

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
    "dmesg", "findmnt", "hostnamectl", "timedatectl", "loginctl",
    "netstat", "ethtool", "sar", "lscpu", "lsmem", "lsmod", "lspci",
    "lsusb", "dmidecode", "smartctl", "who", "w", "last", "lastlog", "users",
    "groups", "getconf", "locale", "ulimit", "systemd-analyze",
    "iw", "nmcli", "resolvectl", "upower", "lshw", "hwinfo",
    "systemd-detect-virt", "aa-status", "apparmor_status", "readlink", "basename",
    "dirname", "realpath", "lsns", "strings", "od",
}

SAFE_BUILTINS = {
    "cd", "pushd", "popd", "export", "set", "unset", "alias", "unalias",
    "source", ".", "printf", "read", "let", "shift", "return", "break",
    "continue", "wait", "jobs", "fg", "bg", "history", "true", "false",
    ":", "[", "test", "echo", "eval", "exec",
}


def hard_deny_reason(text: str):
    """命中绝对红线时返回原因，否则 None。"""
    if not text:
        return None
    for pat, why in HARD_DENY:
        if re.search(pat, text):
            return why
    return None


def blocked_reason(command: str):
    """标准模式 shell 拦截：只拦绝对红线（其它默认允许）。"""
    reason = hard_deny_reason(command)
    if reason:
        return f"命令命中安全红线（{reason}）"
    return None


def _verb(segment: str):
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
    if re.search(r"(^|[;&|]\s*)(rm|mv|cp|mkdir|rmdir|touch|tee|chmod|chown|ln|"
                 r"systemctl\s+(restart|start|stop|reload|enable|disable)|"
                 r"apt(-get)?\s+(install|remove|purge|upgrade)|pip\s+install|"
                 r"npm\s+i|git\s+(push|commit|checkout|reset)|sed\s+-i|"
                 r"dd\s+if=|kill\s|pkill|killall|truncate|install\s)", command):
        return True
    for m in re.finditer(r"(?<![0-9])>>?\s*([^\s;&|]+)", command):
        target = m.group(1)
        if target in ("/dev/null", "&1", "&2"):
            continue
        return True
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
