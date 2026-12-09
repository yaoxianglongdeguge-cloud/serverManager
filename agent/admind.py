#!/usr/bin/env python3
"""sm-admind —— 受控提权助手（root，unix socket）

给"完全权限模式"的管家提供需要外网下载的操作（主要是 apt）。
本进程以 root 运行、拥有外网；但只接受白名单动作，参数严格校验，全部写审计。

协议：AF_UNIX /run/sm-admind.sock，一行 JSON 请求 → 一行 JSON 响应
  {"action":"apt_install","packages":["jq"]}
  {"action":"apt_update"} / {"action":"apt_remove","packages":[...]}
  {"action":"apt_upgrade"} / {"action":"apt_list","packages":[...]}
"""
import json
import os
import re
import socket
import subprocess
import threading
import time

SOCK = os.environ.get("SM_ADMIND_SOCK", "/run/sm-admind.sock")
LOG = os.environ.get("SM_ADMIND_LOG", "/var/log/sm-admind.jsonl")
ALLOWED = {"apt_update", "apt_install", "apt_remove", "apt_upgrade", "apt_list"}
PKG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9+.:-]*$")
MAX_OUT = 20000
LOCK = threading.Lock()


def log(obj):
    obj.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%S"))
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")
    except Exception:
        pass


def run(cmd, timeout=900):
    env = dict(os.environ)
    env["DEBIAN_FRONTEND"] = "noninteractive"
    env["LANG"] = "C.UTF-8"
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    out = (p.stdout or "")[-MAX_OUT:]
    err = (p.stderr or "")[-MAX_OUT:]
    return {"exit_code": p.returncode, "stdout": out, "stderr": err}


def valid_packages(pkgs):
    if not isinstance(pkgs, list) or not pkgs:
        return None, "packages 必须是非空数组"
    if len(pkgs) > 20:
        return None, "一次最多 20 个包"
    clean = []
    for p in pkgs:
        if not isinstance(p, str) or not PKG_RE.match(p):
            return None, f"非法包名：{p!r}"
        clean.append(p)
    return clean, None


def handle(req):
    action = req.get("action")
    if action not in ALLOWED:
        return {"error": f"不支持的动作：{action}"}
    if action == "apt_update":
        cmd = ["apt-get", "update", "-y"]
    elif action == "apt_upgrade":
        cmd = ["apt-get", "upgrade", "-y"]
    elif action in ("apt_install", "apt_remove", "apt_list"):
        pkgs, err = valid_packages(req.get("packages"))
        if err:
            return {"error": err}
        if action == "apt_install":
            cmd = ["apt-get", "install", "-y", "--no-install-recommends"] + pkgs
        elif action == "apt_remove":
            cmd = ["apt-get", "remove", "-y"] + pkgs
        else:
            cmd = ["apt-cache", "policy"] + pkgs
    else:
        return {"error": "unsupported"}
    started = time.time()
    res = run(cmd)
    res["action"] = action
    res["elapsed_sec"] = round(time.time() - started, 2)
    log({"kind": "exec", "action": action, "cmd": cmd, "exit_code": res["exit_code"],
         "elapsed_sec": res["elapsed_sec"]})
    return res


def client_thread(conn):
    try:
        buf = b""
        while b"\n" not in buf:
            chunk = conn.recv(65536)
            if not chunk:
                return
            buf += chunk
        req = json.loads(buf.decode("utf-8", "replace").strip() or "{}")
        if not isinstance(req, dict):
            resp = {"error": "invalid request"}
        else:
            with LOCK:
                resp = handle(req)
    except Exception as e:
        resp = {"error": f"admind error: {e}"}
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
    os.chmod(SOCK, 0o660)
    try:
        os.chown(SOCK, 0, 1000)  # root:sm（sm 组 gid 可能在 1000 附近，失败不影响 root 使用）
    except Exception:
        try:
            import grp
            gid = grp.getgrnam("sm").gr_gid
            os.chown(SOCK, 0, gid)
        except Exception:
            pass
    srv.listen(8)
    log({"kind": "start", "sock": SOCK, "allowed": sorted(ALLOWED)})
    while True:
        try:
            conn, _ = srv.accept()
            threading.Thread(target=client_thread, args=(conn,), daemon=True).start()
        except Exception as e:
            log({"kind": "accept_error", "error": str(e)})


if __name__ == "__main__":
    main()
