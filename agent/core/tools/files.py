# -*- coding: utf-8 -*-
"""文件工具：read / write_file / edit / list_dir / glob / grep。"""
import re
from pathlib import Path

from core import redact
from core.config import *  # noqa: F401,F403
from .paths import read_path, safe_path, truncate_output

def tool_read(path: str, offset: int = 1, limit: int = 400):
    p = read_path(path)
    if not p.is_file():
        return {"error": f"不是文件：{path}"}
    if redact.ENABLED and redact.is_sensitive_path(p):
        return redact.sensitive_meta(p)
    if p.stat().st_size > 4 * 1024 * 1024:
        return {"error": "文件过大（>4MB），请用 shell 分块读取"}
    text, redacted_count = redact.redact_text(p.read_text(errors="replace"))
    lines = text.splitlines()
    offset = max(1, int(offset))
    limit = max(1, min(int(limit), 2000))
    chunk = lines[offset - 1: offset - 1 + limit]
    numbered = [f"{offset + i:>6}| {line}" for i, line in enumerate(chunk)]
    body = "\n".join(numbered)
    if len(body) > MAX_OUTPUT:
        body = truncate_output(body)
    out = {"path": str(p), "total_lines": len(lines), "offset": offset,
           "shown": len(chunk), "content": body}
    if redacted_count:
        out["redacted_count"] = redacted_count
        out["redacted_note"] = "输出中的密钥/密码样式已被脱敏（***）"
    return out


def tool_write_file(path: str, content: str):
    p = safe_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    old = None
    if p.is_file():
        old = p.read_text(errors="replace")[:200]
    p.write_text(content, encoding="utf-8")
    return {"ok": True, "path": str(p), "bytes": len(content.encode()),
            "mutated": True, "previous_head": old}


def tool_edit(path: str, old_string: str, new_string: str, replace_all: bool = False):
    if not old_string:
        return {"error": "old_string 不能为空（新建文件请用 write_file）"}
    p = safe_path(path)
    if not p.is_file():
        return {"error": f"文件不存在：{path}（新建请用 write_file）"}
    text = p.read_text(errors="replace")
    count = text.count(old_string)
    if count == 0:
        return {"error": "未找到 old_string（请先用 read 查看确切内容，注意缩进/空白）",
                "path": str(p)}
    if count > 1 and not replace_all:
        return {"error": f"old_string 出现 {count} 次，不唯一；请提供更长的上下文或设置 replace_all=true",
                "path": str(p)}
    new_text = text.replace(old_string, new_string) if replace_all else \
        text.replace(old_string, new_string, 1)
    p.write_text(new_text, encoding="utf-8")
    return {"ok": True, "path": str(p), "replaced": count if replace_all else 1,
            "mutated": True}


def tool_list_dir(path: str = "."):
    p = read_path(path)
    if not p.exists():
        return {"error": f"不存在：{path}"}
    items = []
    for x in sorted(p.iterdir()):
        try:
            items.append({"name": x.name, "type": "dir" if x.is_dir() else "file",
                          "size": x.stat().st_size})
        except OSError:
            items.append({"name": x.name, "type": "unknown"})
    return {"path": str(p), "items": items[:300]}


def tool_glob(pattern: str, path: str = "."):
    p = read_path(path)
    if not p.is_dir():
        return {"error": f"不是目录：{path}"}
    hits = []
    try:
        for x in p.glob(pattern):
            hits.append(str(x))
            if len(hits) >= 300:
                break
    except Exception as e:
        return {"error": f"glob 失败：{e}"}
    return {"pattern": pattern, "root": str(p), "matches": hits}


def tool_grep(pattern: str, path: str = ".", include: str = None):
    try:
        rx = re.compile(pattern)
    except re.error as e:
        return {"error": f"正则无效：{e}"}
    p = read_path(path)
    targets = []
    if p.is_file():
        targets = [p]
    elif p.is_dir():
        it = p.rglob(include or "*")
        for x in it:
            if x.is_file() and x.stat().st_size <= 2 * 1024 * 1024:
                targets.append(x)
                if len(targets) >= 2000:
                    break
    else:
        return {"error": f"路径不存在：{path}"}
    hits = []
    for f in targets:
        if redact.ENABLED and redact.is_sensitive_path(f):
            continue
        try:
            for i, line in enumerate(f.read_text(errors="replace").splitlines(), 1):
                if rx.search(line):
                    hit_text = line[:300]
                    if redact.ENABLED:
                        hit_text = redact.redact_text(hit_text)[0]
                    hits.append({"file": str(f), "line": i, "text": hit_text})
                    if len(hits) >= 200:
                        break
        except Exception:
            continue
        if len(hits) >= 200:
            break
    return {"pattern": pattern, "matches": hits, "truncated": len(hits) >= 200}
