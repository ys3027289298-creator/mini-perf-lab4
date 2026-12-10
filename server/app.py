# -*- coding: utf-8 -*-
"""字节序翻转服务端：序列化路径 + 数据库序列化表 + 前端接口。

路由：
  GET  /                        前端页面 server/static/index.html
  GET  /api/health              服务 / C 内核 / 两张序列化表 / 门槛 / 封送账本
  GET  /api/summary             四档验收点（serialization 表最近 acceptance 行）
  GET  /api/batches?limit=N     最近批次（前端表格）
  GET  /api/values?batch_id=..  某批次每个值翻转前后（前端逐值表）
  POST /api/serialization/flip  JSON {"values":[int,...]}
                                或 {"n":1000000,"pattern":"mixed|zero|ones|alt|boundary|negative","seed":..}
                                整批 bswap32（一次 C 调用、两次封送），
                                逐值结果写 serialization_value，汇总写 serialization，
                                库侧 serialization 表记一行。
  POST /api/serialization/wire  请求体为打包 uint32 字节（?enc=le32 默认）
                                或 hex 文本（?enc=hex）；逐 4 字节组翻转
                                （LE<->BE 序列化线序）；?format=raw 直接回翻转字节流。

仅用 Python 标准库。用法：python3 server/app.py [--host 127.0.0.1] [--port 18766]
测试用随机端口 + 临时库（见 tests/test_server.py）。选 18766 以避开本机其它
并发任务常用的 8765/8766 端口；可用 --port 或 PORT 环境变量覆盖。
"""
import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))
sys.path.insert(0, os.path.join(ROOT, "bench"))

import perf4  # noqa: E402
import bswap_ref as ref  # noqa: E402
import serialization_db as sdb  # noqa: E402
import serialization_service as svc  # noqa: E402
import bswap_report as report  # noqa: E402

STATIC_INDEX = os.path.join(HERE, "static", "index.html")
MAX_BODY = 64 * 1024 * 1024
MAX_JSON_VALUES = 20_000
MAX_GEN_N = 2_000_000
PATTERNS = ("mixed", "zero", "ones", "alt", "boundary", "negative")


def json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class BswapHandler(BaseHTTPRequestHandler):
    server_version = "BswapSerialization/1.0"
    protocol_version = "HTTP/1.1"  # 所有响应都带 Content-Length，可安全 keep-alive

    # ---- 基础响应 ----
    def _send_json(self, obj, status=200):
        body = json_bytes(obj)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, body, content_type, status=200, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length > MAX_BODY:
            raise ValueError("请求体超过 %d 字节上限" % MAX_BODY)
        return self.rfile.read(length) if length else b""

    def log_message(self, fmt, *args):
        sys.stderr.write("[bswap-server] %s - %s\n"
                         % (self.address_string(), fmt % args))

    # ---- GET ----
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        try:
            if path in ("/", "/index.html"):
                self._serve_index()
            elif path == "/api/health":
                self._health()
            elif path == "/api/summary":
                self._summary()
            elif path == "/api/batches":
                self._batches(query)
            elif path == "/api/values":
                self._values(query)
            elif path == "/favicon.ico":
                self._send_bytes(b"", "image/x-icon", status=204)
            else:
                self._send_json({"error": "not found", "path": path}, status=404)
        except ValueError as e:
            self._send_json({"error": str(e)}, status=400)
        except Exception as e:  # 接口不允许异常打成连接重置
            self._send_json({"error": "%s: %s" % (type(e).__name__, e)},
                            status=500)

    def _serve_index(self):
        if not os.path.exists(STATIC_INDEX):
            self._send_json({"error": "前端页面缺失: %s" % STATIC_INDEX}, 500)
            return
        with open(STATIC_INDEX, "rb") as f:
            body = f.read()
        self._send_bytes(body, "text/html; charset=utf-8")

    def _health(self):
        conn = sdb.connect()
        try:
            counts = sdb.counts(conn)
        finally:
            conn.close()
        self._send_json({
            "ok": True,
            "service": "bswap-serialization",
            "kernel": perf4.bswap32_kernel_name(),
            "fast_path": perf4.bswap32_fast_path(),
            "main_db": sdb.DB_PATH,
            "lib_ledger_db": svc.LEDGER_DB_PATH,
            "db_counts": counts,
            "ledger": svc.LEDGER.report(),
            "gates": {"batch_1m_ms": ref.BATCH_LIMIT_1M_MS,
                      "single_ns": ref.SINGLE_LIMIT_NS,
                      "speedup_x": ref.SPEEDUP_LIMIT_X,
                      "scale_sizes": ref.SCALE_SIZES,
                      "scenario_single_ns": ref.SCENARIO_SINGLE_NS},
        })

    def _summary(self):
        conn = sdb.connect()
        try:
            points = [report.row_to_api(r)
                      for r in sdb.latest_scale_points(conn, "acceptance", "mixed")]
        finally:
            conn.close()
        self._send_json({"algo": "bswap32",
                         "gates": {"batch_1m_ms": ref.BATCH_LIMIT_1M_MS,
                                   "single_ns": ref.SINGLE_LIMIT_NS,
                                   "speedup_x": ref.SPEEDUP_LIMIT_X},
                         "points": points})

    def _batches(self, query):
        limit = int(query.get("limit", ["50"])[0])
        limit = max(1, min(limit, 500))
        source = query.get("source", [None])[0]
        conn = sdb.connect()
        try:
            rows = [report.row_to_api(r)
                    for r in sdb.recent(conn, limit=limit, source=source)]
        finally:
            conn.close()
        self._send_json({"batches": rows})

    def _values(self, query):
        batch_id = query.get("batch_id", [""])[0]
        if not batch_id:
            raise ValueError("缺少 batch_id")
        limit = max(1, min(int(query.get("limit", ["5000"])[0]), 20000))
        conn = sdb.connect()
        try:
            rows = sdb.get_values(conn, batch_id, limit=limit)
        finally:
            conn.close()
        self._send_json({"batch_id": batch_id, "values": rows, "count": len(rows)})

    # ---- POST ----
    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        try:
            body = self._read_body()
            if path == "/api/serialization/flip":
                self._handle_flip(body)
            elif path == "/api/serialization/wire":
                self._handle_wire(body, query)
            else:
                self._send_json({"error": "not found", "path": path}, status=404)
        except ValueError as e:
            self._send_json({"error": str(e)}, status=400)
        except Exception as e:
            self._send_json({"error": "%s: %s" % (type(e).__name__, e)},
                            status=500)

    def _handle_flip(self, body):
        try:
            payload = json.loads(body.decode("utf-8")) if body else {}
        except (ValueError, UnicodeDecodeError):
            raise ValueError("请求体必须是 JSON")
        if not isinstance(payload, dict):
            raise ValueError("JSON 顶层必须是对象")

        if "values" in payload:
            values = payload["values"]
            if not isinstance(values, list) or not all(
                    isinstance(v, int) and not isinstance(v, bool) for v in values):
                raise ValueError("values 必须是整数数组")
            if len(values) > MAX_JSON_VALUES:
                raise ValueError("values 最多 %d 个" % MAX_JSON_VALUES)
            pattern = str(payload.get("pattern", "json-values"))
            result = svc.flip_batch(
                values, source="server", pattern=pattern,
                store_values=True, value_limit=MAX_JSON_VALUES)
        else:
            n = int(payload.get("n", 0))
            if n <= 0 or n > MAX_GEN_N:
                raise ValueError("n 需在 1..%d 之间" % MAX_GEN_N)
            pattern = str(payload.get("pattern", "mixed"))
            if pattern not in PATTERNS:
                raise ValueError("未知 pattern: %r（可选 %s）"
                                  % (pattern, "/".join(PATTERNS)))
            seed = int(payload.get("seed", ref.SEED))
            words = ref.gen_words(n, pattern, seed)
            result = svc.flip_batch(
                words, source="server", pattern=pattern,
                store_values=True, value_limit=2000)
            # 大批次不回全量逐值，只回落库的前 2000 行预览
            result["values"] = result["values"][:2000]
            result["values_truncated"] = n > 2000

        self._send_json(result, status=200)

    def _handle_wire(self, body, query):
        enc = query.get("enc", ["le32"])[0].lower()
        fmt = query.get("format", ["json"])[0].lower()
        if enc == "hex":
            text = b"".join(body.split())
            try:
                raw = perf4.hex_decode(text)
            except ValueError as e:
                raise ValueError("hex 解码失败: %s" % e)
            pattern = "hex-wire"
        elif enc == "le32":
            if len(body) % 4 != 0:
                raise ValueError("uint32 线格式要求字节数是 4 的倍数")
            raw = body
            pattern = "le32-wire"
        else:
            raise ValueError("enc 仅支持 le32 / hex")

        result, flipped = svc.flip_wire_bytes(
            raw, source="codec", pattern=pattern)

        if fmt == "raw":
            self._send_bytes(
                flipped, "application/octet-stream",
                headers={"X-Bswap-N": result["n"],
                         "X-Bswap-Batch-Id": result["batch_id"],
                         "X-Kernel": result["kernel"],
                         "X-Elapsed-Ms": "%.4f" % result["elapsed_ms"],
                         "X-Correct": "1" if result["correct"] else "0"})
        else:
            result["wire_out_hex"] = flipped.hex()
            result["wire_in_hex"] = raw.hex()
            self._send_json(result, status=200)


def make_server(host="127.0.0.1", port=8766):
    httpd = ThreadingHTTPServer((host, port), BswapHandler)
    httpd.daemon_threads = True
    return httpd


def main(argv=None):
    ap = argparse.ArgumentParser(description="bswap32 序列化翻转服务")
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("PORT", "18766")))
    args = ap.parse_args(argv)
    httpd = make_server(args.host, args.port)
    print("bswap32 序列化服务已启动: http://%s:%d/" % (args.host, args.port),
          flush=True)
    print("  前端页面   GET /", flush=True)
    print("  逐值翻转   POST /api/serialization/flip", flush=True)
    print("  线格式翻转 POST /api/serialization/wire", flush=True)
    print("  取数接口   GET /api/summary | /api/batches | /api/values | /api/health",
          flush=True)
    print("  序列化表   %s (serialization + serialization_value)" % sdb.DB_PATH,
          flush=True)
    print("  库账本表   %s (serialization)" % svc.LEDGER_DB_PATH, flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭…", flush=True)
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
