"""serverManager 记忆层（SQLite）

三类记忆：
1. facts   —— 长期事实：集群节点、路径、用户偏好、约定（key 唯一，可 upsert）
2. tasks   —— 任务历史：每次任务的疑问/结果摘要/耗时（用于"上次那个任务"）
3. 注入    —— build_context() 生成一段"长期记忆"，由管家在任务开始时放进 system 消息

安全约定：
- facts.trust = 1 表示可信来源（用户/系统）；0 表示来自网页等不可信内容。
- build_context() 只注入 trusted=1 的事实，避免提示注入通过记忆持久化。
- 不存密码 / API Key / Token。
"""
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(os.environ.get("SM_MEMORY_DB", "/srv/agentbox/memory/memory.db"))
MAX_CONTEXT_CHARS = int(os.environ.get("SM_MEMORY_CONTEXT_CHARS", "1800"))


def now():
    return datetime.now(timezone.utc).isoformat()


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=5000")
    return c


def init():
    with _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS facts(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key TEXT UNIQUE NOT NULL,
                value TEXT NOT NULL,
                tag TEXT DEFAULT '',
                source TEXT DEFAULT 'agent',
                trust INTEGER DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tasks(
                id TEXT PRIMARY KEY,
                task TEXT NOT NULL,
                status TEXT,
                summary TEXT,
                result TEXT,
                steps INTEGER,
                elapsed_sec REAL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_facts_updated ON facts(updated_at DESC);
            """
        )


def _terms(query: str):
    """把查询切成关键词（空格/逗号/中文标点分隔），去重，最多 8 个。"""
    import re
    raw = re.split(r"[\s,，。;；、/]+", (query or "").strip())
    terms = []
    for t in raw:
        t = t.strip()
        if t and t not in terms:
            terms.append(t)
    return terms[:8]


def remember(key: str, value: str, tag: str = "", source: str = "agent",
             trust: int = 1) -> dict:
    key = (key or "").strip()
    if not key:
        return {"error": "key 不能为空"}
    if len(key) > 200:
        return {"error": "key 过长（>200）"}
    if len(value) > 8000:
        value = value[:8000] + "\n...[已截断]"
    t = now()
    with _conn() as c:
        row = c.execute("SELECT id, created_at FROM facts WHERE key=?", (key,)).fetchone()
        if row:
            c.execute(
                "UPDATE facts SET value=?, tag=?, source=?, trust=?, updated_at=? WHERE key=?",
                (value, tag, source, int(trust), t, key),
            )
            action = "updated"
        else:
            c.execute(
                "INSERT INTO facts(key,value,tag,source,trust,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (key, value, tag, source, int(trust), t, t),
            )
            action = "created"
    return {"ok": True, "action": action, "key": key, "trust": int(trust)}


def forget(key: str) -> dict:
    with _conn() as c:
        cur = c.execute("DELETE FROM facts WHERE key=?", (key,))
    return {"ok": True, "deleted": cur.rowcount, "key": key}


def recall(query: str = "", limit: int = 8, trusted_only: bool = False) -> dict:
    """按关键词模糊检索事实 + 任务历史。空查询返回最近的事实。"""
    limit = max(1, min(int(limit), 20))
    terms = _terms(query)
    with _conn() as c:
        if not terms:
            sql = "SELECT key,value,tag,source,trust,updated_at FROM facts"
            args = []
            if trusted_only:
                sql += " WHERE trust=1"
            sql += " ORDER BY updated_at DESC LIMIT ?"
            args.append(limit)
            facts = [dict(r) for r in c.execute(sql, args)]
            tasks = []
        else:
            conds, args = [], []
            for t in terms:
                conds.append("(key LIKE ? OR value LIKE ? OR tag LIKE ?)")
                like = f"%{t}%"
                args.extend([like, like, like])
            sql = "SELECT key,value,tag,source,trust,updated_at FROM facts WHERE " + \
                  " OR ".join(conds)
            if trusted_only:
                sql += " AND trust=1"
            sql += " ORDER BY updated_at DESC LIMIT ?"
            args.append(limit)
            facts = [dict(r) for r in c.execute(sql, args)]

            tconds, targs = [], []
            for t in terms:
                tconds.append("(task LIKE ? OR summary LIKE ?)")
                like = f"%{t}%"
                targs.extend([like, like])
            tsql = ("SELECT id,task,status,summary,created_at FROM tasks WHERE " +
                    " OR ".join(tconds) + " ORDER BY created_at DESC LIMIT ?")
            targs.append(limit)
            tasks = [dict(r) for r in c.execute(tsql, targs)]
    return {"facts": facts, "tasks": tasks}


def record_task(task_id: str, task: str, status: str, summary: str,
                result: str = "", steps: int = 0, elapsed_sec: float = 0.0):
    summary = (summary or "").replace("\n", " ").strip()[:600]
    result = (result or "")[:8000]
    try:
        with _conn() as c:
            c.execute(
                "INSERT OR REPLACE INTO tasks(id,task,status,summary,result,steps,"
                "elapsed_sec,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (task_id, task[:2000], status, summary, result, steps, elapsed_sec, now()),
            )
    except Exception as e:
        print(f"[memory] record_task error: {e}", flush=True)


def recent_tasks(n: int = 3):
    with _conn() as c:
        rows = c.execute(
            "SELECT id,task,status,summary,created_at FROM tasks "
            "ORDER BY created_at DESC LIMIT ?", (max(1, min(int(n), 10)),))
        return [dict(r) for r in rows]


def build_context(task: str = "", max_chars: int = None) -> str:
    """为任务开头生成一段“长期记忆”文本（只注入可信事实）。"""
    max_chars = max_chars or MAX_CONTEXT_CHARS
    parts = []
    tasks = recent_tasks(3)
    if tasks:
        lines = ["【最近任务】"]
        for t in tasks:
            s = (t.get("summary") or t.get("task") or "")[:160]
            lines.append(f"- [{t.get('created_at','')[:10]}] {t.get('task','')[:80]} → {s}")
        parts.append("\n".join(lines))
    facts = recall(task, limit=8, trusted_only=True).get("facts", [])
    if facts:
        lines = ["【长期事实（可信）】"]
        for f in facts:
            v = (f.get("value") or "").replace("\n", " ")[:200]
            tag = f" [{f['tag']}]" if f.get("tag") else ""
            lines.append(f"- {f['key']}{tag}: {v}")
        parts.append("\n".join(lines))
    if not parts:
        return ""
    text = "\n\n".join(parts)
    if len(text) > max_chars:
        text = text[: max_chars - 20] + "\n...[记忆已截断]"
    return "【长期记忆（供参考，事实以工具查询为准）】\n" + text


def stats() -> dict:
    with _conn() as c:
        f = c.execute("SELECT COUNT(*) n FROM facts").fetchone()["n"]
        t = c.execute("SELECT COUNT(*) n FROM tasks").fetchone()["n"]
    return {"db": str(DB_PATH), "facts": f, "tasks": t}
