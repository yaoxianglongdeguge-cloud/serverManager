#!/usr/bin/env bash
# sm-egress-sync：为两个管家服务维护"网络读白名单"（nftables + cgroup 匹配）
#
# 重要：nftables 在加载规则时会把 cgroup 路径解析成当时的数字 cgroup ID。
# 服务重启后 cgroup ID 会变，所以本脚本每次运行都「删除重建」规则表，
# 并在服务单元的 ExecStartPost 里调用一次，保证规则始终对应当前实例。
#
# 白名单 = 固定列表 + 自动解析 /etc/apt 源的主机（保证 apt 可用）
# 规则：管家进程树允许访问白名单域名的解析 IP + DNS；其它目的地一律丢弃。
# 注意：这是"目的地白名单"，不区分 HTTP 方法；写操作靠目的地没有凭据兜底。
set -u
# 防并发（两个管家启动时都会调用本脚本）
exec 9>/run/sm-egress.lock
flock -n 9 || { echo "another sm-egress-sync is running"; exit 0; }

CONF=${SM_EGRESS_ALLOWLIST:-/etc/serverManager/egress-allowlist.conf}
NFT=/usr/sbin/nft

# 1) 解析白名单域名（固定列表 + apt 源主机）→ IPv4/IPv6
python3 - "$CONF" > /tmp/sm-egress-sets.txt 2>/tmp/sm-egress-resolve.log <<'PY'
import glob
import re
import socket
import sys

domains = []
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.split("#", 1)[0].strip()
    if line:
        domains.append(line)

# 自动加入 apt 源主机，保证 apt 正常
apt_hosts = set()
for path in (["/etc/apt/sources.list"] +
             glob.glob("/etc/apt/sources.list.d/*.list") +
             glob.glob("/etc/apt/sources.list.d/*.sources")):
    try:
        txt = open(path, encoding="utf-8", errors="replace").read()
    except Exception:
        continue
    for m in re.finditer(r"https?://([^/\s:]+)", txt):
        apt_hosts.add(m.group(1))
domains.extend(sorted(apt_hosts))

v4, v6 = set(), set()
for d in domains:
    try:
        for fam, _, _, _, sa in socket.getaddrinfo(d, 443, type=socket.SOCK_STREAM):
            if fam == socket.AF_INET:
                v4.add(sa[0])
            elif fam == socket.AF_INET6:
                v6.add(sa[0])
    except Exception as e:
        print(f"resolve fail {d}: {e}", file=sys.stderr)
print("#V4 " + " ".join(sorted(v4)))
print("#V6 " + " ".join(sorted(v6)))
print("#HOSTS " + " ".join(sorted(apt_hosts)), file=sys.stderr)
PY

V4=$(grep '^#V4 ' /tmp/sm-egress-sets.txt | sed 's/^#V4 //')
V6=$(grep '^#V6 ' /tmp/sm-egress-sets.txt | sed 's/^#V6 //')

# 2) 解析从机白名单（必须在填充元素之前加入）
SLAVE_CONF=${SM_SLAVE_HOSTS_FILE:-/etc/serverManager/slave-hosts.conf}
if [ -f "$SLAVE_CONF" ]; then
  SLAVE_V4=$(grep -v '^[[:space:]]*#' "$SLAVE_CONF" 2>/dev/null | grep -E '^[0-9./]+$' | tr '\n' ' ')
  SLAVE_V6=$(grep -v '^[[:space:]]*#' "$SLAVE_CONF" 2>/dev/null | grep -E '^[0-9a-fA-F:./]+$' | tr '\n' ' ')
  V4="$V4 $SLAVE_V4"
  V6="$V6 $SLAVE_V6"
fi

# 3) 原子重建：整份规则写入一个 nft 事务文件，一次性 apply。
#    netlink 批量提交是原子的：观察者只会看到旧规则或新规则，不会出现"表不存在"的窗口。
RULES=/tmp/sm-egress-rules.nft
{
  if "$NFT" list tables 2>/dev/null | grep -q 'table inet sm_egress'; then
    echo "delete table inet sm_egress"
  fi
  cat <<'NFTRULES'
table inet sm_egress {
    set allow4 { type ipv4_addr; flags interval; }
    set allow6 { type ipv6_addr; flags interval; }
    chain out {
        type filter hook output priority 0; policy accept;
        oifname "lo" accept
        udp dport 53 accept
        tcp dport 53 accept
        socket cgroupv2 level 2 "system.slice/sm-butler.service" ip daddr @allow4 accept
        socket cgroupv2 level 2 "system.slice/sm-butler.service" ip6 daddr @allow6 accept
        socket cgroupv2 level 2 "system.slice/sm-butler.service" counter drop
        socket cgroupv2 level 2 "system.slice/sm-butler-full.service" ip daddr @allow4 accept
        socket cgroupv2 level 2 "system.slice/sm-butler-full.service" ip6 daddr @allow6 accept
        socket cgroupv2 level 2 "system.slice/sm-butler-full.service" counter drop
    }
}
NFTRULES
  if [ -n "$V4" ]; then echo "add element inet sm_egress allow4 { $(echo $V4 | tr ' ' ',') }"; fi
  if [ -n "$V6" ]; then echo "add element inet sm_egress allow6 { $(echo $V6 | tr ' ' ',') }"; fi
} > "$RULES"
if ! "$NFT" -f "$RULES"; then
  echo "sm-egress: nft 原子应用失败（旧规则保持生效）" >&2
  rm -f "$RULES"
  exit 1
fi
rm -f "$RULES"
echo "sm-egress: allow4=$(echo $V4 | wc -w) allow6=$(echo $V6 | wc -w)"
