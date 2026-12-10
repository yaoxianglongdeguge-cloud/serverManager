#!/usr/bin/env python3
"""修复后回归：读工具放开 / 规划触发 / mutated 误判 / probe 修复"""
import json
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, "/srv/serverManager/agent")
INBOX, OUTBOX, AUDIT = Path("/srv/agentbox/inbox"), Path("/srv/agentbox/outbox"), Path("/srv/agentbox/audit")


def submit(task, mode="standard", reasoning="fast"):
    tid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    (INBOX / f"{tid}.json").write_text(json.dumps(
        {"id": tid, "task": task, "mode": mode, "reasoning": reasoning}, ensure_ascii=False),
        encoding="utf-8")
    return tid


def wait(tid, timeout=240):
    end = time.time() + timeout
    while time.time() < end:
        p = OUTBOX / f"{tid}.json"
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
        time.sleep(0.5)
    return None


def audit_stats(tid):
    kinds = {}
    try:
        for line in (AUDIT / f"{tid}.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                k = json.loads(line).get("kind")
            except Exception:
                continue
            kinds[k] = kinds.get(k, 0) + 1
    except Exception:
        pass
    return kinds


def case(name, task, reasoning="fast", expect=None, forbid=None, check=None):
    tid = submit(task, "standard", reasoning)
    t0 = time.time()
    res = wait(tid)
    out = (res or {}).get("result") or (res or {}).get("error") or ""
    st = audit_stats(tid)
    ok = (res or {}).get("status") == "done"
    if expect and not any(e in out for e in expect):
        ok = False
    if forbid and any(f in out for f in forbid):
        ok = False
    if check:
        ok = ok and check(res, st, out)
    print(f"[{'PASS' if ok else 'FAIL'}] {name} | steps={(res or {}).get('steps')} "
          f"cost={(res or {}).get('cost_cny')} verify_nudge={st.get('verify_nudge', 0)} "
          f"plan={len((res or {}).get('plan') or [])} secs={round(time.time()-t0,1)}")
    if not ok:
        print("   结果:", out[:200].replace("\n", " "))
    return res


print("=== 回归 1：读工具放开系统路径 ===", flush=True)
case("read /etc/os-release 行号", "用 read 工具读取 /etc/os-release 前 6 行，报告行号和 PRETTY_NAME",
     expect=["1|", "PRETTY_NAME"])
case("grep 系统目录", "用 grep 工具在 /srv/serverManager/agent 搜索 supervisor_review，报告文件名",
     expect=["butler.py"])
case("glob 系统目录", "用 glob 工具找 /srv/serverManager 下所有 *.md 文件并列出", expect=[".md"])

print("\n=== 回归 2：规划触发 ===", flush=True)
r = case("多域任务触发规划", "检查磁盘和网络，给我一份隐患清单，每项要有验证证据",
         reasoning="standard", expect=["证据"],
         check=lambda res, st, out: bool(res.get("plan")))

print("\n=== 回归 3：mutated 误判（for 循环只读） ===", flush=True)
res = case("只读循环不该触发自检",
           "用 shell 循环读取 enp3s0 和 wlp5s0 的 speed/duplex/operstate 并汇总成表",
           expect=["1000", "enp3s0"], check=lambda r, st, out: st.get("verify_nudge", 0) == 0)

print("\n=== 回归 4：probe 修复 ===", flush=True)
import probe
hw = probe.run("hardware")["data"]
cpu_ok = bool(hw.get("cpu") or hw.get("cpu_text"))
print(f"[{'PASS' if cpu_ok else 'FAIL'}] probe.hardware CPU | cpu={str(hw.get('cpu'))[:100]}")
allr = probe.run("all")
size = len(json.dumps(allr, ensure_ascii=False))
print(f"[{'PASS' if size < 12000 else 'FAIL'}] probe(all) 摘要大小 | {size//1024}KB saved={allr.get('saved')}")
svc = probe.run("service")["data"]
print(f"[{'PASS' if 'failed_units' in svc else 'FAIL'}] probe.service 失败单元 | "
      f"failed_count={svc.get('failed_count')} units={svc.get('failed_units')}")
