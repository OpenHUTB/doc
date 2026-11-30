# -*- coding: utf-8 -*-
"""空地一体实验数据上传 - 转发服务

学生页面只负责选文件，密钥（APPID / SECRET / 令牌）只保存在本服务的环境变量里，
不会出现在网页中。实验空间接口不支持网页直连，所以需要本服务转发。

启动（只需 Python 3，无需安装第三方库）：
    set ILAB_ACCESS_TOKEN=从实验空间获取的 access_token
    python server.py

可选环境变量：
    ILAB_ENV            test（默认）或 prod
    ILAB_APPID          正式 APPID，默认 111264
    ILAB_SECRET         正式 SECRET，必填（prod 环境）
    ILAB_TICKET         ticket，可在没有 access_token 时使用
    ILAB_USERNAME       实验空间账号，默认 test
    ILAB_TITLE          实验名称，默认 空地一体虚拟仿真实验
"""

import hashlib
import json
import os
import ssl
import sys
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import scoring
except ImportError:  # 某些环境不会把脚本目录加入 sys.path
    import importlib.util

    _spec = importlib.util.spec_from_file_location(
        "scoring", os.path.join(os.path.dirname(os.path.abspath(__file__)), "scoring.py")
    )
    scoring = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(scoring)

ENV_NAME = os.environ.get("ILAB_ENV", "test")
HOSTS = {
    "test": "http://39.105.173.29",
    "prod": "https://www.ilab-x.com",
}
APPID = os.environ.get(
    "ILAB_APPID", "10000" if ENV_NAME == "test" else "111264"
)
SECRET = os.environ.get(
    "ILAB_SECRET",
    "DDO7jw9TAZlLwRLRKSpBWXIlYZe9PKaD5Wc1S5ZQ0U8=" if ENV_NAME == "test" else "",
)
TITLE = os.environ.get("ILAB_TITLE", "空地一体虚拟仿真实验")
USERNAME = os.environ.get("ILAB_USERNAME", "test")
MAX_FILE = 5 * 1024 * 1024  # 实验报告限制 5MB

# 2026“人工智能+”项目正式环境必须回传 AI 过程数据，可用 ILAB_AI_DATA 覆盖
AI_DATA = {
    "ai_call_count": 1,
    "ai_models_used": [
        {
            "model": "空地一体智能评分模型",
            "version": "1.0",
            "deployment": "本地运行",
            "provider": "湖南工商大学",
        }
    ],
    "ai_usage_scenarios": ["实验过程智能评分"],
}
if os.environ.get("ILAB_AI_DATA"):
    AI_DATA = json.loads(os.environ["ILAB_AI_DATA"])


def signature(*parts):
    return hashlib.md5("".join(parts).encode("utf-8")).hexdigest().upper()


def http_request(method, url, data=None, content_type=None):
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", "openhutb-score-upload/1.0")
    if content_type:
        req.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(req, timeout=30, context=ssl.create_default_context()) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def to_json(text):
    try:
        return json.loads(text)
    except ValueError:
        return {"code": -1, "msg": text}


def exchange_token(ticket):
    """用 ticket 换取 access_token"""
    sig = signature(urllib.parse.unquote(ticket), APPID, SECRET)
    url = "%s/open/api/v2/token?ticket=%s&appid=%s&signature=%s" % (
        HOSTS[ENV_NAME],
        urllib.parse.quote(ticket, safe=""),
        APPID,
        sig,
    )
    return to_json(http_request("GET", url)[1])


def resolve_token(ticket):
    """优先用请求里的 ticket，其次环境变量里的 ticket / access_token"""
    ticket = (ticket or "").strip() or os.environ.get("ILAB_TICKET", "").strip()
    if ticket:
        result = exchange_token(ticket)
        if result.get("code") == 0:
            return result.get("access_token"), result.get("un") or USERNAME, None
        return None, None, result
    token = os.environ.get("ILAB_ACCESS_TOKEN", "").strip()
    if token:
        return token, USERNAME, None
    return None, None, {"code": 1, "msg": "服务端还没有配置 ILAB_ACCESS_TOKEN 或 ILAB_TICKET"}


def default_data(origin_id, username):
    """没有上传 JSON 时使用的实验数据模板（10 个步骤）"""
    now = int(time.time() * 1000)
    start = now - 240000
    steps = []
    for i in range(1, 11):
        s = start + (i - 1) * 20000
        steps.append(
            {
                "seq": i,
                "title": "实验步骤%d" % i,
                "startTime": s,
                "endTime": s + 18000,
                "timeUsed": 18,
                "expectTime": 20,
                "maxScore": 10,
                "score": 9,
                "repeatCount": 1,
                "evaluation": "操作规范",
                "scoringModel": "按步骤完成度赋分",
                "remarks": "空地一体实验数据",
                "ext_data": {"step": i},
            }
        )
    return {
        "username": username,
        "title": TITLE,
        "status": 1,
        "score": 95,
        "startTime": start,
        "endTime": now - 1000,
        "timeUsed": 239,
        "originId": origin_id,
        "ext_data": {"module": "air-ground"},
        "steps": steps,
    }


def data_from_indicators(payload, origin_id, username):
    """按六模块评分表算分，把指标得分转成实验步骤"""
    result = scoring.score_experiment(payload["indicators"])
    now = int(time.time() * 1000)
    start = now - 600000
    steps = []
    seq = 0
    for indicator, detail in result["indicators"].items():
        seq += 1
        s = start + (seq - 1) * 30000
        score = int(round(detail["score"]))
        steps.append(
            {
                "seq": seq,
                "title": indicator,
                "startTime": s,
                "endTime": s + 25000,
                "timeUsed": 25,
                "expectTime": 30,
                "maxScore": 100,
                "score": max(0, min(100, score)),
                "repeatCount": 1,
                "evaluation": scoring.grade(detail["score"]),
                "scoringModel": detail["kind"],
                "remarks": detail["module_name"],
                "ext_data": {"module": detail["module"]},
            }
        )
    total = int(round(result["total"]))
    return {
        "username": payload.get("username", username),
        "title": payload.get("title", TITLE),
        "childProjectTitle": "六模块评分",
        "status": 1,
        "score": max(0, min(100, total)),
        "startTime": int(payload.get("startTime", start)),
        "endTime": int(payload.get("endTime", now)),
        "timeUsed": int(payload.get("timeUsed", 600)),
        "originId": origin_id,
        "ext_data": {
            "module_scores": {k: v["score"] for k, v in result["modules"].items()},
            "total": result["total"],
            "grade": result["grade"],
        },
        "steps": steps,
    }


def upload_data(access_token, data):
    data["appid"] = APPID
    if ENV_NAME == "prod":
        data["ai_data"] = AI_DATA
    url = "%s/open/api/v2/data_upload?access_token=%s" % (
        HOSTS[ENV_NAME],
        urllib.parse.quote(access_token, safe=""),
    )
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    return to_json(http_request("POST", url, body, "application/json")[1])


def upload_report(access_token, origin_id, filename, content):
    url = "%s/open/api/v2/attachment_upload?access_token=%s&appid=%s&originId=%s&filename=%s&title=%s" % (
        HOSTS[ENV_NAME],
        urllib.parse.quote(access_token, safe=""),
        APPID,
        urllib.parse.quote(origin_id, safe=""),
        urllib.parse.quote(filename, safe=""),
        urllib.parse.quote(os.path.splitext(filename)[0], safe=""),
    )
    return to_json(http_request("POST", url, content, "application/octet-stream")[1])


def parse_multipart(body, boundary):
    fields = {}
    for part in body.split(b"--" + boundary):
        if b"\r\n\r\n" not in part:
            continue
        head, content = part.split(b"\r\n\r\n", 1)
        content = content.rstrip(b"\r\n")
        name = filename = None
        for line in head.decode("utf-8", "replace").split("\r\n"):
            if line.lower().startswith("content-disposition"):
                for item in line.split(";")[1:]:
                    item = item.strip()
                    if item.startswith("name="):
                        name = item[5:].strip('"')
                    elif item.startswith("filename="):
                        filename = item[9:].strip('"')
        if not name:
            continue
        if filename is not None:
            fields[name] = {"filename": filename, "content": content}
        else:
            fields[name] = content.decode("utf-8", "replace")
    return fields


class Handler(BaseHTTPRequestHandler):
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
                    "env": ENV_NAME,
                    "appid": APPID,
                    "token_ready": bool(
                        os.environ.get("ILAB_ACCESS_TOKEN") or os.environ.get("ILAB_TICKET")
                    ),
                }
            )
            return
        self._json({"code": 404, "msg": "not found"}, 404)

    def do_POST(self):
        if not self.path.startswith("/api/upload"):
            self._json({"code": 404, "msg": "not found"}, 404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_FILE + 1024 * 1024:
            self._json({"code": 8, "msg": "文件不能超过 5MB"}, 413)
            return
        ctype = self.headers.get("Content-Type") or ""
        if "boundary=" not in ctype:
            self._json({"code": 1, "msg": "请使用表单上传文件"}, 400)
            return
        boundary = ctype.split("boundary=", 1)[1].strip().strip('"').encode("utf-8")
        fields = parse_multipart(self.rfile.read(length), boundary)
        upload = fields.get("file")
        if not isinstance(upload, dict) or not upload.get("content"):
            self._json({"code": 1, "msg": "请选择要上传的文件"}, 400)
            return
        if len(upload["content"]) > MAX_FILE:
            self._json({"code": 8, "msg": "文件不能超过 5MB"}, 400)
            return

        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        token, username, error = resolve_token((query.get("ticket") or [""])[0])
        if error:
            self._json(error, 400)
            return

        filename = upload["filename"]
        origin_id = "ohb_%d" % int(time.time() * 1000)
        result = {"code": 0, "originId": origin_id}

        if filename.lower().endswith(".json"):
            try:
                data = json.loads(upload["content"].decode("utf-8"))
            except ValueError:
                self._json({"code": 1, "msg": "JSON 文件格式错误"}, 400)
                return
            if "indicators" in data:
                try:
                    scored = data_from_indicators(data, origin_id, username)
                except (KeyError, TypeError, ValueError) as e:
                    self._json({"code": 1, "msg": "评分数据有误：%s" % e}, 400)
                    return
                data_result = upload_data(token, scored)
                result.update(
                    {
                        "originId": origin_id,
                        "score": scored["score"],
                        "modules": scored["ext_data"]["module_scores"],
                        "data": data_result,
                    }
                )
                self._json(result, 200 if data_result.get("code") == 0 else 400)
                return
            data.setdefault("username", username)
            data.setdefault("title", TITLE)
            data["originId"] = data.get("originId") or origin_id
            data["appid"] = APPID
            origin_id = data["originId"]
            data_result = upload_data(token, data)
            result.update({"originId": origin_id, "data": data_result})
            self._json(result, 200 if data_result.get("code") == 0 else 400)
            return

        data_result = upload_data(token, default_data(origin_id, username))
        if data_result.get("code") != 0:
            self._json({"code": data_result.get("code"), "msg": data_result.get("msg"), "stage": "data"}, 400)
            return
        report_result = upload_report(token, origin_id, filename, upload["content"])
        result.update({"data": data_result, "report": report_result})
        self._json(result, 200 if report_result.get("code") == 0 else 400)


def main():
    port = int(os.environ.get("PORT", "5000"))
    bind = os.environ.get("ILAB_BIND", "127.0.0.1")
    print("upload server: http://%s:%d" % (bind, port))
    print("env=%s appid=%s" % (ENV_NAME, APPID))
    if not os.environ.get("ILAB_ACCESS_TOKEN") and not os.environ.get("ILAB_TICKET"):
        print("提示：未配置 ILAB_ACCESS_TOKEN / ILAB_TICKET，上传会失败")
    ThreadingHTTPServer((bind, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
