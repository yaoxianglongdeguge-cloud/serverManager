# -*- coding: utf-8 -*-
"""人工审批：标准模式遇到需 root 的操作时，写审批请求并等待用户决定。

安全：请求文件由管家写；决定文件 .dec 由 console(smweb) 写，执行器(root)校验
.dec 属主必须是 smweb，管家无法自批。
"""
import json, os, time, uuid
from pathlib import Path
BASE = Path(os.environ.get("SM_APPROVALS_DIR", "/srv/agentbox/approvals"))
DECIDER = os.environ.get("SM_APPROVER_USER", "smweb")


def _close(req, status, extra=None):
    """把请求文件的状态从 pending 收尾为 expired/denied/approved。

    只改 status 字段（保留其余内容），失败静默——收尾失败不能影响主流程。
    这样 console 的 /api/approvals 不会再把这条件已结束的审批当 pending 展示。
    """
    try:
        d = json.loads(req.read_text(encoding="utf-8"))
    except Exception:
        return
    if d.get("status") != "pending":
        return
    d["status"] = status
    d["closed_ts"] = time.time()
    if extra:
        d.update(extra)
    try:
        tmp = req.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, req)
    except Exception:
        pass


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
                _close(req, "denied", {"close_reason": d.get("reason") or "用户拒绝"})
                return {"approved": False, "reason": d.get("reason") or "用户拒绝"}
            if d.get("decision") == "allow":
                _close(req, "approved")
                for _ in range(5):
                    if res.exists():
                        try: r = json.loads(res.read_text(encoding="utf-8"))
                        except Exception: r = {}
                        r["approved"] = True
                        return r
                    time.sleep(1)
                return {"approved": True, "result": {"exit_code": 0, "output": "已批准，执行器处理中"}}
        time.sleep(1)
    _close(req, "expired", {"close_reason": f"用户 {timeout}s 内未审批"})
    try:
        req.write_text(json.dumps({**json.loads(req.read_text(encoding="utf-8")), "status": "timeout"}, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return {"approved": False, "reason": f"用户 {timeout}s 内未审批"}
