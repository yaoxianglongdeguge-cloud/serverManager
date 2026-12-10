# -*- coding: utf-8 -*-
"""磁盘报告工具：disk_report（只读，df/du//proc）。"""
import subprocess
from datetime import datetime

from core.config import *  # noqa: F401,F403

def _run_ro(cmd, timeout: int = 60):
    """只读执行外部命令（不使用 sudo），返回 (exit_code, stdout, stderr)。"""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           env={"PATH": "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
                                "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"})
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", f"命令不存在：{cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"命令超时（>{timeout}s）：{' '.join(cmd)}"
    except Exception as e:  # noqa: BLE001
        return 1, "", f"执行失败：{e}"


def _human(n):
    """字节数转人类可读。"""
    try:
        n = float(n)
    except (TypeError, ValueError):
        return str(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if abs(n) < 1024.0 or unit == "PiB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{int(n)}B"
        n /= 1024.0
    return f"{n:.1f}PiB"


def _mounts():
    """解析 /proc/self/mounts，返回真实块设备挂载点列表（去重、过滤伪文件系统）。"""
    skip_fs = {"proc", "sysfs", "devtmpfs", "devpts", "tmpfs", "cgroup", "cgroup2",
               "securityfs", "pstore", "bpf", "debugfs", "tracefs", "configfs",
               "fusectl", "mqueue", "hugetlbfs", "autofs", "binfmt_misc", "ramfs",
               "efivarfs", "nsfs", "overlay", "squashfs", "rpc_pipefs", "fuse.lxcfs"}
    out, seen = [], set()
    try:
        with open("/proc/self/mounts", "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 3:
                    continue
                dev, mnt, fstype = parts[0], parts[1], parts[2]
                if fstype in skip_fs:
                    continue
                if not dev.startswith("/dev/"):
                    continue
                if mnt in seen:
                    continue
                seen.add(mnt)
                out.append({"device": dev, "mount": mnt, "fstype": fstype})
    except Exception as e:  # noqa: BLE001
        return [], f"读取 /proc/self/mounts 失败：{e}"
    return out, None


def tool_disk_report(top_n: int = 5):
    """只读磁盘报告：各挂载点容量/已用/可用/使用率、根分区 inode 使用率、根分区 Top N 目录。

    全部通过只读命令（df / du）与 /proc 读取完成，不使用 sudo，不修改任何文件。
    """
    try:
        top_n = max(1, min(int(top_n or 5), 20))
    except (TypeError, ValueError):
        top_n = 5

    report = {"generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
              "mode": SM_MODE, "readonly": True}

    # 1) 各挂载点容量（df -PT 只读）
    mounts, merr = _mounts()
    if merr:
        report["mounts_error"] = merr
    rc, out, err = _run_ro(["df", "-PT", "-B1"])
    df_map = {}
    if rc == 0:
        for line in out.splitlines()[1:]:
            cols = line.split()
            if len(cols) < 7:
                continue
            dev, fstype, size, used, avail, pct, mnt = cols[0], cols[1], cols[2], cols[3], cols[4], cols[5], cols[6]
            df_map[mnt] = {"device": dev, "fstype": fstype,
                           "size_bytes": int(size), "used_bytes": int(used),
                           "avail_bytes": int(avail), "use_percent": pct}
    else:
        report["df_error"] = (err or out).strip()[:500]

    mount_list = []
    for m in mounts:
        info = df_map.get(m["mount"])
        if not info:
            continue
        mount_list.append({
            "mount": m["mount"], "device": info["device"], "fstype": info["fstype"],
            "size": _human(info["size_bytes"]), "size_bytes": info["size_bytes"],
            "used": _human(info["used_bytes"]), "used_bytes": info["used_bytes"],
            "avail": _human(info["avail_bytes"]), "avail_bytes": info["avail_bytes"],
            "use_percent": info["use_percent"],
        })
    mount_list.sort(key=lambda x: x["size_bytes"], reverse=True)
    report["mounts"] = mount_list

    # 2) 根分区 inode 使用率（df -i 只读）
    rc, out, err = _run_ro(["df", "-iP", "/"])
    if rc == 0 and len(out.splitlines()) >= 2:
        cols = out.splitlines()[1].split()
        if len(cols) >= 6:
            report["root_inode"] = {
                "mount": cols[5], "inodes_total": int(cols[1]),
                "inodes_used": int(cols[2]), "inodes_free": int(cols[3]),
                "use_percent": cols[4],
            }
    else:
        report["root_inode_error"] = (err or out).strip()[:300]

    # 3) 根分区占用 Top N 目录（du -x 只读，限制在根文件系统内）
    rc, out, err = _run_ro(["du", "-x", "-B1", "--max-depth=1", "/"], timeout=120)
    top_dirs = []
    # du 遇到无权限目录会返回非 0，但仍有部分输出，保留可用结果
    if out.strip():
        for line in out.splitlines():
            cols = line.split("\t", 1)
            if len(cols) != 2:
                cols = line.split(None, 1)
            if len(cols) != 2:
                continue
            try:
                size = int(cols[0])
            except ValueError:
                continue
            path = cols[1].strip()
            if path == "/":
                continue
            top_dirs.append({"path": path, "size_bytes": size, "size": _human(size)})
        top_dirs.sort(key=lambda x: x["size_bytes"], reverse=True)
        report["root_top_dirs"] = top_dirs[:top_n]
        report["root_total_bytes"] = next(
            (int(l.split("\t", 1)[0]) for l in out.splitlines()
             if l.endswith("\t/") or l.strip().endswith(" /")), None)
        if report["root_total_bytes"] is not None:
            report["root_total"] = _human(report["root_total_bytes"])
    else:
        report["root_top_dirs_error"] = (err or out).strip()[:300]
        report["root_top_dirs"] = []

    # 4) 简要告警（只读判断，便于上层直接使用）
    warns = []
    for m in mount_list:
        try:
            pct = int(m["use_percent"].rstrip("%"))
        except ValueError:
            continue
        if pct >= 90:
            warns.append(f"挂载点 {m['mount']} 使用率 {m['use_percent']}（>=90%）")
        elif pct >= 80:
            warns.append(f"挂载点 {m['mount']} 使用率 {m['use_percent']}（>=80%）")
    ri = report.get("root_inode") or {}
    try:
        if int(str(ri.get("use_percent", "0")).rstrip("%")) >= 80:
            warns.append(f"根分区 inode 使用率 {ri['use_percent']}（>=80%）")
    except ValueError:
        pass
    report["warnings"] = warns
    return report
