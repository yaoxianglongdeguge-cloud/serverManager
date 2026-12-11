#!/usr/bin/env python3
"""sm-maild：特权发信助手（root，unix socket /run/sm-mail.sock）。

沙箱内的管家通过 socket 传 {to,subject,body,attachments:[{name,b64}]}，
由本进程读 /etc/serverManager/mail.env 并发 SMTP（收件人限制在白名单）。
这样密钥不进沙箱、附件由调用方读取后传内容。
"""
import base64, json, os, socket, threading, ssl, smtplib, time
from email.message import EmailMessage
from pathlib import Path

SOCK = os.environ.get("SM_MAILD_SOCK", "/run/sm-mail.sock")
ENVF = os.environ.get("SM_MAIL_ENV", "/etc/serverManager/mail.env")
LOG = "/var/log/sm-maild.log"
MAX_TOTAL = 20 * 1024 * 1024


def env():
    d = {}
    for line in Path(ENVF).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1); d[k.strip()] = v.strip()
    return d


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%F %T')} {msg}\n")
    except Exception:
        pass


def send(req):
    cfg = env()
    addr = cfg.get("SM_MAIL_ADDR", ""); auth = cfg.get("SM_MAIL_AUTHCODE", "")
    host = cfg.get("SM_MAIL_SMTP_HOST", "smtp.qq.com"); port = int(cfg.get("SM_MAIL_SMTP_PORT", "465") or 465)
    allowed = {a.strip().lower() for a in cfg.get("SM_MAIL_ALLOWED", addr).split(",") if a.strip()}
    to = str(req.get("to") or addr).strip().lower()
    if not addr or not auth:
        return {"error": "maild 缺少邮件配置"}
    if to not in allowed:
        return {"error": f"收件人不在白名单：{to}"}
    msg = EmailMessage()
    msg["From"] = addr; msg["To"] = to
    msg["Subject"] = str(req.get("subject") or "serverManager 通知")[:200]
    msg.set_content(str(req.get("body") or "（无正文）"))
    total = 0; names = []
    for a in req.get("attachments") or []:
        if not isinstance(a, dict) or not a.get("b64"):
            continue
        data = base64.b64decode(a["b64"])
        total += len(data)
        if total > MAX_TOTAL:
            return {"error": "附件总大小超过 20MB"}
        msg.add_attachment(data, maintype="application", subtype="octet-stream",
                           filename=str(a.get("name") or "attachment.bin")[:120])
        names.append(str(a.get("name") or "attachment.bin")[:120])
    with smtplib.SMTP_SSL(host, port, timeout=60, context=ssl.create_default_context()) as s:
        s.login(addr, auth); s.send_message(msg)
    log(f"SENT to={to} subject={msg['Subject']} files={names}")
    return {"ok": True, "to": to, "subject": msg["Subject"], "attachments": names, "size": total}


def handle(conn):
    try:
        buf = b""
        while b"\n" not in buf:
            c = conn.recv(65536)
            if not c: return
            buf += c
        req = json.loads(buf.decode("utf-8", "replace"))
        resp = send(req)
    except Exception as e:
        resp = {"error": f"maild 内部错误：{e}"}
    try: conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode())
    except Exception: pass
    finally:
        try: conn.close()
        except Exception: pass


def main():
    try: os.unlink(SOCK)
    except FileNotFoundError: pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCK); os.chmod(SOCK, 0o666); srv.listen(16)
    log("maild started")
    print(f"[maild] listening {SOCK}", flush=True)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
