# -*- coding: utf-8 -*-
"""敏感内容脱敏。

原则："可以判断，但不允许回显"：
1. 敏感文件（.env / 私钥 / shadow / .ssh 等）：不返回内容，只返回元信息；
2. 普通文本里的密钥样式（KEY=xxx、sk-xxx、Bearer xxx、PRIVATE KEY 块）→ 替换为 ***；
3. 覆盖所有会带出内容的工具：read / grep / shell / http_fetch（delegate 子代理同源生效）。

配置：SM_REDACT=0 可关闭（不建议）。
"""
import os
import re
from pathlib import Path

ENABLED = os.environ.get("SM_REDACT", "1") not in ("0", "false", "no")

# 敏感文件：按完整路径匹配
SENSITIVE_PATTERNS = [
    re.compile(r"^/etc/serverManager/.*\.env$"),
    re.compile(r"^/etc/serverManager/tls/key\.pem$"),
    re.compile(r"^/etc/shadow$"),
    re.compile(r"^/etc/gshadow$"),
    re.compile(r"^/etc/ssl/private/"),
    re.compile(r"^/(root|home/[^/]+)/\.ssh/"),
    re.compile(r"(^|/)id_(rsa|ed25519|ecdsa|dsa)$"),
    re.compile(r"(^|/)authorized_keys$"),
    re.compile(r"(^|/)[^/]*key[^/]*\.pem$"),
]

# 值脱敏规则
_KEY_VALUE = re.compile(
    r"(?im)^([A-Za-z0-9_.-]*(?:TOKEN|KEY|PASS|PWD|SECRET|AUTH|CRED)[A-Za-z0-9_.-]*"
    r"\s*[=:]\s*)(\S+)")
_SK = re.compile(r"\bsk-[A-Za-z0-9]{16,}\b")
_BEARER = re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)(\S+)")
_PRIVKEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----")
_LONG_HEX = re.compile(r"\b[0-9a-fA-F]{48,}\b")  # 超长 hex（token/密钥常见形态）


def is_sensitive_path(path) -> bool:
    try:
        p = str(Path(path).resolve())
    except Exception:
        p = str(path)
    return any(rx.search(p) for rx in SENSITIVE_PATTERNS)


def redact_text(text: str) -> tuple:
    """返回 (脱敏后文本, 替换次数)。"""
    if not text:
        return text, 0
    if not ENABLED:
        return text, 0
    n = 0
    out = text
    for rx, repl in (
        (_PRIVKEY, "[PRIVATE KEY 已脱敏]"),
        (_SK, "sk-***"),
        (_BEARER, r"\1***"),
        (_KEY_VALUE, r"\1***"),
        (_LONG_HEX, "***"),
    ):
        out, k = rx.subn(repl, out)
        n += k
    return out, n


def redact_obj(obj):
    """递归脱敏 dict/list 里的字符串（兜底用）。"""
    if isinstance(obj, str):
        return redact_text(obj)[0]
    if isinstance(obj, list):
        return [redact_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: redact_obj(v) for k, v in obj.items()}
    return obj


def sensitive_meta(path) -> dict:
    """敏感文件：只返回元信息，不返回内容。"""
    p = Path(path)
    meta = {"path": str(p), "redacted": True,
            "reason": "敏感文件：为防泄露，不返回内容（可判断存在性/权限/大小）",
            "note": "如确需查看，请在主机上由用户本人查看；或提供脱敏后的片段"}
    try:
        st = p.stat()
        meta.update({"exists": True, "size": st.st_size,
                     "mtime": int(st.st_mtime), "mode": oct(st.st_mode & 0o777)})
    except Exception:
        meta["exists"] = False
    return meta


def peek(text: str, limit: int = 0) -> str:
    """给模型看的摘要：脱敏 + 截断。"""
    t, _ = redact_text(text or "")
    return t if not limit else t[:limit]
