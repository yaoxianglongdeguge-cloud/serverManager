#!/usr/bin/env python3
"""serverManager Console —— Debian 侧消息服务（P1）

职责：
- 监听 127.0.0.1:5180（TLS 自签名；云 sshd 把公网 8443 转发到这里）
- 会话/消息/任务数据存本地 MySQL（库 servermanager）
- 把用户消息投递给本地管家（写 /srv/agentbox/inbox），读 outbox 拿结果
- 通过 SSE 实时推送「思考过程」（tail /srv/agentbox/audit/<task>.jsonl）
- 同时提供手机端聊天 Web 界面（Android WebView 壳会加载它）

安全：
- 仅监听 127.0.0.1，公网只能经云转发到达
- Bearer token（/etc/serverManager/console.env，600 root）
- 用户 smweb：只能写 /srv/agentbox，没有 sudo/外网
"""
import asyncio
from contextlib import asynccontextmanager
import json
import os
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse,
                               StreamingResponse)
from sqlalchemy import (BigInteger, DateTime, Float, Integer, String, Text,
                        create_engine, func, inspect, select)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

# ---------------- 配置 ----------------
def env(k: str, d: str = "") -> str:
    return os.environ.get(k, d)


SM_ROOT = Path(env("SM_ROOT", "/srv/agentbox"))
INBOX = SM_ROOT / "inbox"
OUTBOX = SM_ROOT / "outbox"
AUDIT = SM_ROOT / "audit"
CANCEL = SM_ROOT / "cancel"
WEB_DIR = Path(env("SM_WEB_DIR", str(Path(__file__).resolve().parent)))

# 会话滚动摘要（压缩）：消息数超过 TRIGGER 时，把旧消息摘要成一段，保留最近 KEEP 条原文
SUMMARY_TRIGGER = int(env("SM_SUMMARY_TRIGGER", "30"))
SUMMARY_KEEP = int(env("SM_SUMMARY_KEEP", "12"))
SUMMARY_MODEL = env("SM_SUMMARY_MODEL", "deepseek-chat")
LLM_PROXY = env("SM_LLM_PROXY", "http://127.0.0.1:8787/v1")
TOKEN = env("SM_CONSOLE_TOKEN")
if not TOKEN:
    raise SystemExit("FATAL: SM_CONSOLE_TOKEN 未配置")

DB_URL = (
    f"mysql+pymysql://{env('SM_DB_USER')}:{env('SM_DB_PASSWORD')}@localhost/"
    f"{env('SM_DB_NAME')}?unix_socket={env('SM_DB_SOCKET', '/tmp/mysql.sock')}"
    f"&charset=utf8mb4"
)
engine = create_engine(DB_URL, pool_pre_ping=True, pool_recycle=1800)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_until_id: Mapped[int] = mapped_column(BigInteger, default=0)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String(40), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user / assistant
    content: Mapped[str] = mapped_column(Text)
    task_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(String(40), index=True)
    prompt: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="queued")
    mode: Mapped[str] = mapped_column(String(16), default="standard")
    reasoning: Mapped[str] = mapped_column(String(16), default="standard")
    model: Mapped[str] = mapped_column(String(64), default="")
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_cny: Mapped[float] = mapped_column(Float, default=0.0)
    result: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    steps: Mapped[int] = mapped_column(Integer, default=0)
    elapsed_sec: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


Base.metadata.create_all(engine)


def ensure_schema():
    """轻量迁移：按表补列（幂等、容错，多进程并发也安全）。"""
    plans = {
        "tasks": {
            "mode": "ALTER TABLE tasks ADD COLUMN mode VARCHAR(16) NOT NULL DEFAULT 'standard'",
            "reasoning": "ALTER TABLE tasks ADD COLUMN reasoning VARCHAR(16) NOT NULL DEFAULT 'standard'",
            "model": "ALTER TABLE tasks ADD COLUMN model VARCHAR(64) NOT NULL DEFAULT ''",
            "tokens_in": "ALTER TABLE tasks ADD COLUMN tokens_in INT NOT NULL DEFAULT 0",
            "tokens_out": "ALTER TABLE tasks ADD COLUMN tokens_out INT NOT NULL DEFAULT 0",
            "cost_cny": "ALTER TABLE tasks ADD COLUMN cost_cny FLOAT NOT NULL DEFAULT 0",
        },
        "conversations": {
            "summary": "ALTER TABLE conversations ADD COLUMN summary TEXT NULL",
            "summary_until_id": "ALTER TABLE conversations ADD COLUMN summary_until_id BIGINT NOT NULL DEFAULT 0",
        },
    }
    for table, stmts in plans.items():
        try:
            cols = {c["name"] for c in inspect(engine).get_columns(table)}
        except Exception as e:
            print(f"schema: 读取 {table} 列失败：{e}", flush=True)
            continue
        for name, sql in stmts.items():
            if name in cols:
                continue
            try:
                with engine.begin() as c:
                    c.exec_driver_sql(sql)
                print(f"schema: {table}.{name} 已添加", flush=True)
            except Exception as e:
                print(f"schema: {table}.{name} 跳过（{str(e)[:120]}）", flush=True)


ensure_schema()

async def watch_outbox():
    """服务端兜底：不依赖任何前端连接，轮询 outbox 并把结果落库。

    修复“前端关闭/断线后回复不落库、任务永远 queued”的问题；
    与 SSE 里的 persist_result 幂等共存（已存在 assistant 消息则跳过）。
    """
    while True:
        try:
            with SessionLocal() as s:
                pending = list(s.scalars(
                    select(Task).where(Task.status.in_(["queued", "running"]))
                    .order_by(Task.created_at.desc()).limit(300)))
            for t in pending:
                out = OUTBOX / f"{t.id}.json"
                if not out.exists():
                    continue
                try:
                    data = json.loads(out.read_text(encoding="utf-8"))
                except Exception:
                    continue
                await asyncio.to_thread(persist_result, t.id, data)
            await asyncio.sleep(1.5)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[watcher] {e}", flush=True)
            await asyncio.sleep(3)


@asynccontextmanager
async def lifespan(app):
    watcher = asyncio.create_task(watch_outbox())
    try:
        yield
    finally:
        watcher.cancel()


app = FastAPI(lifespan=lifespan, title="serverManager Console", docs_url=None, redoc_url=None)


# ---------------- 鉴权 ----------------
def check_token(authorization: str | None, token_q: str | None) -> bool:
    candidate = ""
    if authorization and authorization.lower().startswith("bearer "):
        candidate = authorization[7:].strip()
    if not candidate and token_q:
        candidate = token_q.strip()
    return bool(candidate) and candidate == TOKEN


def auth(authorization: str | None = Header(default=None)):
    if not check_token(authorization, None):
        raise HTTPException(status_code=401, detail="unauthorized")


def auth_sse(authorization: str | None = Header(default=None),
             token: str | None = Query(default=None)):
    if not check_token(authorization, token):
        raise HTTPException(status_code=401, detail="unauthorized")


def db() -> Session:
    s = SessionLocal()
    try:
        yield s
        s.commit()
    finally:
        s.close()


# ---------------- 工具函数 ----------------
def sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


def translate_audit(rec: dict) -> dict | None:
    kind = rec.get("kind")
    if kind == "task_start":
        return {"type": "status", "text": "管家开始执行"}
    if kind == "delta":
        text = str(rec.get("text") or "")
        return {"type": "delta", "text": text} if text else None
    if kind == "plan":
        return {"type": "plan", "todos": rec.get("todos") or []}
    if kind in ("verify_nudge", "todo_nudge"):
        return {"type": "status", "text": "自检/计划检查中…"}
    if kind == "usage":
        return {"type": "usage", "tokens_in": rec.get("tokens_in", 0),
                "tokens_out": rec.get("tokens_out", 0),
                "cost_cny": rec.get("cost_cny", 0)}
    if kind == "canceled":
        return {"type": "status", "text": "任务已取消"}
    if kind == "supervisor":
        return {"type": "supervisor", "tool": rec.get("tool"),
                "decision": rec.get("decision"), "risk": rec.get("risk"),
                "reason": rec.get("reason")}
    if kind == "model":
        tools = rec.get("tool_calls") or []
        text = (rec.get("content") or "").strip()
        out = {"type": "thinking", "step": rec.get("step")}
        if text:
            out["text"] = text[:300]
        if tools:
            out["tools"] = tools
        return out
    if kind == "tool":
        name = rec.get("name")
        args = rec.get("args") or {}
        summary = ""
        if name == "shell":
            summary = str(args.get("command", ""))[:120]
        elif name in ("read_file", "write_file", "list_dir"):
            summary = str(args.get("path", ""))[:120]
        elif name == "http_fetch":
            summary = f"{args.get('method', 'GET')} {str(args.get('url', ''))[:100]}"
        elif name in ("remember", "recall", "forget"):
            summary = str(args.get("key") or args.get("query") or "")[:100]
        res = rec.get("result") or {}
        ok = not (isinstance(res, dict) and res.get("error"))
        return {"type": "tool", "name": name, "summary": summary, "ok": ok,
                "output": (json.dumps(res, ensure_ascii=False)[:400])}
    return None


def persist_result(task_id: str, data: dict):
    with SessionLocal() as s:
        task = s.get(Task, task_id)
        if not task:
            return
        task.status = str(data.get("status") or "unknown")
        task.result = data.get("result")
        task.error = data.get("error")
        task.steps = int(data.get("steps") or 0)
        task.elapsed_sec = float(data.get("elapsed_sec") or 0)
        task.model = str(data.get("model") or "")
        task.tokens_in = int(data.get("tokens_in") or 0)
        task.tokens_out = int(data.get("tokens_out") or 0)
        task.cost_cny = float(data.get("cost_cny") or 0)
        task.finished_at = now()
        if task.status == "done":
            content = str(data.get("result") or "")
        else:
            content = "任务失败：" + str(data.get("error") or data.get("result") or "")
        exists = s.scalars(select(Message).where(
            Message.task_id == task_id, Message.role == "assistant")).first()
        if not exists:
            s.add(Message(conversation_id=task.conversation_id, role="assistant",
                          content=content, task_id=task_id))
        conv = s.get(Conversation, task.conversation_id)
        if conv:
            conv.updated_at = now()
        s.commit()


def clip_text(s: str, head: int = 320, tail: int = 560, limit: int = 900) -> str:
    """长消息保留头+尾（结论/选项常在结尾，只截头会丢关键信息）。"""
    s = (s or "").strip()
    if len(s) <= limit:
        return s
    return s[:head] + "\n…（中间省略）…\n" + s[-tail:]


def build_prompt(s: Session, cid: str, text: str) -> str:
    """构造任务上下文：会话摘要 + 最近 20 条 + 最近其他会话尾部。"""
    conv = s.get(Conversation, cid)
    summary = (conv.summary or "").strip() if conv else ""
    until = int(getattr(conv, "summary_until_id", 0) or 0) if conv else 0
    q = select(Message).where(Message.conversation_id == cid)
    if until:
        q = q.where(Message.id > until)
    rows = list(s.scalars(q.order_by(Message.id.desc()).limit(20)))
    rows.reverse()
    parts = []
    if summary:
        parts.append("【本会话前文摘要（更早的对话已压缩）】\n" + summary[:3000])
    if rows:
        ctx = []
        for m in rows:
            prefix = "用户" if m.role == "user" else "管家"
            ctx.append(f"{prefix}: {clip_text(m.content)}")
        parts.append("【本会话最近对话】\n" + "\n".join(ctx))
    try:
        others = list(s.scalars(
            select(Conversation).where(Conversation.id != cid)
            .order_by(Conversation.updated_at.desc()).limit(2)))
        cross = []
        for c in others:
            msgs = list(s.scalars(
                select(Message).where(Message.conversation_id == c.id)
                .order_by(Message.id.desc()).limit(4)))
            msgs.reverse()
            if not msgs:
                continue
            lines = [f"[会话：{c.title or '未命名'}]"]
            for m in msgs:
                prefix = "用户" if m.role == "user" else "管家"
                lines.append(f"{prefix}: {clip_text(m.content, 200, 260, 460)}")
            cross.append("\n".join(lines))
        if cross:
            parts.append("【最近其他会话（仅供参考；与本会话冲突时以本会话为准）】\n" + "\n---\n".join(cross))
    except Exception:
        pass
    if not parts:
        return text
    body = "\n\n".join(parts)
    if len(body) > 7000:
        body = "…（上下文过长已截断）\n" + body[-7000:]
    return body + "\n\n【当前消息】\n" + text


def _llm_summary(prev: str, transcript: str) -> str:
    """调用本地 LLM 代理生成滚动摘要（失败返回空，不影响主流程）。"""
    user = ("已有摘要：\n" + (prev or "（无）") + "\n\n新增对话：\n" + transcript
            + "\n\n请输出更新后的对话摘要（中文，300 字以内）：保留关键结论、决定、"
              "待办、用户偏好、环境事实；不要编造；不要输出标题以外的多余解释。")
    body = json.dumps({
        "model": SUMMARY_MODEL,
        "messages": [{"role": "system", "content": "你是对话摘要助手，只输出摘要正文。"},
                     {"role": "user", "content": user}],
        "temperature": 0.2, "max_tokens": 500,
    }).encode()
    req = urllib.request.Request(
        LLM_PROXY.rstrip("/") + "/chat/completions", data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer local-proxy"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return (data["choices"][0]["message"].get("content") or "").strip()
    except Exception as e:
        print(f"[summary] llm error: {e}", flush=True)
        return ""


def maybe_summarize(cid: str):
    """消息超过阈值时，把较早的消息滚动摘要进 conversations.summary。"""
    try:
        with SessionLocal() as s:
            conv = s.get(Conversation, cid)
            if not conv:
                return
            total = s.scalar(select(func.count()).select_from(Message)
                             .where(Message.conversation_id == cid)) or 0
            if total <= SUMMARY_TRIGGER:
                return
            until = int(conv.summary_until_id or 0)
            rows = list(s.scalars(
                select(Message).where(Message.conversation_id == cid, Message.id > until)
                .order_by(Message.id.asc())))
            if len(rows) <= SUMMARY_KEEP:
                return
            old = rows[:-SUMMARY_KEEP]
            transcript = "\n".join(
                f"{'用户' if m.role == 'user' else '管家'}: {m.content.strip()[:600]}" for m in old)
            summary = _llm_summary((conv.summary or "").strip(), transcript)
            if summary:
                conv.summary = summary[:6000]
                conv.summary_until_id = old[-1].id
                s.commit()
                print(f"[summary] {cid}: 压缩 {len(old)} 条 → {len(summary)} 字", flush=True)
    except Exception as e:
        print(f"[summary] error: {e}", flush=True)


# ---------------- 页面 ----------------
@app.get("/", response_class=HTMLResponse)
def index():
    html_file = WEB_DIR / "index.html"
    if not html_file.exists():
        return HTMLResponse("<h1>serverManager Console</h1><p>UI 未安装</p>")
    return HTMLResponse(html_file.read_text(encoding="utf-8"))


@app.get("/api/health")
def health():
    try:
        with engine.connect() as c:
            c.exec_driver_sql("SELECT 1")
        db_ok = True
    except Exception:
        db_ok = False
    return {"ok": True, "service": "serverManager-console", "db": db_ok,
            "inbox_writable": os.access(INBOX, os.W_OK), "ts": time.time()}


# ---------------- 会话 ----------------
@app.post("/api/conversations")
def create_conversation(payload: dict | None = None, _=Depends(auth), s: Session = Depends(db)):
    cid = uuid.uuid4().hex[:16]
    title = str((payload or {}).get("title") or "新会话")[:200]
    s.add(Conversation(id=cid, title=title, created_at=now(), updated_at=now()))
    s.commit()
    return {"id": cid, "title": title}


@app.get("/api/conversations")
def list_conversations(_=Depends(auth), s: Session = Depends(db)):
    rows = list(s.scalars(select(Conversation).order_by(Conversation.updated_at.desc()).limit(50)))
    out = []
    for c in rows:
        last = s.scalars(select(Message).where(Message.conversation_id == c.id)
                         .order_by(Message.id.desc()).limit(1)).first()
        out.append({"id": c.id, "title": c.title,
                    "updated_at": c.updated_at.isoformat() if c.updated_at else None,
                    "preview": (last.content[:80] if last else "")})
    return out


@app.get("/api/conversations/{cid}/messages")
def list_messages(cid: str, _=Depends(auth), s: Session = Depends(db)):
    rows = list(s.scalars(select(Message).where(Message.conversation_id == cid)
                          .order_by(Message.id.asc()).limit(200)))
    return [{"id": m.id, "role": m.role, "content": m.content,
             "task_id": m.task_id,
             "created_at": m.created_at.isoformat() if m.created_at else None} for m in rows]


@app.post("/api/conversations/{cid}/messages")
def post_message(cid: str, payload: dict, background: BackgroundTasks,
                 _=Depends(auth), s: Session = Depends(db)):
    payload = payload or {}
    text = str(payload.get("text") or "").strip()
    mode = str(payload.get("mode") or "standard").strip().lower()
    if mode not in ("standard", "full"):
        mode = "standard"
    reasoning = str(payload.get("reasoning") or "standard").strip().lower()
    if reasoning not in ("fast", "standard", "deep"):
        reasoning = "standard"
    if not text:
        raise HTTPException(400, "empty text")
    conv = s.get(Conversation, cid)
    if not conv:
        raise HTTPException(404, "conversation not found")
    prompt = build_prompt(s, cid, text)
    task_id = "web-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    s.add(Message(conversation_id=cid, role="user", content=text, task_id=task_id))
    s.add(Task(id=task_id, conversation_id=cid, prompt=prompt, status="queued", mode=mode, reasoning=reasoning))
    if conv.title in ("", "新会话"):
        conv.title = text[:40]
    conv.updated_at = now()
    s.commit()
    INBOX.mkdir(parents=True, exist_ok=True)
    (INBOX / f"{task_id}.json").write_text(
        json.dumps({"id": task_id, "task": prompt, "source": "web", "mode": mode, "reasoning": reasoning}, ensure_ascii=False),
        encoding="utf-8")
    background.add_task(maybe_summarize, cid)
    return {"task_id": task_id, "conversation_id": cid}


# ---------------- 人工审批 ----------------
APPROVALS = Path(env("SM_APPROVALS_DIR", "/srv/agentbox/approvals"))


@app.get("/api/approvals")
def list_approvals(_=Depends(auth)):
    items = []
    if APPROVALS.is_dir():
        for p in sorted(APPROVALS.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:20]:
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            if d.get("status") != "pending":
                continue
            if (APPROVALS / f"{p.stem}.dec").exists():
                continue
            if time.time() - float(d.get("ts") or 0) > 900:
                continue
            items.append({"id": p.stem, "kind": d.get("kind"),
                          "task_id": d.get("task_id"), "reason": d.get("reason"),
                          "payload": d.get("payload")})
    return items


@app.post("/api/approvals/{aid}/decision")
def decide_approval(aid: str, payload: dict, _=Depends(auth)):
    p = APPROVALS / f"{aid}.json"
    if not p.exists():
        raise HTTPException(404, "approval not found")
    dec = payload.get("decision")
    d = {"decision": "allow" if dec == "allow" else "deny",
         "reason": str(payload.get("reason") or ""), "ts": now()}
    (APPROVALS / f"{aid}.dec").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "id": aid, "decision": d["decision"]}


# ---------------- 思考/过程历史回放 ----------------
@app.get("/api/tasks/{task_id}/history")
def task_history(task_id: str, _=Depends(auth), s: Session = Depends(db)):
    """返回任务已落盘的思考/工具/计划事件（供离开页面后回看）。"""
    p = AUDIT / f"{task_id}.jsonl"
    events = []
    if p.exists():
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-1200:]
        except Exception:
            lines = []
        for line in lines:
            try:
                rec = json.loads(line)
            except Exception:
                continue
            ev = translate_audit(rec)
            if ev and ev.get("type") not in ("delta", "done"):
                events.append(ev)
    task = s.get(Task, task_id)
    return {"task_id": task_id, "status": task.status if task else None,
            "events": events[-300:]}


# ---------------- 取消任务 ----------------
@app.post("/api/tasks/{task_id}/cancel")
def cancel_task(task_id: str, _=Depends(auth)):
    try:
        CANCEL.mkdir(parents=True, exist_ok=True)
        (CANCEL / f"{task_id}.json").write_text(
            json.dumps({"ts": time.time()}), encoding="utf-8")
    except Exception as e:
        raise HTTPException(500, f"cancel failed: {e}")
    return {"ok": True, "task_id": task_id}


# ---------------- SSE 进度 ----------------
@app.get("/api/tasks/{task_id}/events")
async def task_events(task_id: str, request: Request, _=Depends(auth_sse)):
    audit_path = AUDIT / f"{task_id}.jsonl"
    outbox_path = OUTBOX / f"{task_id}.json"

    async def gen():
        seen = 0
        started = time.time()
        yield sse({"type": "accepted", "task_id": task_id})
        while True:
            if await request.is_disconnected():
                break
            if audit_path.exists():
                try:
                    lines = audit_path.read_text(encoding="utf-8").splitlines()
                except Exception:
                    lines = []
                for line in lines[seen:]:
                    seen += 1
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    ev = translate_audit(rec)
                    if ev:
                        yield sse(ev)
            if outbox_path.exists():
                try:
                    data = json.loads(outbox_path.read_text(encoding="utf-8"))
                except Exception:
                    data = None
                if data:
                    persist_result(task_id, data)
                    yield sse({"type": "done", "task_id": task_id,
                               "status": data.get("status"),
                               "result": data.get("result"),
                               "error": data.get("error"),
                               "steps": data.get("steps"),
                               "elapsed_sec": data.get("elapsed_sec"),
                               "model": data.get("model"),
                               "tokens_in": data.get("tokens_in"),
                               "tokens_out": data.get("tokens_out"),
                               "cost_cny": data.get("cost_cny"),
                               "plan": data.get("plan") or [],
                               "reasoning": data.get("reasoning") or ""})
                    break
            if time.time() - started > 900:
                yield sse({"type": "timeout", "task_id": task_id})
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})
# ---------------- Android APK 下载 ----------------
APK_PATH = Path(env("SM_APK_PATH",
                    "/srv/serverManager/android/app/build/outputs/apk/debug/app-debug.apk"))


@app.get("/download/app.apk")
def download_apk():
    if not APK_PATH.exists():
        raise HTTPException(status_code=404, detail="APK 尚未构建")
    return FileResponse(str(APK_PATH), media_type="application/vnd.android.package-archive",
                        filename="serverManager.apk")
