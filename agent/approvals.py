# -*- coding: utf-8 -*-
"""人工审批：标准模式遇到需 root 的操作时，写审批请求并等待用户决定。

安全：请求文件由管家写；决定文件 .dec 由 console(smweb) 写，执行器(root)校验
.dec 属主必须是 smweb，管家无法自批。
"""
import json, os, time, uuid
from pathlib import Path
BASE = Path(os.environ.get("SM_APPROVALS_DIR", "/srv/agentbox/approvals"))
DECIDER = os.environ.get("SM_APPROVER_USER", "smweb")

def request(kind, payload, reason, task_id, timeout=None):
    BASE.mkdir(parents=True, exist_ok=True)
    timeout = timeout or int(os.environ.get("SM_APPROVAL_TIMEOUT", "600"))
    aid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    req = BASE / f"{aid}.json"; dec = BASE / f"{aid}.dec"; res = BASE / f"{aid}.res"
    req.write_text(json.dumps({"id": aid, "ts": time.time(), "task_id": task_id,
                               "kind": kind, "payload": payload, "reason": reason,
                               "status": "pending"}, ensure_ascii=False), encoding="utf-8")
    end = time.time() + timeout
    while time.time() < end:
        if dec.exists():
            try: d = json.loads(dec.read_text(encoding="utf-8"))
            except Exception: d = {}
            if d.get("decision") == "deny":
                return {"approved": False, "reason": d.get("reason") or "用户拒绝"}
            if d.get("decision") == "allow":
                for _ in range(5):
                    if res.exists():
                        try: r = json.loads(res.read_text(encoding="utf-8"))
                        except Exception: r = {}
                        r["approved"] = True
                        return r
                    time.sleep(1)
                return {"approved": True, "result": {"exit_code": 0, "output": "已批准，执行器处理中"}}
        time.sleep(1)
    return {"approved": False, "reason": f"用户 {timeout}s 内未审批"}
