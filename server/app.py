# -*- coding: utf-8 -*-
"""十六进制编码服务端：编解码路径上的整批 hex，结果落 SQLite 编码表，
前端按接口看每批编完多长。

路由（仅用 Python 标准库）：
  GET  /                     前端页面 server/static/index.html
  GET  /api/health           服务 / C 内核 / 封送计数 / 编码表汇总
  GET  /api/summary          编码表汇总 + 账本 + 验收报告摘要
  GET  /api/acceptance       artifacts/hex_acceptance.json 原文
  POST /api/encode           整批编码并落表
        body: 原始字节（application/octet-stream）
        或 JSON {"hex": "<原始字节的 hex>"} / {"base64": "..."}
        可选 ?roundtrip=1 编码后立即独立解码校验
  POST /api/decode           hex 串解码回原始字节
        body: ASCII hex 文本（text/plain 或 application/octet-stream）
        或 JSON {"hex": "..."}
  GET  /api/records?limit=N  编码表最近批次（不含完整 hex_text）
  GET  /api/record/<batch_id>  单条完整记录（含 hex_text）

用法：python3 server/app.py [--host 127.0.0.1] [--port 8766] [--db PATH]
      环境变量 HEX_DB 可指定数据库路径。
"""
import argparse
import base64
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))

import perf4  # noqa: E402
import hex_service as hs  # noqa: E402
from hex_db import HexDB  # noqa: E402

STATIC_INDEX = os.path.join(HERE, "static", "index.html")
ACCEPTANCE_JSON = os.path.join(ROOT, "artifacts", "hex_acceptance.json")
DEFAULT_DB = os.path.join(HERE, "data", "hex.db")
MAX_BODY = 256 * 1024 * 1024  # 本地服务：允许十兆级整批（输出 20 MB）

KERNEL_NAMES = {0: "unknown", 1: "scalar", 2: "avx2"}


def _json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def decode_request_bytes(handler, raw):
    """按 Content-Type / JSON 字段把请求体解码成“待编码的原始字节”。"""
    ctype = handler.headers.get("Content-Type", "")
    if "application/json" in ctype.lower():
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ValueError("JSON 体解析失败：%s" % exc)
        if not isinstance(obj, dict):
            raise ValueError("JSON 体必须是对象")
        if obj.get("hex") is not None:
            hx = str(obj["hex"]).strip()
            if len(hx) % 2:
                raise ValueError("hex 长度为奇数")
            try:
                return bytes.fromhex(hx)
            except ValueError:
                raise ValueError("hex 含非法字符")
        if obj.get("base64") is not None:
            try:
                return base64.b64decode(str(obj["base64"]), validate=True)
            except Exception:
                raise ValueError("base64 解码失败")
        raise ValueError("JSON 需要 hex（原始字节的十六进制）或 base64 字段")
    return raw  # 原始字节即线格式


def make_server(db_path=DEFAULT_DB, host="127.0.0.1", port=8766):
    """创建并返回 (httpd, db)；测试用 port=0 让内核分配端口。"""
    db = HexDB(db_path)

    class Handler(BaseHTTPRequestHandler):
        server_version = "HexLab/1.0"

        def log_message(self, fmt, *args):
            sys.stderr.write("[hex-server] %s\n" % (fmt % args))

        def _send_json(self, obj, status=200):
            body = _json_bytes(obj)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, path, ctype):
            try:
                with open(path, "rb") as f:
                    body = f.read()
            except OSError:
                self._send_json({"error": "文件不存在：%s" % path}, status=404)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_body(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if length < 0:
                length = 0
            if length > MAX_BODY:
                raise ValueError("请求体超过 %d 字节上限" % MAX_BODY)
            return self.rfile.read(length) if length else b""

        def _acceptance_summary(self):
            if not os.path.exists(ACCEPTANCE_JSON):
                return {"available": False}
            try:
                with open(ACCEPTANCE_JSON, "r", encoding="utf-8") as f:
                    rep = json.load(f)
                checks = rep.get("checks", [])
                return {
                    "available": True,
                    "all_pass": rep.get("all_pass"),
                    "passed": sum(1 for c in checks if c.get("ok")),
                    "total": len(checks),
                    "generated_at": rep.get("env", {}).get("generated_at"),
                    "path": "artifacts/hex_acceptance.json",
                }
            except Exception as exc:
                return {"available": True, "error": str(exc)}

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            try:
                if path in ("/", "/index.html"):
                    self._send_file(STATIC_INDEX, "text/html; charset=utf-8")
                elif path == "/api/health":
                    calls, inb, outb = perf4.hex_stats()
                    self._send_json({
                        "ok": True,
                        "service": "hex-lab",
                        "kernel": KERNEL_NAMES.get(perf4.hex_kernel_kind(), "unknown"),
                        "kernel_id": perf4.hex_kernel_kind(),
                        "lib": perf4._LIB._name if hasattr(perf4._LIB, "_name") else str(perf4._LIB),
                        "c_stats": {"calls": calls, "input_bytes": inb,
                                    "output_bytes": outb},
                        "ledger": hs.LEDGER.report(),
                        "db": db.summary(),
                        "acceptance": self._acceptance_summary(),
                    })
                elif path == "/api/summary":
                    self._send_json({
                        "db": db.summary(),
                        "ledger": hs.LEDGER.report(),
                        "c_stats": dict(zip(("calls", "input_bytes", "output_bytes"),
                                            perf4.hex_stats())),
                        "acceptance": self._acceptance_summary(),
                        "kernel": KERNEL_NAMES.get(perf4.hex_kernel_kind(), "unknown"),
                    })
                elif path == "/api/acceptance":
                    if os.path.exists(ACCEPTANCE_JSON):
                        self._send_file(ACCEPTANCE_JSON,
                                        "application/json; charset=utf-8")
                    else:
                        self._send_json({"available": False,
                                         "hint": "先运行 make accept-hex"}, status=404)
                elif path == "/api/records":
                    limit = int(qs.get("limit", ["50"])[0])
                    limit = max(1, min(limit, 500))
                    self._send_json({"records": db.recent(limit=limit)})
                elif path.startswith("/api/record/"):
                    batch_id = path[len("/api/record/"):]
                    row = db.get_batch(batch_id)
                    if row is None:
                        self._send_json({"error": "批次不存在"}, status=404)
                    else:
                        self._send_json({"record": row})
                else:
                    self._send_json({"error": "未知路由：%s" % path}, status=404)
            except Exception as exc:  # noqa: BLE001
                self._send_json({"error": "%s: %s" % (type(exc).__name__, exc)},
                                status=500)

        def do_POST(self):
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            try:
                raw_body = self._read_body()
                if path == "/api/encode":
                    data = decode_request_bytes(self, raw_body)
                    do_rt = qs.get("roundtrip", ["0"])[0] in ("1", "true", "yes")
                    result = hs.encode_batch(data, check_roundtrip=do_rt)
                    db_id = db.record_batch(result)
                    result["db_id"] = db_id
                    self._send_json(result, status=200)
                elif path == "/api/decode":
                    ctype = self.headers.get("Content-Type", "")
                    if "application/json" in ctype.lower():
                        obj = json.loads(raw_body.decode("utf-8"))
                        text = str(obj.get("hex", ""))
                    else:
                        text = raw_body.decode("ascii", errors="strict").strip()
                    try:
                        recovered = perf4.hex_decode(text)
                    except ValueError as exc:
                        self._send_json({"error": str(exc)}, status=400)
                        return
                    self._send_json({
                        "input_hex_len": len(text),
                        "length": len(recovered),
                        "raw_hex": recovered.hex(),
                        "roundtrip_matches": recovered == bytes.fromhex(text.strip()),
                    })
                else:
                    self._send_json({"error": "未知路由：%s" % path}, status=404)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=400)
            except Exception as exc:  # noqa: BLE001
                self._send_json({"error": "%s: %s" % (type(exc).__name__, exc)},
                                status=500)

    httpd = ThreadingHTTPServer((host, port), Handler)
    return httpd, db


def main():
    parser = argparse.ArgumentParser(description="Hex 编码服务（ctypes + AVX2 + SQLite）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--db", default=os.environ.get("HEX_DB", DEFAULT_DB))
    args = parser.parse_args()

    httpd, db = make_server(args.db, args.host, args.port)
    # 预热 ctypes 调用路径、内核分发与同档分配器，避免首个真实批次承担冷启动。
    perf4.hex_encode(bytes(4800))
    print("hex-lab 服务：http://%s:%d  （DB: %s，内核: %s）"
          % (args.host, args.port, args.db,
             KERNEL_NAMES.get(perf4.hex_kernel_kind(), "unknown")), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.shutdown()
        httpd.server_close()
        db.close()


if __name__ == "__main__":
    main()
