#!/usr/bin/env python3
"""serverManager 本地代理（运行用户 smproxy）

端口 8787：LLM 代理 —— 转发 /v1/* 到 https://api.deepseek.com 并注入 API Key。
端口 8788：出口策略代理 —— POST /_fetch {url, method, body, headers}
          - 白名单域名（ALLOW_ANY_HOSTS）允许任意方法；
          - 其他站点只允许 GET/HEAD（只读），写方法返回 403。

API Key 由 systemd EnvironmentFile（600 root）注入本进程环境，管家进程永远看不到。
"""
import json
import os
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LLM_PORT = int(os.environ.get("SM_LLM_PORT", "8787"))
EGRESS_PORT = int(os.environ.get("SM_EGRESS_PORT", "8788"))
DEEPSEEK_BASE = os.environ.get("DEEPSEEK_BASE", "https://api.deepseek.com").rstrip("/")
API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
ALLOW_ANY_HOSTS = {
    h.strip().lower()
    for h in os.environ.get("ALLOW_ANY_HOSTS", "api.deepseek.com").split(",")
    if h.strip()
}
MAX_BODY = 4 * 1024 * 1024
TIMEOUT = 180
READ_ONLY_METHODS = {"GET", "HEAD", "OPTIONS"}


def log(obj):
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def forward(url, method, headers, body, timeout=TIMEOUT):
    req = urllib.request.Request(url, data=body, method=method)
    for k, v in (headers or {}).items():
        if k.lower() in ("host", "content-length", "connection", "transfer-encoding"):
            continue
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, dict(r.headers), r.read(MAX_BODY)


class _Base(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # 静默默认日志，使用结构化日志
        pass

    def _send(self, status, payload, ctype="application/json"):
        data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass


class LLMHandler(_Base):
    def _proxy(self, method):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        url = DEEPSEEK_BASE + self.path
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {API_KEY}"}
        try:
            status, rh, data = forward(url, method, headers, body)
        except urllib.error.HTTPError as e:
            data = e.read()
            status = e.code
        except Exception as e:
            log({"kind": "llm_error", "path": self.path, "error": str(e)})
            return self._send(502, {"error": f"llm proxy upstream error: {e}"})
        log({"kind": "llm", "method": method, "path": self.path, "status": status})
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self._proxy("POST")

    def do_GET(self):
        self._proxy("GET")


class EgressHandler(_Base):
    def do_POST(self):
        if self.path != "/_fetch":
            return self._send(404, {"error": "not found"})
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._send(400, {"error": "invalid json"})
        url = payload.get("url") or ""
        method = (payload.get("method") or "GET").upper()
        headers = payload.get("headers") or {}
        body = payload.get("body")
        if isinstance(body, str):
            body = body.encode()
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme not in ("http", "https") or not host:
            return self._send(400, {"error": "invalid url", "url": url})
        allowed_any = host in ALLOW_ANY_HOSTS
        if not allowed_any and method not in READ_ONLY_METHODS:
            log({"kind": "egress_denied", "host": host, "method": method, "url": url})
            return self._send(403, {
                "error": "method_not_allowed_outside_whitelist",
                "hint": "白名单外站点只允许 GET/HEAD；需要写入请把域名加入 ALLOW_ANY_HOSTS",
                "host": host, "method": method,
            })
        try:
            status, rh, data = forward(url, method, headers, body)
        except urllib.error.HTTPError as e:
            data = e.read()
            status = e.code
        except Exception as e:
            log({"kind": "egress_error", "host": host, "method": method, "error": str(e)})
            return self._send(502, {"error": f"upstream error: {e}", "host": host})
        ctype = rh.get("Content-Type", "application/octet-stream")
        log({"kind": "egress", "host": host, "method": method, "url": url,
             "allowed_any": allowed_any, "status": status})
        self._send(200, {
            "ok": True, "status": status, "host": host, "method": method,
            "content_type": ctype,
            "body": data.decode("utf-8", "replace"),
        })


def serve(server):
    while True:
        server.serve_forever()


def main():
    if not API_KEY:
        print("FATAL: DEEPSEEK_API_KEY 未配置（/etc/serverManager/proxy.env）", flush=True)
        sys.exit(2)
    llm = ThreadingHTTPServer(("127.0.0.1", LLM_PORT), LLMHandler)
    egress = ThreadingHTTPServer(("127.0.0.1", EGRESS_PORT), EgressHandler)
    print(f"[proxy] llm=127.0.0.1:{LLM_PORT} egress=127.0.0.1:{EGRESS_PORT} "
          f"allow_any={sorted(ALLOW_ANY_HOSTS)}", flush=True)
    threading.Thread(target=serve, args=(llm,), daemon=True).start()
    threading.Thread(target=serve, args=(egress,), daemon=True).start()
    while True:
        threading.Event().wait(3600)


if __name__ == "__main__":
    main()
