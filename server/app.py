# -*- coding: utf-8 -*-
"""校验服务端：编解码路径上的 CRC32，结果落 SQLite 校验表，前端按接口看每块的值。

路由（仅用 Python 标准库）：
  GET  /                     前端页面 server/static/index.html
  GET  /api/health           服务 / C 内核 / 封送账本 / 库路径
  GET  /api/summary          校验表汇总 + 封送计数 + 八条验收报告摘要
  GET  /api/acceptance       artifacts/checksum_acceptance.json 原文
  POST /api/checksum         整段一个值
        body: 原始字节（application/octet-stream）
        或 JSON {"hex": "..."} / {"base64": "..."}
  POST /api/blocks           整批分块，一次 C 调用拿全部块值并逐块落表
        body: 同上；block_size 取 JSON 字段或 ?block_size=（默认 4096）
  GET  /api/blocks?limit=N   校验表中最近的每块值
  GET  /api/records?limit=N  最近的整批记录

用法：python3 server/app.py [--host 127.0.0.1] [--port 8765] [--db PATH]
      环境变量 CHECKSUM_DB 可指定数据库路径。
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
import checksum_service as cs  # noqa: E402
from checksum_db import ChecksumDB  # noqa: E402

STATIC_INDEX = os.path.join(HERE, "static", "index.html")
ACCEPTANCE_JSON = os.path.join(ROOT, "artifacts", "checksum_acceptance.json")
DEFAULT_DB = os.path.join(HERE, "data", "checksum.db")
MAX_BODY = 256 * 1024 * 1024  # 本地服务：允许百兆级整批


def _json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def _decode_body(handler, raw):
    """按 Content-Type / JSON 字段把请求体解码成字节；失败抛 ValueError。"""
    ctype = handler.headers.get("Content-Type", "")
    if "application/json" in ctype.lower():
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ValueError("JSON 体解析失败：%s" % exc)
        if not isinstance(obj, dict):
            raise ValueError("JSON 体必须是对象")
        if "hex" in obj and obj["hex"] is not None:
            hx = str(obj["hex"]).strip()
            if len(hx) % 2:
                raise ValueError("hex 长度为奇数")
            try:
                return bytes.fromhex(hx)
            except ValueError:
                raise ValueError("hex  含非法字符")
        if "base64" in obj and obj["base64"] is not None:
            try:
                return base64.b64decode(str(obj["base64"]), validate=True)
            except Exception:
                raise ValueError("base64 解码失败")
        raise ValueError("JSON 需要 hex 或 base64 字段")
    return raw  # 原始字节即线格式


def make_handler(db):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ChecksumLab/1.0"

        def log_message(self, fmt, *args):
            sys.stderr.write("[checksum-server] %s\n" % (fmt % args))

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

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            try:
                if path in ("/", "/index.html"):
                    self._send_file(STATIC_INDEX, "text/html; charset=utf-8")
                elif path == "/api/health":
                    batches, nbytes, bb, bv = perf4.crc32_stats()
                    self._send_json({
                        "ok": True,
                        "lib": getattr(perf4._LIB, "_name", str(perf4._LIB)),
                        "kernel": "crc32-table-256-const",
                        "c_stats": {"whole_calls": batches, "whole_bytes": nbytes,
                                    "block_calls": bb, "block_values": bv},
                        "ledger": cs.LEDGER.report(),
                        "db": db.summary(),
                    })
                elif path == "/api/summary":
                    report = {"db": db.summary(),
                              "ledger": cs.LEDGER.report()}
                    if os.path.exists(ACCEPTANCE_JSON):
                        try:
                            with open(ACCEPTANCE_JSON, "r", encoding="utf-8") as f:
                                acc = json.load(f)
                            report["acceptance"] = {
                                "all_pass": acc.get("all_pass"),
                                "generated_at": acc.get("generated_at"),
                                "checks": [{"id": c.get("id"), "name": c.get("name"),
                                            "ok": c.get("ok"), "detail": c.get("detail")}
                                           for c in acc.get("checks", [])],
                                "tiers": acc.get("tiers", []),
                            }
                        except Exception as exc:
                            report["acceptance_error"] = str(exc)
                    else:
                        report["acceptance"] = None
                    self._send_json(report)
                elif path == "/api/acceptance":
                    self._send_file(ACCEPTANCE_JSON, "application/json; charset=utf-8")
                elif path == "/api/blocks":
                    limit = int(qs.get("limit", ["100"])[0])
                    self._send_json({"blocks": db.recent_blocks(max(1, min(limit, 1000)))})
                elif path == "/api/records":
                    limit = int(qs.get("limit", ["50"])[0])
                    self._send_json({"records": db.recent_records(max(1, min(limit, 500)))})
                else:
                    self._send_json({"error": "未知路径：%s" % path}, status=404)
            except Exception as exc:  # noqa: BLE001 - 接口边界统一兜底
                self._send_json({"error": "%s: %s" % (type(exc).__name__, exc)}, status=500)

        def do_POST(self):
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            try:
                raw = self._read_body()
                data = _decode_body(self, raw)
                if path == "/api/checksum":
                    result = cs.checksum(data)
                    db.record_whole(result["batch_id"], result["length"],
                                    result["value"], result["elapsed_ms"],
                                    result["marshal_crossings"])
                    self._send_json(result)
                elif path == "/api/blocks":
                    bs = 4096
                    if "block_size" in qs:
                        bs = int(qs["block_size"][0])
                    ctype = self.headers.get("Content-Type", "")
                    if "application/json" in ctype.lower():
                        try:
                            obj = json.loads(raw.decode("utf-8"))
                            if isinstance(obj, dict) and obj.get("block_size"):
                                bs = int(obj["block_size"])
                        except Exception:
                            pass
                    if not (1 <= bs <= MAX_BODY):
                        raise ValueError("block_size 超出允许范围")
                    result = cs.checksum_blocks(data, bs)
                    db.record_blocks(
                        result["batch_id"], result["length"], result["block_size"],
                        [(b["index"], b["offset"], b["length"], b["value"])
                         for b in result["blocks"]],
                        result["elapsed_ms"], result["marshal_crossings"])
                    self._send_json(result)
                else:
                    self._send_json({"error": "未知路径：%s" % path}, status=404)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=400)
            except Exception as exc:  # noqa: BLE001
                self._send_json({"error": "%s: %s" % (type(exc).__name__, exc)}, status=500)

    return Handler


def make_server(db_path=None, host="127.0.0.1", port=0):
    db_path = db_path or os.environ.get("CHECKSUM_DB") or DEFAULT_DB
    db = ChecksumDB(db_path)
    handler = make_handler(db)
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    return httpd, db


def main(argv=None):
    parser = argparse.ArgumentParser(description="CRC32 校验服务端")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    parser.add_argument("--db", default=None)
    args = parser.parse_args(argv)
    httpd, db = make_server(args.db, args.host, args.port)
    host, port = httpd.server_address[:2]
    print("checksum server on http://%s:%d  db=%s" % (host, port, db.path), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        db.close()


if __name__ == "__main__":
    main()
