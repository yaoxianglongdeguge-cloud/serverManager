# -*- coding: utf-8 -*-
"""send_mail：给用户发邮件（可带附件），收件人限制在邮件白名单。"""
import base64
import json
import os
import socket
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

MAIL_ENV = os.environ.get("SM_MAIL_ENV", "/etc/serverManager/mail.env")
MAX_ATTACH = 20 * 1024 * 1024
MAILD_SOCK = os.environ.get("SM_MAILD_SOCK", "/run/sm-mail.sock")


def _env():
    d = {}
    try:
        for line in open(MAIL_ENV, encoding="utf-8"):
            line = line.strip()
            if line and "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                d[k.strip()] = v.strip()
    except Exception:
        pass
    return d


def tool_send_mail(to: str = None, subject: str = "", body: str = "",
                   attachments: list = None):
    """发送邮件；attachments 为本地文件路径列表（总大小 <=20MB）。"""
    # 沙箱优先：走 maild socket（仅传内容，不需要读 mail.env）
    if os.path.exists(MAILD_SOCK):
        try:
            files, total = [], 0
            for pth in (attachments or []):
                fp = Path(str(pth))
                if not fp.is_file():
                    return {"error": f"附件不存在：{pth}"}
                total += fp.stat().st_size
                if total > MAX_ATTACH:
                    return {"error": f"附件总大小超过 {MAX_ATTACH // 1024 // 1024}MB"}
                files.append({"name": fp.name,
                              "b64": base64.b64encode(fp.read_bytes()).decode()})
            req = json.dumps({"to": to, "subject": subject or "serverManager 通知",
                              "body": body or "", "attachments": files},
                             ensure_ascii=False).encode() + b"\n"
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(120)
                s.connect(MAILD_SOCK)
                s.sendall(req)
                buf = b""
                while b"\n" not in buf:
                    c = s.recv(65536)
                    if not c:
                        break
                    buf += c
            return json.loads(buf.decode("utf-8", "replace") or "{}")
        except Exception as e:
            return {"error": f"maild 调用失败：{e}"}

    env = _env()
    addr = env.get("SM_MAIL_ADDR", "")
    auth = env.get("SM_MAIL_AUTHCODE", "")
    host = env.get("SM_MAIL_SMTP_HOST", "smtp.qq.com")
    port = int(env.get("SM_MAIL_SMTP_PORT", "465") or 465)
    if not addr or not auth:
        return {"error": "邮件未配置（/etc/serverManager/mail.env）"}
    allowed = {a.strip().lower() for a in env.get("SM_MAIL_ALLOWED", addr).split(",") if a.strip()}
    to = (to or addr).strip().lower()
    if to not in allowed:
        return {"error": f"收件人不在邮件白名单：{to}"}

    # 先收集附件内容（沙箱内也能读自己的文件）
    payload_files, total0 = [], 0
    for p in (attachments or []):
        fp = Path(str(p))
        if not fp.is_file():
            return {"error": f"附件不存在：{p}"}
        total0 += fp.stat().st_size
        if total0 > MAX_ATTACH:
            return {"error": f"附件总大小超过 {MAX_ATTACH // 1024 // 1024}MB"}
        payload_files.append({"name": fp.name,
                              "b64": base64.b64encode(fp.read_bytes()).decode()})
    if os.path.exists(MAILD_SOCK):
        try:
            req = json.dumps({"to": to, "subject": subject or "serverManager 通知",
                              "body": body or "", "attachments": payload_files},
                             ensure_ascii=False).encode() + b"\n"
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(120)
                s.connect(MAILD_SOCK)
                s.sendall(req)
                buf = b""
                while b"\n" not in buf:
                    c = s.recv(65536)
                    if not c: break
                    buf += c
            return json.loads(buf.decode("utf-8", "replace") or "{}")
        except Exception as e:
            return {"error": f"maild 调用失败：{e}"}

    msg = EmailMessage()
    msg["From"] = addr
    msg["To"] = to
    msg["Subject"] = (subject or "serverManager 通知")[:200]
    msg.set_content(body or "（无正文）")

    names, total = [], 0
    for p in (attachments or []):
        fp = Path(str(p))
        if not fp.is_file():
            return {"error": f"附件不存在：{p}"}
        size = fp.stat().st_size
        total += size
        if total > MAX_ATTACH:
            return {"error": f"附件总大小超过 {MAX_ATTACH // 1024 // 1024}MB"}
        data = fp.read_bytes()
        msg.add_attachment(data, maintype="application", subtype="octet-stream",
                           filename=fp.name)
        names.append(fp.name)

    try:
        with smtplib.SMTP_SSL(host, port, timeout=60,
                              context=ssl.create_default_context()) as s:
            s.login(addr, auth)
            s.send_message(msg)
    except Exception as e:
        return {"error": f"发送失败：{e}"}
    return {"ok": True, "to": to, "subject": msg["Subject"],
            "attachments": names, "size": total}
