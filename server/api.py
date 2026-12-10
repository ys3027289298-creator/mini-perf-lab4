# -*- coding: utf-8 -*-
"""
标准库实现的 HTTP API，前端按接口看每批解完多长。

  GET  /                 前端页面（静态 index.html）
  POST /api/decode       解码一批；body 为 {"data": "<hex 字符串>"}
  GET  /api/batches      最近批次（含每批 elapsed_us）
  GET  /api/stats        汇总统计

仅用标准库，启动： python3 server/api.py [--db PATH] [--port 8000]
"""
import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from server.codec import HexCodecService

_HERE = os.path.dirname(os.path.abspath(__file__))
_STATIC = os.path.join(_HERE, "static", "index.html")
_MAX_BODY = 32 * 1024 * 1024          # 单请求体上限 32MB


class Handler(BaseHTTPRequestHandler):
    service = None                     # 由 main 注入

    def _send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(_STATIC, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/batches":
            self._send_json({"batches": self.service.list_batches()})
        elif self.path == "/api/stats":
            self._send_json(self.service.stats())
        else:
            self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        if self.path != "/api/decode":
            self._send_json({"error": "not found"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length <= 0 or length > _MAX_BODY:
                self._send_json({"error": "bad content length"}, 400)
                return
            raw = self.rfile.read(length)
            req = json.loads(raw.decode("utf-8"))
            data = req["data"]
            if not isinstance(data, str):
                raise ValueError("data must be string")
        except (ValueError, KeyError, json.JSONDecodeError) as e:
            self._send_json({"error": f"bad request: {e}"}, 400)
            return
        self._send_json(self.service.decode_batch(data))

    def log_message(self, fmt, *args):
        sys.stderr.write("[api] " + fmt % args + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.join(_HERE, "..", "build", "hex.db"))
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()

    service = HexCodecService(args.db)
    Handler.service = service
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"hex codec API on http://{args.host}:{args.port}  (path={service.path})")
    print(f"db: {os.path.abspath(args.db)}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        service.close()


if __name__ == "__main__":
    main()
