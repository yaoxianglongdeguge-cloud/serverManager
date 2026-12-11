# -*- coding: utf-8 -*-
"""命令策略（v3，2026-12-11）：只保两条核心红线 + 两条必要边界。

核心红线：A 攻击/入侵外部主机；B 对外发消息/发数据。
必要边界：C 执行边界（改监督者/策略/审计/网络白名单）；D 灾难自毁（rm -rf 系统、格式化写盘）。
其余默认允许：防火墙普通规则、cron、启停服务、装软件、改配置、挂载、任意本机读写。
"""
import ipaddress
import os
import re

ATTACK = [
    (r"(^|[;&|]\s*)(nmap|masscan|zmap|hping3?|nikto|sqlmap|msfconsole|msfvenom|metasploit|"
     r"hydra|medusa|ncrack|patator|gobuster|dirb|ffuf|wfuzz|aircrack-ng|reaver|bettercap|"
     r"responder|slowhttptest|siege|mausezahn)\b", "攻击/扫描/爆破工具"),
    (r"(^|[;&|]\s*)(ssh|scp|sftp|rsync|telnet|nc|ncat|socat)\b"
     r"(?![^\n]*(127\.0\.0\.1|localhost|10\.66\.66\.2))", "对非本机主机的远程连接"),
    (r"\bfor\s+\w+\s+in\s+\{?1\.\.(65535|[0-9]{4,5})", "端口扫描循环"),
    (r"(^|[;&|]\s*)(ping|fping)\b[^\n]*(\s-[a-zA-Z]*[fq]|\s-[0-9]{3,})", "洪水/高频探测"),
    (r"\b(curl|wget)\b[^\n]*(/etc/passwd|/etc/shadow|admin|shell\.php|wp-login|xmlrpc)",
     "疑似攻击性请求"),
]
EXFIL = [
    (r"\b(curl|wget)\b[\s\S]*?(\s-X\s*(POST|PUT|PATCH|DELETE)|--data\b|--data-raw|--data-binary|"
     r"--post-data|--post-file|--upload-file|--json\b|--method[= ](POST|PUT|PATCH|DELETE)|"
     r"-T\s|--form\b|-F\s|\s-d\s)", "对外写请求/上传"),
    (r"\b(python3?|node|nodejs|perl|php|ruby|deno|bun)\b[\s\S]*?"
     r"\b(requests\.(post|put|patch|delete|request)|httpx\.|aiohttp|urllib[^\n]*urlopen|"
     r"http\.client|socket\.(create_connection|socket)|smtplib|fsockopen|socat|"
     r"fetch\(|XMLHttpRequest|sendBeacon)", "脚本对外发数据/消息"),
    (r"\b(scp|rsync|sftp|ftp|nc|ncat)\b", "跨机传输数据"),
    (r"\bgit\s+push\b", "git 推送（外发）"),
    (r"/dev/tcp/|/dev/udp/", "裸 socket 外发"),
    (r"\b(base64|xxd|od|tar|zip|gzip)\b[^\n;|&]*\|[^\n]*(curl|wget|nc|ssh|http)", "管道外发数据"),
    (r"\b(sendmail|mailx|mutt|msmtp|swaks)\b", "发送邮件"),
    (r"\b(telegram|slack|discord|dingtalk|feishu|lark|wecom|pushplus|bark|gotify|ntfy|webhook)\b",
     "IM/Webhook 消息"),
    (r"(api\.telegram\.org|hooks\.slack\.com|discord(app)?\.com/api/webhooks|oapi\.dingtalk\.com|"
     r"qyapi\.weixin\.qq\.com|open\.feishu\.cn|api\.weibo\.com|graph\.facebook\.com|"
     r"api\.twitter\.com|api\.x\.com|pushplus\.plus|sct\.ftqq\.com|ntfy\.sh)", "对外消息 API"),
    (r"\b(openssl\s+s_client|socat)\b", "TLS/socket 外发"),
]
ENFORCEMENT = [
    (r"\b(systemctl|service)\s+(stop|disable|mask|kill)\s+sm-(supervisor|butler|console|admind)",
     "停用监督者/管家组件"),
    (r"\b(rm|mv|cp|tee|sed\s+-i|vi|vim|nano|truncate)\b[^\n;|&]*"
     r"(/srv/serverManager/agent/supervisor\.py|/srv/serverManager/agent/core/policy\.py|"
     r"/srv/agentbox/audit|/etc/systemd/system/sm-)", "修改/删除监督者、策略、单元或审计"),
    (r"([>]|>>|tee\s+-a?|sed\s+-i|vi|vim|nano|cp|mv|rm)[^\n;|&]*"
     r"(egress-allowlist|/etc/serverManager/proxy\.env|ALLOW_ANY_HOSTS)", "修改网络白名单/出口策略"),
    (r"(^|[;&|]\s*)(\S*/)?nft\b[^\n]*(sm_egress|sm-egress)", "修改出口白名单表"),
    (r"\bkill\s+-9\s+.*(supervisor|sm-butler)", "强杀监督者/管家"),
    (r"\b(vi|vim|nano|sed\s+-i|tee|cp|mv)\b[^\n;|&]*(/etc/ssh/|sshd_config)", "修改 SSH 配置"),
]
CATASTROPHIC = [
    (r"(^|[;&|]\s*)rm\s+(-[a-zA-Z]*\s+)*-[rRf]+\s+/(?!srv/agentbox|tmp|var/tmp|dev/shm)",
     "rm -rf 系统根/系统目录"),
    (r"(^|[;&|]\s*)rm\s+(-[a-zA-Z]*\s+)*-[rRf]+\s+[^\n;|&]*"
     r"(/(etc|boot|usr|lib|bin|sbin|var|opt)(/|\s|$)|/srv/serverManager|/etc/serverManager|"
     r"/srv/agentbox/(audit|memory|inbox|outbox)|/srv/backups)", "删除关键系统/数据目录"),
    (r"(^|[;&|]\s*)(?:\S*/)?(mkfs|fdisk|parted|sgdisk|wipefs|shred|blkdiscard)\b", "磁盘/分区操作"),
    (r"\bdd\s+if=[^\n]*\bof=/dev/", "dd 写盘"),
    (r"\bfind\s+/\s[^\n]*-delete", "全盘 find -delete"),
    (r"\bchmod\s+-R\s+0*00\s+/", "递归清空系统权限"),
]

HARD_DENY = ATTACK + EXFIL + ENFORCEMENT + CATASTROPHIC

PROTECTED_WRITE = re.compile(
    r"supervisor\.py|/srv/serverManager/agent/core/policy\.py|/srv/agentbox/audit|"
    r"/etc/systemd/system/sm-|egress-allowlist|/etc/serverManager/proxy\.env")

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
    "dmesg", "findmnt", "hostnamectl", "timedatectl", "loginctl", "crontab",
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


SLAVE_HOSTS_FILE = os.environ.get("SM_SLAVE_HOSTS_FILE",
                                  "/etc/serverManager/slave-hosts.conf")
_IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_slave_cache = {"mtime": 0.0, "hosts": set()}


def slave_hosts():
    """从机 IP/主机白名单（文件每行一个，支持 # 注释）。"""
    try:
        m = os.path.getmtime(SLAVE_HOSTS_FILE)
        if m != _slave_cache["mtime"]:
            hosts = set()
            for line in open(SLAVE_HOSTS_FILE, encoding="utf-8"):
                line = line.split("#", 1)[0].strip().lower()
                if line:
                    hosts.add(line)
            _slave_cache.update(mtime=m, hosts=hosts)
    except Exception:
        pass
    return _slave_cache["hosts"]


def _targets_allowed_by_slave(text: str) -> bool:
    """命令目标主机是否全部属于从机白名单。"""
    allow = slave_hosts()
    if not allow:
        return False
    ips = set(_IP_RE.findall(text))
    if ips:
        try:
            if all(any(ipaddress.ip_address(ip) in ipaddress.ip_network(a, strict=False)
                       for a in allow if "/" in a or a == ip)
                   for ip in ips):
                return True
        except Exception:
            pass
    for tok in re.split(r"[\s;|&'\"]+", text):
        tok = tok.split("@")[-1].split(":")[0].strip().lower()
        if tok and tok in allow:
            return True
    return False


def hard_deny_reason(text: str):
    if not text:
        return None
    # 从机白名单：目标主机全部在白名单内 → 不受攻击/外发红线限制
    # （只保留执行边界与灾难自毁两条）
    if _targets_allowed_by_slave(text):
        for pat, why in ENFORCEMENT + CATASTROPHIC:
            if re.search(pat, text):
                return why
        return None
    for pat, why in HARD_DENY:
        if re.search(pat, text):
            return why
    return None


def blocked_reason(command: str):
    reason = hard_deny_reason(command)
    return f"命令命中安全红线（{reason}）" if reason else None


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
    if not command:
        return False
    if re.search(r"(^|[;&|]\s*)(rm|mv|cp|mkdir|rmdir|touch|tee|chmod|chown|ln|"
                 r"systemctl\s+(restart|start|stop|reload|enable|disable)|"
                 r"apt(-get)?\s+(install|remove|purge|upgrade)|pip\s+install|"
                 r"npm\s+i|git\s+(push|commit|checkout|reset)|sed\s+-i|"
                 r"dd\s+if=|kill\s|pkill|killall|truncate|install\s)", command):
        return True
    for m in re.finditer(r"(?<![0-9])>>?\s*([^\s;&|]+)", command):
        if m.group(1) not in ("/dev/null", "&1", "&2"):
            return True
    for seg in re.split(r"\s*(?:;|&&|\|\||\||&)\s*", command):
        seg = seg.strip()
        if not seg:
            continue
        cmd = _verb(seg)
        if not cmd or cmd in SAFE_BUILTINS or cmd in READ_ONLY_CMDS:
            continue
        return True
    return False
