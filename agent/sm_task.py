#!/usr/bin/env python3
"""向本地管家提交任务并等待结果。

用法（以 mryao 身份运行，需在 sm 组）：
    python3 /srv/serverManager/agent/sm_task.py "查看磁盘使用率最高的目录并总结"
    python3 /srv/serverManager/agent/sm_task.py "任务..." --timeout=600
"""
import json
import os
import sys
import time
import uuid
from pathlib import Path

BASE = Path(os.environ.get("SM_ROOT", "/srv/agentbox"))
INBOX = BASE / "inbox"
OUTBOX = BASE / "outbox"


def main():
    timeout = 300
    words = []
    for a in sys.argv[1:]:
        if a.startswith("--timeout="):
            timeout = int(a.split("=", 1)[1])
        elif a in ("-h", "--help"):
            print(__doc__)
            return 0
        else:
            words.append(a)
    if not words:
        print("用法: sm_task.py \"任务描述\" [--timeout=300]")
        return 2
    task = " ".join(words)
    task_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    INBOX.mkdir(parents=True, exist_ok=True)
    (INBOX / f"{task_id}.json").write_text(
        json.dumps({"id": task_id, "task": task}, ensure_ascii=False), encoding="utf-8")
    print(f"[已提交] {task_id}\n[等待中] 管家执行...", flush=True)

    deadline = time.time() + timeout
    while time.time() < deadline:
        r = OUTBOX / f"{task_id}.json"
        if r.exists():
            d = json.loads(r.read_text(encoding="utf-8"))
            ok = d.get("status") == "done"
            print(f"\n[{d.get('status')}] 耗时 {d.get('elapsed_sec')}s 步数 {d.get('steps')}")
            print(d.get("result") or d.get("error") or "(空)")
            return 0 if ok else 1
        time.sleep(0.5)
    print(f"\n[超时] {timeout}s 内未完成，任务 {task_id} 可能仍在执行")
    return 3


if __name__ == "__main__":
    sys.exit(main())
