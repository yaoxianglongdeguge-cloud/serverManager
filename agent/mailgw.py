#!/usr/bin/env python3
"""serverManager 邮件通道网关（运行用户 smgw）

职责：把 QQ 邮箱变成管家的远程任务通道。
- 用 IMAP 轮询收件箱，只处理「未读 + 发件人在白名单 + 主题以 [SM] 开头 + 未处理过」的邮件；
- 按 UID 增量处理：每封新邮件只取一次，不会重复拉取；无关邮件保持未读、不被标记；
- 把邮件内容写成本地任务投递到 /srv/agentbox/inbox；
- 等管家结果出来后用 SMTP 回信（Re: 原主题，带 X-SM-Gateway 头防回环）。

安全：
- 授权码由 systemd 从 /etc/serverManager/mail.env(600 root) 注入本进程；
- 发件人白名单（SM_MAIL_ALLOWED）默认只允许自己；
- 忽略带 X-SM-Gateway / Auto-Submitted 头、或以 Re: 开头的邮件（防自动回信环路）；
- 只有真正被当成任务执行的邮件才会被标记为已读。
"""
import email
import email.header
import email.policy
import email.utils
import hashlib
import imaplib
import json
import os
import random
import re
import smtplib
import ssl
import sys
import time
import traceback
from email.mime.text import MIMEText
from pathlib import Path

ADDR = os.environ.get("SM_MAIL_ADDR", "")
AUTHCODE = os.environ.get("SM_MAIL_AUTHCODE", "")
IMAP_HOST = os.environ.get("SM_MAIL_IMAP_HOST", "imap.qq.com")
IMAP_PORT = int(os.environ.get("SM_MAIL_IMAP_PORT", "993"))
SMTP_HOST = os.environ.get("SM_MAIL_SMTP_HOST", "smtp.qq.com")
SMTP_PORT = int(os.environ.get("SM_MAIL_SMTP_PORT", "465"))
TAG = os.environ.get("SM_MAIL_TAG", "[SM]")
# 兼容全角/中文括号与大小写：[SM] ［SM］ 【SM】 [sm]
TAG_RE = re.compile(r"^\s*[\[［【]\s*SM\s*[\]］】]\s*", re.IGNORECASE)
ALLOWED = {a.strip().lower() for a in os.environ.get("SM_MAIL_ALLOWED", ADDR).split(",") if a.strip()}
POLL_SEC = int(os.environ.get("SM_MAIL_POLL_SEC", "10"))
TASK_TIMEOUT = int(os.environ.get("SM_MAIL_TASK_TIMEOUT", "600"))
ROOT = Path(os.environ.get("SM_ROOT", "/srv/agentbox"))
INBOX = ROOT / "inbox"
OUTBOX = ROOT / "outbox"
STATE_FILE = Path(os.environ.get("SM_GW_STATE", "/var/lib/smgw/state.json"))
MAX_REPLY = 60000
MAX_TASK = 12000


def log(obj):
    if isinstance(obj, str):
        obj = {"msg": obj}
    obj.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%S"))
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def decode_subject(value):
    if not value:
        return ""
    try:
        return str(email.header.make_header(email.header.decode_header(value)))
    except Exception:
        return str(value)


def extract_body(msg):
    text = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(
                    part.get("Content-Disposition") or ""):
                try:
                    text = part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8", "replace")
                    break
                except Exception:
                    continue
    else:
        try:
            text = msg.get_payload(decode=True).decode(
                msg.get_content_charset() or "utf-8", "replace")
        except Exception:
            text = ""
    lines = []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith(">"):
            break
        if s in ("-- ", "--", "----"):
            break
        lines.append(line)
    return "\n".join(lines).strip()[:MAX_TASK]


def load_state():
    try:
        st = json.loads(STATE_FILE.read_text())
    except Exception:
        st = {}
    st.setdefault("processed", [])
    return st


def save_state(st):
    st["processed"] = st.get("processed", [])[-500:]
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(st, ensure_ascii=False))
    except Exception as e:
        log({"kind": "state_error", "error": str(e)})


def submit_task(task_text: str) -> str:
    task_id = "mail-" + time.strftime("%Y%m%d-%H%M%S") + "-" + "%06x" % random.getrandbits(24)
    INBOX.mkdir(parents=True, exist_ok=True)
    (INBOX / f"{task_id}.json").write_text(
        json.dumps({"id": task_id, "task": task_text, "source": "mail"}, ensure_ascii=False),
        encoding="utf-8")
    return task_id


def wait_result(task_id: str):
    deadline = time.time() + TASK_TIMEOUT
    path = OUTBOX / f"{task_id}.json"
    while time.time() < deadline:
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                time.sleep(0.5)
                continue
        time.sleep(1)
    return None


def send_reply(conn, to_addr, subject, body, in_reply_to=None):
    """优先用 IMAP APPEND 直接写入收件箱（绕开 SMTP 投递延迟），失败回退 SMTP。"""
    msg = MIMEText(body, "plain", "utf-8")
    msg["From"] = ADDR
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg["X-SM-Gateway"] = "1"
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    raw = msg.as_bytes(policy=email.policy.SMTP)
    try:
        typ, data = conn.append("INBOX", None,
                                imaplib.Time2Internaldate(time.time()), raw)
        if typ == "OK":
            log({"kind": "reply_appended", "to": to_addr, "subject": subject,
                 "bytes": len(raw)})
            return
        log({"kind": "append_failed", "detail": str(data)[:200]})
    except Exception as e:
        log({"kind": "append_error", "error": str(e)})
    try:
        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=30, context=ctx) as s:
            s.login(ADDR, AUTHCODE)
            s.send_message(msg)
        log({"kind": "reply_sent_smtp", "to": to_addr, "subject": subject,
             "bytes": len(body)})
    except Exception as e:
        log({"kind": "reply_smtp_error", "error": str(e)})


def format_reply(result):
    status = result.get("status")
    if status == "done":
        body = (result.get("result") or "(空)").strip()
    else:
        body = "任务未成功完成。\n" + str(result.get("error") or result.get("result") or "")
    text = f"状态: {status} | 耗时: {result.get('elapsed_sec')}s | 步数: {result.get('steps')}\n\n{body}"
    if len(text) > MAX_REPLY:
        text = text[:MAX_REPLY] + "\n...[结果过长，已截断]"
    return text


def handle_one(conn, msg, state) -> bool:
    """返回 True 表示这是任务邮件（应标记已读）；False 表示跳过且保持未读。"""
    msgid = (msg.get("Message-ID") or "").strip()
    subject = decode_subject(msg.get("Subject"))
    from_addr = email.utils.parseaddr(msg.get("From") or "")[1].lower()

    if msg.get("X-SM-Gateway") or msg.get("Auto-Submitted"):
        log({"kind": "skip", "reason": "auto_generated", "subject": subject[:60]})
        return False
    subj_low = subject.strip().lower()
    if (subj_low.startswith("re:")
            or subject.strip().startswith("回复:")
            or subject.strip().startswith("回复：")):
        log({"kind": "skip", "reason": "reply_subject", "subject": subject[:60]})
        return False
    m = TAG_RE.match(subject or "")
    if not m:
        log({"kind": "skip", "reason": "no_tag", "subject": subject[:60], "from": from_addr})
        return False
    if from_addr not in ALLOWED:
        log({"kind": "denied", "reason": "sender_not_allowed", "from": from_addr})
        return False

    task = subject[m.end():].strip()
    body = extract_body(msg)
    if body:
        task = (task + "\n\n" + body).strip()
    if not task:
        log({"kind": "skip", "reason": "empty_task"})
        return False

    log({"kind": "task_received", "from": from_addr, "subject": subject, "chars": len(task)})
    task_id = submit_task(task)
    result = wait_result(task_id)
    if result is None:
        reply = f"任务已提交（{task_id}），但 {TASK_TIMEOUT}s 内未完成，请稍后再发邮件查询。"
    else:
        reply = format_reply(result)
    try:
        send_reply(conn, from_addr, "Re: " + subject, reply, in_reply_to=msgid)
    except Exception as e:
        log({"kind": "reply_error", "error": str(e), "task_id": task_id})
    if msgid:
        state["processed"].append(msgid)
        save_state(state)
    return True


def fetch_uid_rfc822(conn, uid):
    typ, data = conn.uid("FETCH", str(uid), "(RFC822)")
    if typ != "OK" or not data or not data[0]:
        return None
    return email.message_from_bytes(data[0][1])


def main():
    if not ADDR or not AUTHCODE:
        print("FATAL: 缺少 SM_MAIL_ADDR / SM_MAIL_AUTHCODE（/etc/serverManager/mail.env）", flush=True)
        sys.exit(2)
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    state = load_state()
    first_run = "last_uid" not in state
    log({"kind": "start", "addr": ADDR, "tag": TAG, "allowed": sorted(ALLOWED),
         "poll_sec": POLL_SEC, "first_run": first_run, "processed_before": len(state["processed"])})
    while True:
        conn = None
        try:
            conn = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=30)
            conn.login(ADDR, AUTHCODE)
            conn.select("INBOX")
            if first_run:
                log({"kind": "init", "last_uid": int(state.get("last_uid", 0))})
                first_run = False
            last_uid = int(state.get("last_uid", 0))
            # 按 UID 增量扫描“所有新邮件”（不依赖 UNSEEN：客户端可能先把它标记成已读）
            typ, data = conn.uid("SEARCH", "UID", f"{last_uid + 1}:*")
            uids = [int(u) for u in (data[0].split() if data and data[0] else [])]
            uids = [u for u in uids if u > last_uid]
            for uid in uids:
                msg = fetch_uid_rfc822(conn, uid)
                if msg is None:
                    continue
                try:
                    is_task = handle_one(conn, msg, state)
                except Exception:
                    log({"kind": "handle_error", "uid": uid,
                         "trace": traceback.format_exc()[-1200:]})
                    is_task = False
                if is_task:
                    try:
                        conn.uid("STORE", str(uid), "+FLAGS", "\\Seen")
                    except Exception:
                        pass
                state["last_uid"] = max(int(state.get("last_uid", 0)), uid)
                save_state(state)
            conn.logout()
        except Exception as e:
            log({"kind": "imap_error", "error": str(e)})
            try:
                if conn:
                    conn.logout()
            except Exception:
                pass
            time.sleep(min(60, POLL_SEC * 2))
            continue
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    main()
