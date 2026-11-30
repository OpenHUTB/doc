# -*- coding: utf-8 -*-
"""空地一体实验数据上传 - 本地转发服务

实验空间（ilab-x）接口不支持前端 JavaScript 直连（无 CORS，且 SECRET 不能放在网页里），
因此 score 页面通过本服务转发请求。

启动方式（只需 Python 3，无需安装第三方库）：
    set ILAB_APPID=111264
    set ILAB_SECRET=你的正式密钥
    python server.py

默认监听 http://127.0.0.1:5000
"""

import hashlib
import json
import os
import ssl
import sys
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# 测试环境使用实验空间公布的公用密钥
ENVS = {
    "test": {
        "host": os.environ.get("ILAB_TEST_HOST", "http://39.105.173.29"),
        "appid": os.environ.get("ILAB_TEST_APPID", "10000"),
        "secret": os.environ.get(
            "ILAB_TEST_SECRET", "DDO7jw9TAZlLwRLRKSpBWXIlYZe9PKaD5Wc1S5ZQ0U8="
        ),
    },
    "prod": {
        "host": os.environ.get("ILAB_HOST", "https://www.ilab-x.com"),
        "appid": os.environ.get("ILAB_APPID", ""),
        "secret": os.environ.get("ILAB_SECRET", ""),
    },
}

MAX_FILE = 5 * 1024 * 1024  # 实验报告上传接口限制 5MB


def signature(*parts):
    """签名规则：MD5 后转大写"""
    text = "".join(parts)
    return hashlib.md5(text.encode("utf-8")).hexdigest().upper()


def http_request(method, url, data=None, content_type=None):
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", "openhutb-score-upload/1.0")
    if content_type:
        req.add_header("Content-Type", content_type)
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def get_access_token(env, ticket):
    """用 ticket 换取 access_token"""
    conf = ENVS[env]
    plain_ticket = urllib.parse.unquote(ticket)
    sig = signature(plain_ticket, conf["appid"], conf["secret"])
    url = "%s/open/api/v2/token?ticket=%s&appid=%s&signature=%s" % (
        conf["host"],
        urllib.parse.quote(ticket, safe=""),
        conf["appid"],
        sig,
    )
    status, body = http_request("GET", url)
    return json.loads(body)


def resolve_token(env, payload):
    """优先使用页面传入的 access_token，其次用 ticket 换取"""
    token = (payload.get("access_token") or "").strip()
    if token:
        return token, None
    ticket = (payload.get("ticket") or "").strip()
    if not ticket:
        return None, {"code": 1, "msg": "请填写 ticket 或 access_token"}
    result = get_access_token(env, ticket)
    if result.get("code") != 0:
        return None, result
    return result["access_token"], None


def parse_multipart(body, boundary):
    """解析 multipart/form-data，返回 {字段名: 值或文件}"""
    fields = {}
    delimiter = b"--" + boundary
    for part in body.split(delimiter):
        if not part.strip() or part.strip() == b"--":
            continue
        if b"\r\n\r\n" not in part:
            continue
        head, content = part.split(b"\r\n\r\n", 1)
        content = content.rstrip(b"\r\n")
        head_text = head.decode("utf-8", "replace")
        name = None
        filename = None
        for line in head_text.split("\r\n"):
            if line.lower().startswith("content-disposition"):
                for item in line.split(";")[1:]:
                    item = item.strip()
                    if item.startswith("name="):
                        name = item[5:].strip('"')
                    elif item.startswith("filename="):
                        filename = item[9:].strip('"')
        if name is None:
            continue
        if filename is not None:
            fields[name] = {"filename": filename, "content": content}
        else:
            fields[name] = content.decode("utf-8", "replace")
    return fields


class Handler(BaseHTTPRequestHandler):
    server_version = "openhutb-upload/1.0"

    def log_message(self, fmt, *args):
        sys.stdout.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self._cors()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        if self.path.startswith("/api/health"):
            self._json(
                {
                    "ok": True,
                    "test_appid": ENVS["test"]["appid"],
                    "prod_configured": bool(ENVS["prod"]["appid"] and ENVS["prod"]["secret"]),
                }
            )
            return
        self._json({"code": 404, "msg": "not found"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_FILE + 1024 * 1024:
            self._json({"code": 8, "msg": "数据错误：数据大于5Mb"}, 413)
            return
        body = self.rfile.read(length)

        if self.path.startswith("/api/token"):
            payload = json.loads(body.decode("utf-8") or "{}")
            env = payload.get("env", "test")
            if env not in ENVS:
                self._json({"code": 1, "msg": "env 只能是 test 或 prod"}, 400)
                return
            ticket = (payload.get("ticket") or "").strip()
            if not ticket:
                self._json({"code": 1, "msg": "请填写 ticket"}, 400)
                return
            self._json(get_access_token(env, ticket))
            return

        if self.path.startswith("/api/data_upload"):
            payload = json.loads(body.decode("utf-8") or "{}")
            env = payload.get("env", "test")
            if env not in ENVS:
                self._json({"code": 1, "msg": "env 只能是 test 或 prod"}, 400)
                return
            token, error = resolve_token(env, payload)
            if error:
                self._json(error, 400)
                return
            data = payload.get("data")
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except ValueError:
                    self._json({"code": 1, "msg": "JSON 数据格式错误"}, 400)
                    return
            if not isinstance(data, dict):
                self._json({"code": 1, "msg": "缺少实验数据"}, 400)
                return
            data.setdefault("appid", ENVS[env]["appid"])
            url = "%s/open/api/v2/data_upload?access_token=%s" % (
                ENVS[env]["host"],
                urllib.parse.quote(token, safe=""),
            )
            status, text = http_request(
                "POST",
                url,
                json.dumps(data, ensure_ascii=False).encode("utf-8"),
                "application/json",
            )
            self._json(_safe_json(text), 200 if status < 500 else 502)
            return

        if self.path.startswith("/api/report_upload"):
            ctype = self.headers.get("Content-Type") or ""
            if "boundary=" not in ctype:
                self._json({"code": 1, "msg": "请使用 multipart/form-data 上传"}, 400)
                return
            boundary = ctype.split("boundary=", 1)[1].strip().strip('"').encode("utf-8")
            fields = parse_multipart(body, boundary)
            env = (fields.get("env") or "test").strip()
            if env not in ENVS:
                self._json({"code": 1, "msg": "env 只能是 test 或 prod"}, 400)
                return
            upload = fields.get("file")
            if not isinstance(upload, dict) or not upload.get("content"):
                self._json({"code": 1, "msg": "请选择要上传的文件"}, 400)
                return
            if len(upload["content"]) > MAX_FILE:
                self._json({"code": 8, "msg": "数据错误：数据大于5Mb"}, 400)
                return
            origin_id = (fields.get("originId") or "").strip()
            if not origin_id:
                self._json({"code": 1, "msg": "请填写 originId"}, 400)
                return
            filename = upload["filename"]
            if "." not in filename:
                self._json({"code": 1, "msg": "文件名需要带扩展名"}, 400)
                return
            title = (fields.get("title") or os.path.splitext(filename)[0]).strip()
            token, error = resolve_token(env, fields)
            if error:
                self._json(error, 400)
                return
            url = (
                "%s/open/api/v2/attachment_upload?access_token=%s&appid=%s&originId=%s&filename=%s&title=%s"
                % (
                    ENVS[env]["host"],
                    urllib.parse.quote(token, safe=""),
                    ENVS[env]["appid"],
                    urllib.parse.quote(origin_id, safe=""),
                    urllib.parse.quote(filename, safe=""),
                    urllib.parse.quote(title, safe=""),
                )
            )
            status, text = http_request(
                "POST", url, upload["content"], "application/octet-stream"
            )
            self._json(_safe_json(text), 200 if status < 500 else 502)
            return

        self._json({"code": 404, "msg": "not found"}, 404)


def _safe_json(text):
    try:
        return json.loads(text)
    except ValueError:
        return {"code": -1, "msg": text}


def main():
    port = int(os.environ.get("PORT", "5000"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print("upload server: http://127.0.0.1:%d" % port)
    print("测试环境 APPID=%s" % ENVS["test"]["appid"])
    if not ENVS["prod"]["appid"]:
        print("提示：未设置 ILAB_APPID / ILAB_SECRET，正式环境不可用")
    server.serve_forever()


if __name__ == "__main__":
    main()
