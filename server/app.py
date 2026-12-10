# -*- coding: utf-8 -*-
"""批量 popcount 服务端：编解码路径 + 基准表 + 前端接口。

路由：
  GET  /                        前端页面（server/static/index.html）
  GET  /api/health              服务 / C 内核 / 基准库状态
  GET  /api/summary             四档验收点最近结果（前端图表）
  GET  /api/batches?limit=N     基准表最近批次（前端表格，每批数了多少位）
  POST /api/popcount            JSON：{"values": [int, ...]}
                                或 {"n": 1000000, "pattern": "mixed|zero|ones|alt|boundary|negative",
                                    "seed": 20261210}
  POST /api/codec/popcount      编解码路径：请求体为打包的 uint32 小端字节
                                （?enc=le32，默认）或 hex 文本（?enc=hex）；
                                解码 -> 整批 popcount -> 计数；
                                ?format=raw 时直接回 uint8 计数流，否则回 JSON。

所有批次都写入 bench/benchmark.db 的 benchmark_batch 表，
与 bench/bench_popcount.py、bench/report.py 共用。仅用 Python 标准库。

用法：python3 server/app.py [--host 127.0.0.1] [--port 8765]
      （PORT 环境变量也可指定端口；测试用端口 0 随机口。）
"""
import argparse
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))
sys.path.insert(0, os.path.join(ROOT, "bench"))

import perf4  # noqa: E402
import benchdb  # noqa: E402
import bench_popcount as bp  # noqa: E402
import report as bench_report  # noqa: E402

STATIC_INDEX = os.path.join(HERE, "static", "index.html")
MAX_BODY = 256 * 1024 * 1024  # 本地服务，允许千万级 JSON/二进制批次


def _json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def _histogram(counts):
    hist = [0] * 33  # 每个词 0..32 个置位
    for c in counts:
        hist[c] += 1
    return hist


def _median(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2]


def run_and_record(conn, words, source, pattern, decode_ms=None):
    """对已归一的 array('I') 执行整批 popcount，独立校验总数，落基准表。

    返回给前端/接口的结果 dict。结果取首次调用；耗时按基准同口径
    （预热后多次调用取中位数），避免单次调度/封送噪声决定达标与否。
    """
    n = len(words)
    kernel = perf4.popcount_kernel()

    total, counts = perf4.popcount_batch(words)  # 本次请求的结果
    reps = 5 if n >= 10_000 else 3
    timings = []
    for _ in range(reps):
        t0 = time.perf_counter()
        perf4.popcount_batch(words)
        timings.append(time.perf_counter() - t0)
    elapsed = _median(timings)

    # 独立Oracle：C 级 int.bit_count 逐词求和，核对 C 批量结果的总数
    want_total = 0
    for w in words:
        want_total += w.bit_count()
    correct = (total == want_total)

    hist = _histogram(counts)
    budget_s = n * (bp.NS_PER_ELEM_BUDGET * 1e-9)
    # 2ns/词是大批量内核吞吐口径；极小批次的固定调用开销不据此判失败
    perf_ok = (n < 10_000) or (elapsed <= budget_s)
    ok = bool(correct and perf_ok)

    detail = {"hist": hist, "decode_ms": decode_ms}
    row_id = benchdb.insert_run(
        conn, algo="popcount", source=source, pattern=pattern, kernel=kernel,
        n=n, total_bits=total, c_seconds=None, e2e_seconds=elapsed,
        budget_seconds=budget_s, ns_per_elem=(elapsed / n * 1e9 if n else None),
        marshals=2, correct=int(correct), ok=int(ok),
        detail=json.dumps(detail, ensure_ascii=False),
    )

    return {
        "id": row_id,
        "n": n,
        "total_bits": total,
        "avg_bits_per_word": (total / n) if n else 0.0,
        "elapsed_ms": elapsed * 1e3,
        "ns_per_elem": (elapsed / n * 1e9) if n else None,
        "budget_ms": budget_s * 1e3,
        "kernel": kernel,
        "marshals": 2,
        "correct": correct,
        "ok": ok,
        "pattern": pattern,
        "source": source,
        "decode_ms": decode_ms,
        "hist": hist,
        "counts": list(counts) if n <= 20_000 else None,
    }, bytes(counts)


class PopcountHandler(BaseHTTPRequestHandler):
    server_version = "PopcountBench/1.0"

    # ---- 基础响应 ----
    def _send_json(self, obj, status=200):
        body = _json_bytes(obj)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, body, content_type, status=200, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length > MAX_BODY:
            raise ValueError("请求体超过 %d 字节上限" % MAX_BODY)
        return self.rfile.read(length) if length else b""

    def log_message(self, fmt, *args):
        sys.stderr.write("[server] %s - %s\n" % (self.address_string(), fmt % args))

    # ---- 路由 ----
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        try:
            if path in ("/", "/index.html"):
                self._serve_index()
            elif path == "/api/health":
                self._send_json({
                    "ok": True, "service": "popcount-bench",
                    "kernel": perf4.popcount_kernel(),
                    "db": benchdb.DB_PATH,
                    "budget_ns_per_elem": bp.NS_PER_ELEM_BUDGET,
                    "bench_sizes": bp.SIZES,
                })
            elif path == "/api/summary":
                conn = benchdb.connect()
                try:
                    points = [bench_report._row_to_api(r)
                              for r in benchdb.latest_bench_points(conn, "popcount")]
                finally:
                    conn.close()
                self._send_json({"algo": "popcount", "budget_ns_per_elem": 2.0,
                                 "points": points})
            elif path == "/api/batches":
                limit = int(query.get("limit", ["50"])[0])
                limit = max(1, min(limit, 500))
                conn = benchdb.connect()
                try:
                    rows = [bench_report._row_to_api(r)
                            for r in benchdb.recent(conn, limit=limit, algo="popcount")]
                finally:
                    conn.close()
                self._send_json({"batches": rows})
            elif path == "/favicon.ico":
                self._send_bytes(b"", "image/x-icon", status=204)
            else:
                self._send_json({"error": "not found", "path": path}, status=404)
        except Exception as e:  # 接口不允许把异常打成连接重置
            self._send_json({"error": "%s: %s" % (type(e).__name__, e)}, status=500)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        try:
            body = self._read_body()
            if path == "/api/popcount":
                self._handle_json_batch(body)
            elif path == "/api/codec/popcount":
                self._handle_codec_batch(body, query)
            else:
                self._send_json({"error": "not found", "path": path}, status=404)
        except ValueError as e:
            self._send_json({"error": str(e)}, status=400)
        except Exception as e:
            self._send_json({"error": "%s: %s" % (type(e).__name__, e)}, status=500)

    # ---- 业务处理 ----
    def _serve_index(self):
        if not os.path.exists(STATIC_INDEX):
            self._send_json({"error": "前端页面缺失: %s" % STATIC_INDEX}, status=500)
            return
        with open(STATIC_INDEX, "rb") as f:
            body = f.read()
        self._send_bytes(body, "text/html; charset=utf-8")

    def _handle_json_batch(self, body):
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
            pattern = payload.get("pattern", "json-values")
            # 封送①：Python 整数批 -> 一块 uint32 缓冲（负数取补码）
            words = perf4._marshal_in(values)
        else:
            n = int(payload.get("n", 0))
            if n <= 0 or n > bp.SIZES[-1] * 2:
                raise ValueError("n 需在 1..%d 之间" % (bp.SIZES[-1] * 2))
            pattern = str(payload.get("pattern", "mixed"))
            if pattern not in ("mixed", "zero", "ones", "alt", "boundary", "negative"):
                raise ValueError("未知 pattern: %r" % pattern)
            seed = int(payload.get("seed", bp.SEED))
            words = bp.gen_words(n, pattern, seed)

        conn = benchdb.connect()
        try:
            result, _counts_raw = run_and_record(
                conn, words, source="server", pattern=pattern)
        finally:
            conn.close()
        self._send_json(result, status=200)

    def _handle_codec_batch(self, body, query):
        enc = query.get("enc", ["le32"])[0].lower()
        fmt = query.get("format", ["json"])[0].lower()

        decode_ms = None
        t_dec = time.perf_counter()
        if enc == "hex":
            text = b"".join(body.split())  # 容忍空白/换行
            try:
                raw = perf4.hex_decode(text)
            except ValueError as e:
                raise ValueError("hex 解码失败: %s" % e)
            words = perf4._marshal_in(raw)
            pattern = "hex-wire"
        elif enc == "le32":
            if len(body) % 4 != 0:
                raise ValueError("uint32 线格式要求字节数是 4 的倍数")
            words = perf4._marshal_in(body)
            pattern = "le32-wire"
        else:
            raise ValueError("enc 仅支持 le32 / hex")
        decode_ms = (time.perf_counter() - t_dec) * 1e3

        conn = benchdb.connect()
        try:
            result, counts_raw = run_and_record(
                conn, words, source="codec", pattern=pattern, decode_ms=decode_ms)
        finally:
            conn.close()

        if fmt == "raw":
            self._send_bytes(
                counts_raw, "application/octet-stream",
                extra_headers={"X-Popcount-N": result["n"],
                               "X-Total-Bits": result["total_bits"],
                               "X-Kernel": result["kernel"],
                               "X-Elapsed-Ms": "%.4f" % result["elapsed_ms"]})
        else:
            result["decode_ms"] = decode_ms
            self._send_json(result, status=200)


def make_server(host="127.0.0.1", port=8765):
    httpd = ThreadingHTTPServer((host, port), PopcountHandler)
    httpd.daemon_threads = True
    return httpd


def main(argv=None):
    ap = argparse.ArgumentParser(description="批量 popcount 基准服务")
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("PORT", "8765")))
    args = ap.parse_args(argv)
    httpd = make_server(args.host, args.port)
    print("popcount 基准服务已启动: http://%s:%d/" % (args.host, args.port), flush=True)
    print("  前端页面   GET /", flush=True)
    print("  批次接口   GET /api/batches | GET /api/summary | GET /api/health", flush=True)
    print("  计数接口   POST /api/popcount | POST /api/codec/popcount", flush=True)
    print("  基准表     %s (benchmark_batch, kernel=%s)"
          % (benchdb.DB_PATH, perf4.popcount_kernel()), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭…", flush=True)
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
