# -*- coding: utf-8 -*-
"""OpenHUTB 站点网关

外网只开放 18000 端口，本服务监听 18000：
  /api/*  -> 127.0.0.1:18001  成绩回传服务（upload_server）
  其他    -> 127.0.0.1:18002  文档站（mkdocs serve）

只用 Python 标准库，无第三方依赖。
"""

import http.client
import socketserver
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

API_TARGET = ("127.0.0.1", 18001)
DOCS_TARGET = ("127.0.0.1", 18002)

SKIP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-connection",
    "transfer-encoding",
    "content-length",
    "host",
    "upgrade",
}


class ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stdout.write("%s - %s\n" % (self.address_string(), fmt % args))
        sys.stdout.flush()

    def _normalize_path(self):
        """兼容代理模式：把绝对 URI 还原成 /path?query"""
        raw = self.path
        lower = raw.lower()
        if lower.startswith("http://") or lower.startswith("https://"):
            parts = urlsplit(raw)
            path = parts.path or "/"
            if parts.query:
                path += "?" + parts.query
            return path
        return raw

    def _proxy(self):
        path = self._normalize_path()
        target = API_TARGET if path.startswith("/api/") else DOCS_TARGET
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length > 0 else None

        headers = {
            k: v for k, v in self.headers.items() if k.lower() not in SKIP_HEADERS
        }
        headers["Host"] = "%s:%d" % target

        # 文档站重建时端口会短暂不可用，重试等待，避免对外返回 502
        retries = 20 if target == DOCS_TARGET else 3
        for attempt in range(retries):
            try:
                conn = http.client.HTTPConnection(target[0], target[1], timeout=180)
                conn.request(self.command, path, body=body, headers=headers)
                resp = conn.getresponse()
                data = resp.read()
                break
            except Exception as exc:
                if attempt == retries - 1:
                    msg = ("upstream error: %s" % exc).encode("utf-8")
                    self.send_response(502)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(msg)))
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(msg)
                    return
                time.sleep(1)

        self.send_response(resp.status)
        for key, value in resp.getheaders():
            if key.lower() in SKIP_HEADERS - {"content-length"}:
                continue
            if key.lower() == "content-length":
                continue
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)
        conn.close()

    do_GET = _proxy
    do_POST = _proxy
    do_PUT = _proxy
    do_DELETE = _proxy
    do_OPTIONS = _proxy
    do_HEAD = _proxy


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == "__main__":
    port = 18000
    print("gateway: 0.0.0.0:%d -> api %s / docs %s" % (port, API_TARGET, DOCS_TARGET))
    sys.stdout.flush()
    Server(("0.0.0.0", port), ProxyHandler).serve_forever()
