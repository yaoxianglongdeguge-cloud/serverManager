# -*- coding: utf-8 -*-
"""SQLite 记忆后端（默认）。

- facts：长期事实（key 唯一，可信度标记）
- tasks：任务历史
- FTS5（trigram）全文索引：中文子串检索 + BM25 排序；短词/中文短语自动回退 LIKE
- build_context：注入"最近任务 + 可信事实"（只注入 trusted=1）
- 纯 SQLite，无额外服务，可随时替换为其它后端
"""
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from core.config import MEMORY_DB, MEMORY_CONTEXT_CHARS
from core.memory.base import MemoryBackend


def now():
    return datetime.now(timezone.utc).isoformat()


class SQLiteMemory(MemoryBackend):
    name = "sqlite"

    def __init__(self, db_path=None):
        self.db_path = Path(db_path or MEMORY_DB)
        self._fts = False

    # ---------- 连接 ----------
    def _conn(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(str(self.db_path), timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=5000")
        return c

    def init(self):
        with self._conn() as c:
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
            # FTS5 全文索引（trigram 支持中文子串；不可用时自动回退 LIKE）
            try:
                c.executescript(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
                        value, tag, content='facts', content_rowid='id', tokenize='trigram');
                    CREATE VIRTUAL TABLE IF NOT EXISTS tasks_fts USING fts5(
                        task, summary, id UNINDEXED, tokenize='trigram');
                    CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
                        INSERT INTO facts_fts(rowid, value, tag) VALUES (new.id, new.value, new.tag);
                    END;
                    CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
                        INSERT INTO facts_fts(facts_fts, rowid, value, tag)
                        VALUES('delete', old.id, old.value, old.tag);
                    END;
                    CREATE TRIGGER IF NOT EXISTS facts_au AFTER UPDATE ON facts BEGIN
                        INSERT INTO facts_fts(facts_fts, rowid, value, tag)
                        VALUES('delete', old.id, old.value, old.tag);
                        INSERT INTO facts_fts(rowid, value, tag) VALUES (new.id, new.value, new.tag);
                    END;
                    """
                )
                self._fts = True
            except Exception:
                self._fts = False
            # 索引回填：facts 用 content 表 rebuild；tasks 为独立表，全量重建
            if self._fts:
                try:
                    n_main = c.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
                    n_fts = c.execute("SELECT COUNT(*) FROM facts_fts").fetchone()[0]
                    if n_main != n_fts:
                        c.execute("INSERT INTO facts_fts(facts_fts) VALUES('rebuild')")
                except Exception as e:
                    print(f"[memory] facts fts rebuild skipped: {e}", flush=True)
                try:
                    c.execute("DROP TABLE IF EXISTS tasks_fts")
                    c.execute("CREATE VIRTUAL TABLE tasks_fts USING fts5("
                              "task, summary, id UNINDEXED, tokenize='trigram')")
                    rows = c.execute("SELECT id, task, summary FROM tasks").fetchall()
                    c.executemany("INSERT INTO tasks_fts(task, summary, id) VALUES(?,?,?)",
                                  [((r[1] or ""), (r[2] or ""), r[0]) for r in rows])
                except Exception as e:
                    print(f"[memory] tasks fts rebuild skipped: {e}", flush=True)

    # ---------- 检索工具 ----------
    @staticmethod
    def _terms(query: str):
        raw = re.split(r"[\s,，。;；、/]+", (query or "").strip())
        terms = []
        for t in raw:
            t = t.strip()
            if t and t not in terms:
                terms.append(t)
        return terms[:8]

    @staticmethod
    def _quote(t: str) -> str:
        return '"' + t.replace('"', '""') + '"'

    def _fts_task_ids(self, c, term: str, limit: int):
        if not self._fts or len(term) < 3:
            return []
        try:
            rows = c.execute(
                "SELECT id FROM tasks_fts WHERE tasks_fts MATCH ? "
                "ORDER BY bm25(tasks_fts) LIMIT ?",
                (self._quote(term), limit)).fetchall()
            return [r[0] for r in rows]
        except Exception:
            return []

    def _fts_ids(self, c, table: str, term: str, limit: int):
        if not self._fts or len(term) < 3:
            return []
        try:
            rows = c.execute(
                f"SELECT rowid FROM {table} WHERE {table} MATCH ? "
                f"ORDER BY bm25({table}) LIMIT ?",
                (self._quote(term), limit)).fetchall()
            return [r[0] for r in rows]
        except Exception:
            return []

    # ---------- 写入 ----------
    def remember(self, key, value, tag="", source="agent", trust=1):
        key = (key or "").strip()
        if not key:
            return {"error": "key 不能为空"}
        if len(key) > 200:
            return {"error": "key 过长（>200）"}
        if len(value) > 8000:
            value = value[:8000] + "\n...[已截断]"
        t = now()
        with self._conn() as c:
            row = c.execute("SELECT id FROM facts WHERE key=?", (key,)).fetchone()
            if row:
                c.execute("UPDATE facts SET value=?, tag=?, source=?, trust=?, updated_at=? "
                          "WHERE key=?", (value, tag, source, int(trust), t, key))
                action = "updated"
            else:
                c.execute("INSERT INTO facts(key,value,tag,source,trust,created_at,updated_at) "
                          "VALUES(?,?,?,?,?,?,?)", (key, value, tag, source, int(trust), t, t))
                action = "created"
        return {"ok": True, "action": action, "key": key, "trust": int(trust)}

    def forget(self, key):
        with self._conn() as c:
            cur = c.execute("DELETE FROM facts WHERE key=?", (key,))
        return {"ok": True, "deleted": cur.rowcount, "key": key}

    # ---------- 检索 ----------
    def recall(self, query="", limit=8, trusted_only=False):
        limit = max(1, min(int(limit), 20))
        terms = self._terms(query)
        with self._conn() as c:
            if not terms:
                sql = "SELECT key,value,tag,source,trust,updated_at FROM facts"
                args = []
                if trusted_only:
                    sql += " WHERE trust=1"
                sql += " ORDER BY updated_at DESC LIMIT ?"
                args.append(limit)
                facts = [dict(r) for r in c.execute(sql, args)]
                tasks = []
                return {"facts": facts, "tasks": tasks, "fts": self._fts}

            # 事实：FTS(bm25) 优先，LIKE 补充，按顺序合并
            ids = []
            for t in terms:
                ids.extend(self._fts_ids(c, "facts_fts", t, limit * 2))
                rows = c.execute(
                    "SELECT id FROM facts WHERE (key LIKE ? OR value LIKE ? OR tag LIKE ?) "
                    "ORDER BY updated_at DESC LIMIT ?",
                    (f"%{t}%", f"%{t}%", f"%{t}%", limit * 2)).fetchall()
                ids.extend([r["id"] for r in rows])
            if trusted_only:
                allowed = {r["id"] for r in c.execute("SELECT id FROM facts WHERE trust=1")}
                ids = [i for i in ids if i in allowed]
            seen, ordered = set(), []
            for i in ids:
                if i not in seen:
                    seen.add(i)
                    ordered.append(i)
            facts = []
            for i in ordered[:limit]:
                row = c.execute("SELECT key,value,tag,source,trust,updated_at FROM facts WHERE id=?",
                                (i,)).fetchone()
                if row:
                    facts.append(dict(row))

            # 任务历史
            tids = []
            for t in terms:
                tids.extend(self._fts_task_ids(c, t, limit * 2))
                rows = c.execute(
                    "SELECT id FROM tasks WHERE task LIKE ? OR summary LIKE ? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (f"%{t}%", f"%{t}%", limit * 2)).fetchall()
                tids.extend([r["id"] for r in rows])
            seen, ordered = set(), []
            for i in tids:
                if i not in seen:
                    seen.add(i)
                    ordered.append(i)
            tasks = []
            for i in ordered[:limit]:
                row = c.execute("SELECT id,task,status,summary,created_at FROM tasks WHERE id=?",
                                (i,)).fetchone()
                if row:
                    tasks.append(dict(row))
        return {"facts": facts, "tasks": tasks, "fts": self._fts}

    # ---------- 任务记录 ----------
    def record_task(self, task_id, task, status, summary, result="", steps=0, elapsed_sec=0.0):
        summary = (summary or "").replace("\n", " ").strip()[:600]
        result = (result or "")[:8000]
        try:
            with self._conn() as c:
                c.execute(
                    "INSERT OR REPLACE INTO tasks(id,task,status,summary,result,steps,"
                    "elapsed_sec,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (task_id, task[:2000], status, summary, result, steps, elapsed_sec, now()))
                try:
                    c.execute("DELETE FROM tasks_fts WHERE id=?", (task_id,))
                    c.execute("INSERT INTO tasks_fts(task, summary, id) VALUES(?,?,?)",
                              (task[:2000], summary, task_id))
                except Exception:
                    pass
        except Exception as e:
            print(f"[memory] record_task error: {e}", flush=True)

    def recent_tasks(self, n=3):
        with self._conn() as c:
            rows = c.execute(
                "SELECT id,task,status,summary,created_at FROM tasks "
                "ORDER BY created_at DESC LIMIT ?", (max(1, min(int(n), 10)),))
            return [dict(r) for r in rows]

    def build_context(self, task="", max_chars=None):
        max_chars = max_chars or MEMORY_CONTEXT_CHARS
        parts = []
        # 短指令（如“只回复四个字”）不注入历史任务，避免被历史带偏
        short_task = len((task or "").strip()) < 40
        tasks = [] if short_task else self.recent_tasks(3)
        if tasks:
            lines = ["【最近任务】"]
            for t in tasks:
                s = (t.get("summary") or t.get("task") or "")[:160]
                lines.append(f"- [{t.get('created_at','')[:10]}] {t.get('task','')[:80]} → {s}")
            parts.append("\n".join(lines))
        facts = self.recall(task, limit=8, trusted_only=True).get("facts", [])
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
        return ("【长期记忆（仅供背景参考，不是本次任务；若用户明确要求只回复某内容，"
                "直接照做，不要扩展成检查/验证任务。事实以工具查询为准）】\n" + text)

    def stats(self):
        with self._conn() as c:
            f = c.execute("SELECT COUNT(*) n FROM facts").fetchone()["n"]
            t = c.execute("SELECT COUNT(*) n FROM tasks").fetchone()["n"]
        return {"backend": self.name, "db": str(self.db_path), "facts": f,
                "tasks": t, "fts": self._fts}
