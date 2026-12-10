#!/usr/bin/env python3
"""结构化机器探针（只读）—— 电脑管理 agent 的"眼睛"

优先用成熟库（psutil）采集系统/网络/磁盘/传感器信息，避免手写 /proc、df、ip 解析；
库覆盖不到的细节（网卡双工、WiFi SSID、SMART、systemctl、安全基线、日志、定时、证书）
才调用系统命令。

领域：system / hardware / network / storage / service / package / security /
      logs / cron / power / cert / inventory（全量快照 + 变化检测）
只读；结果存档 /srv/agentbox/probe/，快照 /srv/agentbox/inventory/，
并生成 MACHINE.md 机器档案供任务开头注入。
"""
import json
import os
import re
import subprocess
import time
from pathlib import Path

try:
    import psutil
    HAS_PSUTIL = True
except Exception:  # pragma: no cover
    psutil = None
    HAS_PSUTIL = False

BASE = Path(os.environ.get("SM_ROOT", "/srv/agentbox"))
PROBE_DIR = BASE / "probe"
INV_DIR = BASE / "inventory"
SHELL_TIMEOUT = int(os.environ.get("SM_PROBE_TIMEOUT", "25"))
MAX_TEXT = 1500

for d in (PROBE_DIR, INV_DIR):
    d.mkdir(parents=True, exist_ok=True)


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def sh(cmd, timeout=None):
    try:
        p = subprocess.run(["/bin/bash", "-lc", cmd], capture_output=True, text=True,
                           timeout=timeout or SHELL_TIMEOUT,
                           env={"PATH": "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                                "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"})
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", "command not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout>{timeout or SHELL_TIMEOUT}s"
    except Exception as e:
        return 1, "", str(e)


def jsh(cmd, timeout=None):
    rc, out, err = sh(cmd, timeout)
    try:
        return json.loads(out), err
    except Exception:
        return None, (err or out)[:300]


def txt(s, n=MAX_TEXT):
    s = (s or "").strip()
    return s if len(s) <= n else s[: n // 2] + "\n…(截断)…\n" + s[-n // 2:]


def _read(path, n=MAX_TEXT):
    try:
        return txt(Path(path).read_text(errors="replace"), n)
    except Exception:
        return ""


def human_secs(s):
    try:
        s = int(s)
    except (TypeError, ValueError):
        return str(s)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    parts = []
    if d:
        parts.append(f"{d}天")
    if h:
        parts.append(f"{h}小时")
    if m:
        parts.append(f"{m}分钟")
    if not parts:
        parts.append(f"{s}秒")
    return "".join(parts)


# ---------------- 各领域探针 ----------------
def probe_system():
    d = {}
    rc, out, _ = sh("cat /etc/os-release")
    d["os_release"] = {k: v.strip('"') for k, v in re.findall(r"^(\w+)=(.*)$", out, re.M)}
    d["kernel"] = sh("uname -srm")[1].strip()
    d["hostname"] = sh("hostname")[1].strip()[:200]
    d["boot_cmdline"] = sh("cat /proc/cmdline")[1].strip()[:500]
    d["virtualization"] = sh("systemd-detect-virt 2>/dev/null")[1].strip() or "none"
    d["time"] = sh("date '+%F %T %Z'")[1].strip()
    if HAS_PSUTIL:
        m, s = psutil.virtual_memory(), psutil.swap_memory()
        d["uptime"] = human_secs(time.time() - psutil.boot_time())
        d["load"] = [round(x, 2) for x in psutil.getloadavg()]
        d["cpu_count"] = psutil.cpu_count(logical=True)
        d["memory"] = {"MemTotal": f"{m.total // 1024} kB",
                       "MemAvailable": f"{m.available // 1024} kB",
                       "MemUsed": f"{(m.total - m.available) // 1024} kB",
                       "MemPercent": m.percent,
                       "SwapTotal": f"{s.total // 1024} kB",
                       "SwapFree": f"{s.free // 1024} kB"}
        d["processes"] = len(psutil.pids())
        d["boot_time"] = time.strftime("%F %T", time.localtime(psutil.boot_time()))
    else:
        load = sh("cat /proc/loadavg")[1].split()
        mem = {}
        for line in sh("cat /proc/meminfo")[1].splitlines():
            k, v = line.split(":", 1)
            mem[k.strip()] = v.strip()
        d["load"] = load[:3]
        d["cpu_count"] = sh("nproc")[1].strip()
        d["memory"] = {k: mem.get(k) for k in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree")}
        d["uptime"] = sh("uptime -p")[1].strip()
    return d


def probe_hardware():
    d = {}
    model = ""
    for line in _read("/proc/cpuinfo", 4000).splitlines():
        if line.lower().startswith("model name"):
            model = line.split(":", 1)[1].strip()
            break
    cpu = {"model": model}
    if HAS_PSUTIL:
        cpu["logical_cores"] = psutil.cpu_count(logical=True)
        cpu["physical_cores"] = psutil.cpu_count(logical=False)
        try:
            f = psutil.cpu_freq()
            if f:
                cpu["freq_mhz"] = {"current": round(f.current), "min": round(f.min), "max": round(f.max)}
        except Exception:
            pass
    d["cpu"] = cpu
    dmi = {}
    for k, f in (("vendor", "/sys/class/dmi/id/sys_vendor"), ("product", "/sys/class/dmi/id/product_name"),
                 ("bios_version", "/sys/class/dmi/id/bios_version"),
                 ("bios_date", "/sys/class/dmi/id/bios_date")):
        dmi[k] = _read(f, 120).strip()
    d["dmi"] = dmi
    d["pci"] = txt(sh("lspci -nn 2>/dev/null | head -40")[1], 1200)
    d["usb"] = txt(sh("lsusb 2>/dev/null | head -30")[1], 900)
    d["gpu"] = txt(sh("nvidia-smi --query-gpu=name,memory.total,utilization.gpu --format=csv,noheader 2>/dev/null"
                      " || lspci -nn 2>/dev/null | grep -Ei 'vga|3d|display'")[1], 600)
    temps, fans = {}, {}
    if HAS_PSUTIL:
        try:
            temps = {k: [{"label": x.label, "current": x.current} for x in v]
                     for k, v in psutil.sensors_temperatures().items()}
        except Exception:
            temps = {}
        try:
            fans = {k: [x.current for x in v] for k, v in (psutil.sensors_fans() or {}).items()}
        except Exception:
            fans = {}
    d["thermal"] = temps
    d["fans"] = fans
    d["thermal_sysfs"] = txt(sh("for z in /sys/class/thermal/thermal_zone*; do "
                                "[ -e \"$z/temp\" ] && echo \"$(cat $z/type 2>/dev/null): $(cat $z/temp 2>/dev/null)\"; done")[1], 600)
    d["smart"] = txt(sh("for d in /dev/nvme?n1 /dev/sd?; do [ -b \"$d\" ] && "
                        "smartctl -H -A \"$d\" 2>/dev/null | grep -Ei 'health|Reallocated|Temperature|Wear|"
                        "Media and Data|Percentage Used' | head -8; done")[1], 1000)
    return d


def probe_network():
    d = {}
    nics = []
    if HAS_PSUTIL:
        addrs = psutil.net_if_addrs()
        stats = psutil.net_if_stats()
        io = psutil.net_io_counters(pernic=True)
        for name, st in stats.items():
            iface = {"ifname": name, "state": "up" if st.isup else "down",
                     "speed_mbps": st.speed or None, "mtu": st.mtu,
                     "kind": "wifi" if name.startswith(("wl", "wlan")) else "physical",
                     "addresses": [], "stats": {}}
            for a in addrs.get(name, []):
                if a.family == 17:  # AF_PACKET → MAC
                    iface["mac"] = a.address
                    continue
                fam = "inet" if a.family == 2 else ("inet6" if a.family == 10 else str(a.family))
                iface["addresses"].append({"family": fam, "addr": a.address,
                                           "netmask": a.netmask})
            i = io.get(name)
            if i:
                iface["stats"] = {"rx_bytes": i.bytes_recv, "tx_bytes": i.bytes_sent,
                                  "rx_errors": i.errin, "tx_errors": i.errout,
                                  "rx_dropped": i.dropin, "tx_dropped": i.dropout}
            if name == "lo":
                continue
            eth = sh(f"ethtool {name} 2>/dev/null | grep -E 'Speed|Duplex|Link detected'")[1]
            if eth.strip():
                iface["link_detail"] = txt(eth, 300)
            if iface["kind"] == "wifi":
                wifi = sh(f"iw dev {name} link 2>/dev/null | grep -E 'SSID|signal|bitrate'")[1]
                if wifi.strip():
                    iface["wifi"] = txt(wifi, 400)
            nics.append(iface)
    else:
        _, links, _ = jsh("ip -j link show")
        for l in (links or []):
            nics.append({"ifname": l.get("ifname"), "state": l.get("operstate"),
                         "mtu": l.get("mtu"), "mac": l.get("address"),
                         "kind": "physical", "addresses": [], "stats": {}})
    d["interfaces"] = nics
    routes, _ = jsh("ip -j route show 2>/dev/null")
    d["routes"] = {"default": [r for r in (routes or []) if r.get("dst") == "default"],
                   "count": len(routes or [])}
    d["dns"] = txt(sh("cat /etc/resolv.conf 2>/dev/null | grep -vE '^#'")[1], 400)
    d["listening"] = txt(sh("ss -tulpn 2>/dev/null | awk 'NR==1 || /LISTEN/' | head -40")[1], 1500)
    d["established"] = txt(sh("ss -tun state established 2>/dev/null | head -30")[1], 1200)
    d["firewall"] = txt(sh("ufw status 2>/dev/null || nft list ruleset 2>/dev/null | head -20 || "
                           "iptables -S 2>/dev/null | head -20")[1], 800)
    if HAS_PSUTIL:
        d["net_dev"] = {k: {"rx_bytes": v.bytes_recv, "tx_bytes": v.bytes_sent,
                            "rx_dropped": v.dropin, "tx_dropped": v.dropout}
                        for k, v in psutil.net_io_counters(pernic=True).items()}
    else:
        d["net_dev"] = txt(sh("cat /proc/net/dev")[1], 900)
    d["neighbors"] = txt(sh("ip -j neigh show 2>/dev/null")[1], 1200)
    return d


def probe_storage():
    d = {}
    mounts = []
    if HAS_PSUTIL:
        for p in psutil.disk_partitions(all=False):
            if p.fstype in ("tmpfs", "devtmpfs", "squashfs", "overlay", "ramfs"):
                continue
            try:
                u = psutil.disk_usage(p.mountpoint)
            except Exception:
                continue
            if u.total < 64 * 1024 * 1024:
                continue
            mounts.append({"mount": p.mountpoint, "device": p.device, "fstype": p.fstype,
                           "size_gb": round(u.total / 1e9, 1), "used_gb": round(u.used / 1e9, 1),
                           "avail_gb": round(u.free / 1e9, 1), "use_pct": f"{u.percent:.0f}%"})
    if not mounts:
        df = sh("df -PT -B1 2>/dev/null")[1]
        for line in df.splitlines()[1:]:
            parts = line.split(None, 6)
            if len(parts) < 7:
                continue
            dev, fstype, size, used, avail, pct, mnt = parts
            try:
                size_i, used_i, avail_i = int(size), int(used), int(avail)
            except ValueError:
                continue
            if size_i < 64 * 1024 * 1024 or fstype in ("tmpfs", "devtmpfs", "squashfs", "overlay"):
                continue
            mounts.append({"mount": mnt, "device": dev, "fstype": fstype,
                           "size_gb": round(size_i / 1e9, 1), "used_gb": round(used_i / 1e9, 1),
                           "avail_gb": round(avail_i / 1e9, 1), "use_pct": pct})
    d["mounts"] = mounts[:20]
    d["inode"] = txt(sh("df -iP 2>/dev/null")[1], 900)
    lsblk, _ = jsh("lsblk -J -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT,MODEL 2>/dev/null")
    if lsblk:
        d["block_devices"] = lsblk.get("blockdevices", [])[:20]
    if HAS_PSUTIL:
        io = psutil.disk_io_counters(perdisk=True)
        d["io"] = {k: {"read_bytes": v.read_bytes, "write_bytes": v.write_bytes,
                       "read_count": v.read_count, "write_count": v.write_count}
                   for k, v in (io or {}).items() if k and not k.startswith(("loop", "ram"))}
    else:
        d["io"] = txt(sh("cat /proc/diskstats 2>/dev/null | head -20")[1], 1000)
    d["raid"] = txt(sh("cat /proc/mdstat 2>/dev/null | head -15")[1], 500)
    d["lvm"] = txt(sh("pvs 2>/dev/null; vgs 2>/dev/null; lvs 2>/dev/null")[1], 600)
    return d


def probe_service():
    d = {}
    running = sh("systemctl list-units --type=service --state=running --no-pager --plain 2>/dev/null")[1]
    units = [line.split()[0] for line in running.splitlines()
             if line.strip() and not line.startswith("UNIT") and ".service" in line]
    d["running_services"] = units[:80]
    d["running_count"] = len(units)
    failed = sh("systemctl list-units --state=failed --no-pager --plain 2>/dev/null")[1]
    failed_units = []
    for ln in failed.splitlines():
        s = ln.strip()
        if not s or s.startswith(("UNIT", "0 loaded", "Legend", "To ", "ACTIVE", "SUB")):
            continue
        first = s.split()[0]
        if re.search(r"\.(service|mount|socket|timer|path|target|swap|device|scope|slice)$", first):
            failed_units.append(first)
    d["failed_units"] = failed_units[:40]
    d["failed_count"] = len(failed_units)
    d["failed_raw"] = txt(failed, 600)
    d["timers"] = txt(sh("systemctl list-timers --no-pager 2>/dev/null | head -20")[1], 1200)
    d["sockets"] = txt(sh("systemctl list-sockets --no-pager 2>/dev/null | head -20")[1], 1000)
    d["target"] = sh("systemctl get-default")[1].strip()
    return d


def probe_package():
    d = {}
    d["dpkg_count"] = sh("dpkg -l 2>/dev/null | grep -c '^ii'")[1].strip()
    d["upgradable"] = txt(sh("apt list --upgradable 2>/dev/null | head -25")[1], 1000)
    d["sources"] = txt(sh("grep -hE '^(deb|URIs:)' /etc/apt/sources.list /etc/apt/sources.list.d/* 2>/dev/null "
                          "| head -15")[1], 800)
    d["apt_lists_age"] = sh("ls -l --time-style=+%F /var/lib/apt/lists/ 2>/dev/null | head -3")[1]
    d["python_pkgs"] = sh("pip list 2>/dev/null | wc -l")[1].strip()
    return d


def probe_security():
    d = {}
    d["listening_public"] = txt(sh("ss -tulpn 2>/dev/null | awk '/LISTEN/ && $5 !~ /127.0.0.1|\\[::1\\]/' "
                                   "| head -25")[1], 1000)
    d["users_shell"] = txt(sh("awk -F: '$7 !~ /(nologin|false)$/ {print $1\":\"$3\":\"$7}' /etc/passwd 2>/dev/null")[1], 500)
    d["sudo_group"] = txt(sh("getent group sudo 2>/dev/null")[1], 300)
    d["failed_logins"] = txt(sh("lastb 2>/dev/null | head -10")[1], 600)
    d["ssh"] = txt(sh("grep -vE '^\\s*#|^\\s*$' /etc/ssh/sshd_config 2>/dev/null | head -20")[1], 700)
    d["sudoers"] = txt(sh("grep -RvE '^\\s*#|^\\s*$' /etc/sudoers.d/ 2>/dev/null | head -15")[1], 600)
    d["apparmor"] = sh("aa-status 2>/dev/null | head -5 || echo 'no apparmor'")[1]
    d["updates_pending"] = sh("apt list --upgradable 2>/dev/null | grep -ci upgradable")[1].strip()
    d["tls"] = probe_cert().get("certificates", [])
    return d


def probe_logs():
    d = {}
    d["journal_err_24h"] = txt(sh("journalctl -p err --since '24 hours ago' --no-pager 2>/dev/null | tail -40")[1], 2000)
    d["dmesg_tail"] = txt(sh("dmesg 2>/dev/null | tail -25 || journalctl -k -n 25 --no-pager 2>/dev/null")[1], 1200)
    d["oom"] = sh("journalctl -k --since '7 days ago' 2>/dev/null | grep -ci 'out of memory'")[1].strip()
    d["boot_errors"] = txt(sh("journalctl -b -p err --no-pager 2>/dev/null | tail -20")[1], 1000)
    return d


def probe_cron():
    d = {}
    d["user_crontab"] = txt(sh("crontab -l 2>/dev/null")[1], 600)
    d["system_cron"] = txt(sh("ls -la /etc/cron.d /etc/cron.daily 2>/dev/null | head -25")[1], 700)
    d["timers"] = txt(sh("systemctl list-timers --no-pager --all 2>/dev/null | head -20")[1], 1200)
    d["rc_local"] = _read("/etc/rc.local", 300)
    return d


def probe_power():
    d = {}
    if HAS_PSUTIL:
        try:
            b = psutil.sensors_battery()
            if b:
                sl = b.secsleft
                try:
                    sl = int(sl)
                except Exception:
                    sl = str(sl).split(".")[-1]
                d["battery"] = {"percent": round(b.percent, 1),
                                "plugged": b.power_plugged,
                                "secsleft": sl}
        except Exception:
            pass
        try:
            d["temps"] = {k: [{"label": x.label, "current": x.current} for x in v]
                          for k, v in psutil.sensors_temperatures().items()}
        except Exception:
            d["temps"] = {}
    if not d.get("battery"):
        d["battery_sysfs"] = txt(sh("for b in /sys/class/power_supply/BAT*; do [ -e \"$b\" ] && "
                                    "echo \"$(basename $b): $(cat $b/status 2>/dev/null) $(cat $b/capacity 2>/dev/null)%\"; done")[1], 400)
    d["ac"] = txt(sh("for a in /sys/class/power_supply/A*; do [ -e \"$a\" ] && "
                     "echo \"$(basename $a): online=$(cat $a/online 2>/dev/null)\"; done")[1], 300)
    d["thermal_sysfs"] = txt(sh("for z in /sys/class/thermal/thermal_zone*; do "
                                "[ -e \"$z/temp\" ] && echo \"$(cat $z/type 2>/dev/null): $(cat $z/temp 2>/dev/null)\"; done")[1], 500)
    d["upower"] = txt(sh("upower -i $(upower -e 2>/dev/null | grep -m1 battery) 2>/dev/null | head -20")[1], 700)
    return d


def probe_cert():
    d = {"certificates": []}
    for path in ("/etc/serverManager/tls/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.exists(path):
            if path.endswith("cert.pem"):
                info = sh(f"openssl x509 -in {path} -noout -subject -issuer -dates -fingerprint -sha256 2>/dev/null")[1]
                d["certificates"].append({"path": path, "info": txt(info, 600)})
            else:
                d["system_ca_count"] = sh(f"grep -c 'BEGIN CERTIFICATE' {path} 2>/dev/null")[1].strip()
    return d


PROBES = {
    "system": probe_system,
    "hardware": probe_hardware,
    "network": probe_network,
    "storage": probe_storage,
    "service": probe_service,
    "package": probe_package,
    "security": probe_security,
    "logs": probe_logs,
    "cron": probe_cron,
    "power": probe_power,
    "cert": probe_cert,
}

INVENTORY_KEYS = ("system", "hardware", "network", "storage", "service",
                  "package", "security", "cron", "power", "cert")


def _diff(old, new, prefix="", out=None, limit=60):
    out = out if out is not None else []
    if len(out) >= limit:
        return out
    if isinstance(old, dict) and isinstance(new, dict):
        for k in sorted(set(old) | set(new)):
            if k not in old:
                out.append(f"+ {prefix}{k}")
            elif k not in new:
                out.append(f"- {prefix}{k}")
            else:
                _diff(old[k], new[k], f"{prefix}{k}.", out, limit)
    elif isinstance(old, list) and isinstance(new, list):
        if old != new:
            out.append(f"~ {prefix.rstrip('.')} (list {len(old)}→{len(new)})")
    elif old != new:
        out.append(f"~ {prefix.rstrip('.')}: {str(old)[:60]} → {str(new)[:60]}")
    return out


def build_inventory():
    inv = {"ts": now(), "host": sh("hostname")[1].strip()}
    errors = {}
    for key in INVENTORY_KEYS:
        try:
            inv[key] = PROBES[key]()
        except Exception as e:
            errors[key] = str(e)[:200]
    inv["errors"] = errors
    cur = INV_DIR / "current.json"
    prev = None
    if cur.exists():
        try:
            prev = json.loads(cur.read_text(encoding="utf-8"))
        except Exception:
            prev = None
    (INV_DIR / f"snapshot-{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(
        json.dumps(inv, ensure_ascii=False, indent=1), encoding="utf-8")
    cur.write_text(json.dumps(inv, ensure_ascii=False, indent=1), encoding="utf-8")
    diff = _diff(prev, inv) if prev else []
    try:
        sysd = inv.get("system", {})
        nets = inv.get("network", {}).get("interfaces", [])
        nic_lines = []
        for n in nets:
            if n.get("ifname") in ("lo",):
                continue
            ips = ", ".join(a.get("addr", "") for a in n.get("addresses", [])
                            if a.get("family") == "inet" and a.get("addr"))
            nic_lines.append(f"- {n.get('ifname')} ({n.get('state')}, "
                             f"{n.get('speed_mbps') or '?'}Mbps): {ips or '无 IPv4'}")
        stor = inv.get("storage", {}).get("mounts", [])
        svc = inv.get("service", {})
        md = [
            f"# MACHINE 档案（{inv['ts']}）",
            f"- 主机: {sysd.get('hostname')} / {sysd.get('os_release', {}).get('PRETTY_NAME')}",
            f"- 内核: {sysd.get('kernel')} / CPU: {sysd.get('cpu_count')} 核 / "
            f"负载: {' '.join(str(x) for x in (sysd.get('load') or []))}",
            f"- 内存: {sysd.get('memory', {}).get('MemTotal')} "
            f"(可用 {sysd.get('memory', {}).get('MemAvailable')})",
            f"- 运行进程: {sysd.get('processes')}",
            "",
            "## 网卡",
            *nic_lines,
            "",
            "## 存储",
            *[f"- {m['mount']} {m['fstype']} {m['used_gb']}/{m['size_gb']}GB ({m['use_pct']})"
              for m in stor[:6]],
            "",
            f"## 服务: 运行 {svc.get('running_count')} 个；失败 {svc.get('failed_count')} 个",
            "",
            "## 职责约定",
            "- 只读优先；变更前先备份、变更后必须验证并留证据。",
            "- 网络写/外传受监督者严格限制。",
        ]
        (BASE / "MACHINE.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    except Exception:
        pass
    return {"inventory": inv, "changed": diff}


def run(area: str = "system", detail: bool = False):
    areas = list(PROBES) + ["inventory", "all"]
    area = (area or "system").strip().lower()
    if area == "inventory":
        res = build_inventory()
        return {"area": "inventory", "ts": now(),
                "inventory_file": str(INV_DIR / "current.json"),
                "machine_file": str(BASE / "MACHINE.md"),
                "changed": res["changed"], "summary": _summary(res["inventory"])}
    if area == "all":
        data = {}
        for k in PROBES:
            try:
                data[k] = PROBES[k]()
            except Exception as e:
                data[k] = {"error": str(e)[:200]}
        path = PROBE_DIR / f"all-{time.strftime('%Y%m%d-%H%M%S')}.json"
        try:
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except Exception:
            path = None
        if detail:
            return {"area": "all", "ts": now(), "data": data, "saved": str(path) if path else None}
        brief = {}
        for k, v in data.items():
            if not isinstance(v, dict):
                continue
            small = {}
            for kk, vv in v.items():
                if isinstance(vv, (int, float, bool)) or (isinstance(vv, str) and len(vv) <= 120):
                    small[kk] = vv
                if len(small) >= 3:
                    break
            brief[k] = small
        return {"area": "all", "ts": now(), "brief": brief,
                "note": "摘要模式；完整数据用 detail=true 或读 saved 文件",
                "saved": str(path) if path else None}
    if area not in PROBES:
        return {"error": f"未知区域：{area}", "available": areas}
    data = PROBES[area]()
    path = PROBE_DIR / f"{area}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    try:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        path = None
    return {"area": area, "ts": now(), "data": data,
            "saved": str(path) if path else None}


def _summary(inv):
    sysd = inv.get("system", {})
    nets = [n for n in inv.get("network", {}).get("interfaces", []) if n.get("ifname") != "lo"]
    stor = inv.get("storage", {}).get("mounts", [])
    return {
        "host": sysd.get("hostname"), "kernel": sysd.get("kernel"),
        "cpu_cores": sysd.get("cpu_count"), "load": sysd.get("load"),
        "nics": [{"ifname": n.get("ifname"), "state": n.get("state"),
                  "speed_mbps": n.get("speed_mbps"),
                  "addrs": [a.get("addr") for a in n.get("addresses", [])
                            if a.get("family") == "inet"]} for n in nets],
        "mounts": [{"mount": m["mount"], "use_pct": m["use_pct"], "used_gb": m["used_gb"]}
                   for m in stor[:6]],
        "failed_units": inv.get("service", {}).get("failed_units", []),
        "running_services": inv.get("service", {}).get("running_count"),
    }
