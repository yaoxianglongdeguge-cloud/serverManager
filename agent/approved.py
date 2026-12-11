#!/usr/bin/env python3
"""sm-approved：root 审批执行器。只执行「用户批准」的请求。

校验：.dec 文件属主必须是 smweb（console 用户），管家无法伪造批准。
支持 kind=shell（带 cwd/timeout）；结果写 .res；全部记日志。
"""
import json, os, pwd, subprocess, time
from pathlib import Path
BASE = Path(os.environ.get("SM_APPROVALS_DIR", "/srv/agentbox/approvals"))
DECIDER_UID = pwd.getpwnam(os.environ.get("SM_APPROVER_USER", "smweb")).pw_uid
LOG = "/var/log/sm-approved.log"
SHELL_TIMEOUT = 180

def log(m):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%F %T')} {m}\n")
    except Exception: pass

def handle(p):
    rid = p.stem
    dec = BASE / f"{rid}.dec"
    if not dec.exists(): return
    try:
        if dec.stat().st_uid != DECIDER_UID: return
        d = json.loads(dec.read_text(encoding="utf-8"))
    except Exception: return
    try: req = json.loads(p.read_text(encoding="utf-8"))
    except Exception: return
    if d.get("decision") != "allow":
        p.write_text(json.dumps({**req, "status": "denied"}, ensure_ascii=False), encoding="utf-8")
        return
    payload = req.get("payload") or {}
    kind = req.get("kind")
    out = {}
    if kind == "shell":
        cmd = str(payload.get("command") or "")
        cwd = str(payload.get("cwd") or "/srv/agentbox/work")
        if os.path.isdir(cwd) is False: cwd = "/tmp"
        try:
            r = subprocess.run(["/bin/bash", "-lc", cmd], cwd=cwd, capture_output=True,
                               text=True, timeout=min(int(payload.get("timeout") or SHELL_TIMEOUT), 600),
                               env={"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                                    "HOME": "/root", "LANG": "C.UTF-8"})
            o = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")
            out = {"exit_code": r.returncode, "output": o[:12000]}
        except subprocess.TimeoutExpired:
            out = {"exit_code": 124, "output": "审批命令超时"}
        except Exception as e:
            out = {"exit_code": 1, "output": f"执行失败：{e}"}
    else:
        out = {"error": f"未知审批类型 {kind}"}
    (BASE / f"{rid}.res").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    os.chmod(BASE / f"{rid}.res", 0o664)
    p.write_text(json.dumps({**req, "status": "executed"}, ensure_ascii=False), encoding="utf-8")
    log(f"EXEC {rid} kind={kind} rc={out.get('exit_code')}")

def main():
    log("sm-approved started")
    print("[approved] watching", BASE, flush=True)
    while True:
        try:
            for p in sorted(BASE.glob("*.json")):
                if (BASE / f"{p.stem}.res").exists(): continue
                if (BASE / f"{p.stem}.dec").exists(): handle(p)
        except Exception as e:
            log(f"error {e}")
        time.sleep(1)

if __name__ == "__main__":
    main()
