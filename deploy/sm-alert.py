#!/usr/bin/env python3
"""serverManager 告警邮件发送器。

用法：
  sm-alert.py --subject "主题" --body "正文" [--dedupe-key health --dedupe-sec 3600]

- 从 /etc/serverManager/mail.env 读取 QQ 邮箱账号/授权码，SMTP_SSL 发送给自己；
- 无邮件配置时只写日志（/var/log/sm-alert.log），不报错退出（避免二次故障）；
- 返回 0=已发送/已记录，1=发送失败。
"""
import argparse
import os
import smtplib
import ssl
import sys
import time
from email.message import EmailMessage
from pathlib import Path

ENV_FILE = "/etc/serverManager/mail.env"
LOG_FILE = "/var/log/sm-alert.log"
STATE_DIR = Path("/run/sm-alert")


def log(msg: str):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    print(line, flush=True)


def load_env():
    env = {}
    try:
        for line in Path(ENV_FILE).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    except Exception:
        pass
    return env


def deduped(key: str, sec: int) -> bool:
    if not key or sec <= 0:
        return False
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    p = STATE_DIR / f"{key}.ts"
    try:
        if p.exists() and time.time() - p.stat().st_mtime < sec:
            return True
    except Exception:
        pass
    try:
        p.write_text(str(time.time()), encoding="utf-8")
    except Exception:
        pass
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--subject", required=True)
    ap.add_argument("--body", default="")
    ap.add_argument("--dedupe-key", default="")
    ap.add_argument("--dedupe-sec", type=int, default=0)
    a = ap.parse_args()

    if deduped(a.dedupe_key, a.dedupe_sec):
        log(f"SKIP {a.subject}（{a.dedupe_sec}s 内已告警过）")
        return 0

    env = load_env()
    addr = env.get("SM_MAIL_ADDR", "")
    auth = env.get("SM_MAIL_AUTHCODE", "")
    host = env.get("SM_MAIL_SMTP_HOST", "smtp.qq.com")
    port = int(env.get("SM_MAIL_SMTP_PORT", "465") or 465)
    if not addr or not auth:
        log(f"NO_MAIL_CONFIG subject={a.subject} body={a.body[:300]}")
        return 0

    body = (a.body or "").strip() or "（无正文）"
    body += f"\n\n-- \nserverManager @ {os.uname().nodename} {time.strftime('%F %T')}"
    msg = EmailMessage()
    msg["From"] = addr
    msg["To"] = addr
    msg["Subject"] = f"[serverManager] {a.subject}"
    msg.set_content(body)

    try:
        with smtplib.SMTP_SSL(host, port, timeout=30,
                              context=ssl.create_default_context()) as s:
            s.login(addr, auth)
            s.send_message(msg)
        log(f"SENT {a.subject}")
        return 0
    except Exception as e:
        log(f"FAIL {a.subject} error={e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
