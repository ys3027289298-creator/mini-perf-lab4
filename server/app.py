# -*- coding: utf-8 -*-
"""位图内存账目 HTTP 服务（仅用 Python 标准库）。

路由：
  GET  /                       前端看板 server/static/index.html
  GET  /api/health             健康检查 + 绑定的原生库 + FFI 调用计数
  GET  /api/images             账目表全部行 + 汇总
  GET  /api/images/<image_id> 单张图账目
  POST /api/images             记账：
                                 - application/json: {"image_id", "nbits"?,
                                   "bitmap_b64"}
                                 - 原始字节流 + X-Image-Id（或 ?image_id=），
                                   X-Nbits 可选（缺省=字节数*8）
  POST /api/demo/seed          写入确定性演示数据
  GET  /api/gate-report        读取 bench/bitmap_tiers.py 产出的闸门报告

默认只监听 127.0.0.1；``make serve`` 会带 --seed 启动。
"""
import argparse
import base64
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SERVER_DIR)
STATIC_DIR = os.path.join(SERVER_DIR, "static")
GATE_REPORT = os.path.join(ROOT_DIR, "artifacts", "bitmap_gate_report.json")

try:  # 作为包导入（tests / 其他模块）
    from . import accounting
except ImportError:  # 直接 python3 server/app.py 运行
    sys.path.insert(0, SERVER_DIR)
    import accounting

import perf4  # noqa: E402

MAX_BODY_BYTES = 256 * 1024 * 1024  # 允许 100 MiB 位图（JSON+base64 约 134 MiB）


def build_handler(db_path: str):
    class AccountingHandler(BaseHTTPRequestHandler):
        server_version = "BitmapAccounting/1.0"

        # ---- 工具 ----
        def _send_json(self, obj, status: int = 200) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, path: str, content_type: str) -> None:
            try:
                with open(path, "rb") as f:
                    body = f.read()
            except OSError:
                self._send_json({"error": "not found", "path": path}, 404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_body(self) -> bytes | None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length > MAX_BODY_BYTES:
                self._send_json({"error": "body too large",
                                 "max_bytes": MAX_BODY_BYTES}, 413)
                return None
            return self.rfile.read(length) if length else b""

        def log_message(self, fmt, *args):
            sys.stderr.write("[accounting] %s - %s\n" % (self.address_string(),
                                                          fmt % args))

        # ---- GET ----
        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                if path == "/api/health":
                    self._send_json({
                        "ok": True,
                        "lib": perf4._LIB_PATH,
                        "ffi_call_count": perf4.ffi_call_count(),
                        "db": db_path,
                    })
                elif path == "/api/images":
                    images = accounting.list_images(db_path)
                    self._send_json({"images": images,
                                     "summary": accounting.summary(db_path)})
                elif path.startswith("/api/images/"):
                    image_id = path[len("/api/images/"):]
                    row = accounting.get_image(db_path, image_id)
                    if row is None:
                        self._send_json({"error": "image not found",
                                         "image_id": image_id}, 404)
                    else:
                        self._send_json(row)
                elif path == "/api/gate-report":
                    if os.path.exists(GATE_REPORT):
                        with open(GATE_REPORT, "rb") as f:
                            body = f.read()
                        self.send_response(200)
                        self.send_header("Content-Type",
                                          "application/json; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    else:
                        self._send_json({"error": "gate report missing; "
                                                  "run `make verify`"}, 404)
                elif path in ("/", "/index.html"):
                    self._send_file(os.path.join(STATIC_DIR, "index.html"),
                                    "text/html; charset=utf-8")
                elif path == "/favicon.ico":
                    self.send_response(204)
                    self.end_headers()
                else:
                    self._send_json({"error": "not found", "path": path}, 404)
            except Exception as exc:  # 服务端兜底，不把栈抛给客户端
                self._send_json({"error": "internal", "detail": repr(exc)}, 500)

        # ---- POST ----
        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            try:
                if path == "/api/demo/seed":
                    rows = accounting.seed_demo(db_path)
                    self._send_json({"seeded": len(rows), "images": rows}, 201)
                    return

                if path != "/api/images":
                    self._send_json({"error": "not found", "path": path}, 404)
                    return

                ctype = (self.headers.get("Content-Type", "") or "").lower()
                if "application/json" in ctype:
                    raw = self._read_body()
                    if raw is None:
                        return
                    payload = json.loads(raw.decode("utf-8"))
                    image_id = payload.get("image_id")
                    nbits = payload.get("nbits")
                    b64 = payload.get("bitmap_b64", "")
                    try:
                        bm = base64.b64decode(b64, validate=True)
                    except Exception:
                        self._send_json({"error": "bitmap_b64 不是合法 base64"}, 400)
                        return
                    if nbits is not None:
                        nbits = int(nbits)
                    row = accounting.record_image(db_path, image_id, bm, nbits,
                                                  source="json-api")
                else:
                    bm = self._read_body()
                    if bm is None:
                        return
                    image_id = self.headers.get("X-Image-Id") or \
                        (query.get("image_id", [None])[0])
                    nbits_h = self.headers.get("X-Nbits") or \
                        query.get("nbits", [None])[0]
                    nbits = int(nbits_h) if nbits_h else None
                    row = accounting.record_image(db_path, image_id, bm, nbits,
                                                  source="raw-upload")
                self._send_json({"ok": True, "image": row}, 201)
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self._send_json({"error": "bad request", "detail": str(exc)}, 400)
            except Exception as exc:
                self._send_json({"error": "internal", "detail": repr(exc)}, 500)

    return AccountingHandler


def build_server(db_path: str, host: str, port: int) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((host, port), build_handler(db_path))
    httpd.daemon_threads = True
    return httpd


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="位图内存账目服务")
    ap.add_argument("--db", default=accounting.DEFAULT_DB,
                    help="SQLite 账目库路径（默认 data/accounting.db）")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--seed", action="store_true", help="启动时写入演示数据")
    args = ap.parse_args(argv)

    accounting.connect(args.db).close()  # 确保表已建好
    if args.seed:
        rows = accounting.seed_demo(args.db)
        print(f"[accounting] 已播种 {len(rows)} 张演示位图账目 -> {args.db}")

    httpd = build_server(args.db, args.host, args.port)
    print(f"[accounting] 位图账目服务: http://{args.host}:{args.port}  db={args.db}")
    print("[accounting] 接口: GET /api/images  POST /api/images  "
          "POST /api/demo/seed  GET /api/gate-report")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[accounting] 收到中断，退出")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
