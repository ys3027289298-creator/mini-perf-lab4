# -*- coding: utf-8 -*-
"""RLE 分片服务端：落盘 .rle 文件按需读取/解回 + 压缩 API + 报表数据接口。

叙述对应：压完的分片落成 data/rle_shards/*.rle；服务端按需读
（GET /api/shard/<name>/compressed 取记录流，/raw 经同一套 rle 解回原样）；
报表统计压缩比（/api/summary 读 bench/rle_report.db 与清单）。

路由：
  GET  /                              前端页面 server/static/index.html
  GET  /api/health                    服务 / C 内核 / 批次状态
  GET  /api/summary                   分形态压缩比 + 最近基准点 + 验收状态
  GET  /api/shards[?pattern=]         批次分片清单（来自 data/rle_manifest.json）
  GET  /api/shard/<name>/compressed   直接取 .rle 记录流（application/octet-stream）
  GET  /api/shard/<name>/raw          按需解回原始字节（?download=1 附下载头）
  POST /api/compress                  body=原始字节；返回压缩元数据 JSON
                                      （?raw=1 直接回 .rle 字节流）

仅用 Python 标准库。用法：python3 server/app.py [--host 127.0.0.1] [--port 8771]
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
PYDIR = os.path.join(ROOT, "python")
sys.path.insert(0, PYDIR)

import rle  # noqa: E402
import rledb  # noqa: E402
import rle_batch  # noqa: E402

STATIC_INDEX = os.path.join(HERE, "static", "index.html")
MAX_BODY = 64 * 1024 * 1024  # 本地服务，允许 64MiB 分片


def _json(obj, status=200):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return status, body, "application/json; charset=utf-8"


def load_manifest():
    return rle_batch.load_manifest()


def resolve_shard(name):
    """把 URL 里的分片名解析到 data/rle_shards/<name>.rle，防路径穿越。"""
    if not name or "/" in name or "\\" in name or ".." in name or name in (".",):
        return None
    path = os.path.join(rle_batch.SHARD_DIR, name + ".rle")
    if not os.path.isfile(path):
        return None
    return path


def shard_meta(name, manifest):
    if manifest:
        for s in manifest["shards"]:
            if s["name"] == name:
                return s
    return None


def build_summary():
    conn = rledb.connect()
    try:
        summary = rledb.shard_summary(conn)
        points = [p for p in rledb.latest_bench_points(conn)
                  if p["impl"] == "fast"]
        acc = conn.execute(
            "SELECT cid,name,ok FROM rle_acceptance "
            "WHERE id IN (SELECT MAX(id) FROM rle_acceptance GROUP BY cid)").fetchall()
        acceptance = [dict(r) for r in acc]
    finally:
        conn.close()
    manifest = load_manifest()
    acc_file = None
    acc_path = os.path.join(ROOT, "artifacts", "rle_acceptance.json")
    if os.path.exists(acc_path):
        try:
            with open(acc_path, "r", encoding="utf-8") as f:
                acc_file = json.load(f).get("all_pass")
        except Exception:  # noqa: BLE001
            acc_file = None
    return {
        "kernel": rle.KERNEL,
        "library": os.path.relpath(rle.library_path(), ROOT),
        "batch_ready": manifest is not None,
        "manifest_total": (None if manifest is None else {
            "count": manifest["count"],
            "total_orig": manifest["total_orig"],
            "total_comp": manifest["total_comp"],
            "total_ratio": manifest["total_ratio"],
        }),
        "by_pattern": summary["by_pattern"],
        "db_total": summary["total"],
        "bench_fast_points": points,
        "acceptance_db": acceptance,
        "acceptance_all_pass": acc_file,
    }


class RLEHandler(BaseHTTPRequestHandler):
    server_version = "RLELab/1.0"

    def log_message(self, fmt, *args):
        if os.environ.get("RLE_SERVER_QUIET"):
            return
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    # ---- 响应工具 ----
    def _send(self, status, body, ctype, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, obj, status=200):
        st, body, ctype = _json(obj, status)
        self._send(st, body, ctype)

    def _send_file_bytes(self, path, ctype, extra=None, head_only=False):
        try:
            with open(path, "rb") as f:
                body = f.read()
        except OSError as exc:
            self._send_json({"error": "read failed: %s" % exc}, 500)
            return
        self._send(200, body, ctype, extra)

    # ---- 路由 ----
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        q = parse_qs(parsed.query)
        try:
            if path in ("/", "/index.html"):
                if os.path.exists(STATIC_INDEX):
                    with open(STATIC_INDEX, "rb") as f:
                        self._send(200, f.read(), "text/html; charset=utf-8")
                else:
                    self._send_json({"error": "index missing"}, 404)
                return
            if path == "/api/health":
                manifest = load_manifest()
                self._send_json({
                    "ok": True, "kernel": rle.KERNEL,
                    "library": rle.library_path(),
                    "batch_ready": manifest is not None,
                    "shard_dir": os.path.relpath(rle_batch.SHARD_DIR, ROOT),
                    "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                })
                return
            if path == "/api/summary":
                self._send_json(build_summary())
                return
            if path == "/api/shards":
                manifest = load_manifest()
                if manifest is None:
                    self._send_json({"shards": [], "batch_ready": False})
                    return
                shards = manifest["shards"]
                pat = q.get("pattern", [None])[0]
                if pat:
                    shards = [s for s in shards if s["pattern"] == pat]
                self._send_json({"batch_ready": True, "count": len(shards),
                                 "total_ratio": manifest["total_ratio"],
                                 "shards": shards})
                return
            if path.startswith("/api/shard/"):
                rest = path[len("/api/shard/"):]
                parts = rest.split("/")
                if len(parts) == 2 and parts[1] in ("compressed", "raw"):
                    name, kind = parts
                    rle_path = resolve_shard(name)
                    if rle_path is None:
                        self._send_json({"error": "shard not found", "name": name}, 404)
                        return
                    meta = shard_meta(name, load_manifest())
                    if kind == "compressed":
                        extra = {"X-Shard-Name": name,
                                 "X-Orig-Size": str((meta or {}).get("orig_size", ""))}
                        self._send_file_bytes(
                            rle_path, "application/octet-stream", extra)
                        return
                    # raw：服务端按需读 .rle 并经同一套解回原样
                    with open(rle_path, "rb") as f:
                        enc = f.read()
                    raw = rle.decompress(enc)
                    extra = {"X-Shard-Name": name,
                             "X-Orig-Size": str(len(raw)),
                             "X-Comp-Size": str(len(enc))}
                    if q.get("download"):
                        extra["Content-Disposition"] = \
                            'attachment; filename="%s.bin"' % name
                    self._send(200, raw, "application/octet-stream", extra)
                    return
            self._send_json({"error": "not found", "path": path}, 404)
        except rle.RLEError as exc:
            self._send_json({"error": "rle error: %s" % exc}, 422)
        except Exception as exc:  # noqa: BLE001
            self._send_json({"error": "%s: %s" % (type(exc).__name__, exc)}, 500)

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/api/compress":
            self._send_json({"error": "not found"}, 404)
            return
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length > MAX_BODY:
            self._send_json({"error": "body too large", "max": MAX_BODY}, 413)
            return
        data = self.rfile.read(length) if length else b""
        try:
            t0 = time.perf_counter()
            enc = rle.compress(data)
            elapsed = (time.perf_counter() - t0) * 1e6
            # 简单最佳-of-3 计时（与验收同入口）
            best = elapsed
            for _ in range(2):
                t0 = time.perf_counter()
                rle.compress(data)
                best = min(best, (time.perf_counter() - t0) * 1e6)
            correct = rle.decompress(enc) == data
            raw_mode = parse_qs(parsed.query).get("raw", ["0"])[0] in ("1", "true")
            if raw_mode:
                self._send(200, enc, "application/octet-stream",
                           {"X-Orig-Size": str(len(data)),
                            "X-Comp-Size": str(len(enc)),
                            "X-Best-Us": "%.3f" % best,
                            "X-Correct": "1" if correct else "0"})
                return
            self._send_json({
                "orig_size": len(data), "comp_size": len(enc),
                "ratio": (len(enc) / len(data)) if data else 0.0,
                "best_us": round(best, 4), "kernel": rle.KERNEL,
                "correct": correct,
            })
        except rle.RLEError as exc:
            self._send_json({"error": str(exc)}, 422)


def create_server(host="127.0.0.1", port=8771):
    return ThreadingHTTPServer((host, port), RLEHandler)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("RLE_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("PORT") or os.environ.get("RLE_PORT") or 8771))
    args = ap.parse_args(argv)
    httpd = create_server(args.host, args.port)
    print("RLE 服务端：http://%s:%d （kernel=%s，批次就绪=%s）"
          % (args.host, args.port, rle.KERNEL, load_manifest() is not None),
          flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
