# -*- coding: utf-8 -*-
"""FNV-1a 校验服务。

流程：按请求触发 -> 从文件读数据（mmap，堆占用不随长度增长）->
p4_fnv1a_fast 算哈希 -> 跟 sqlite 里的校验记录对一遍 -> 导出 CSV 报告。

用法：
  python3 fnv_service.py register DB FILE...          计算并写入校验记录
  python3 fnv_service.py verify   DB FILE...          计算并与记录比对
  python3 fnv_service.py report   DB FILE... -o OUT.csv   比对并导出报告
  python3 fnv_service.py serve    DB [--port 8000]    起 HTTP 服务，按请求触发校验
"""
import argparse
import csv
import ctypes
import json
import mmap
import os
import sqlite3
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import perf4

_BASIS = 2166136261

# mmap 缓冲区走 void* 原型，避免整文件拷进 Python 堆
_fast = perf4._LIB.p4_fnv1a_fast
_fast.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
_fast.restype = ctypes.c_uint


def hash_buffer(buf):
    """buf: bytes / bytearray / memoryview。"""
    return perf4.fnv1a_fast(buf)


def hash_file(path):
    """mmap 读文件算哈希；Python 堆占用与文件长度无关。"""
    size = os.path.getsize(path)
    if size == 0:
        return _BASIS  # 空输入 = 偏移基值；空文件也无法 mmap
    with open(path, "rb") as f:
        # ACCESS_COPY：可读可 from_buffer，写时复制，读仍走页缓存
        with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_COPY) as m:
            addr = ctypes.addressof(ctypes.c_char.from_buffer(m))
            return _fast(addr, len(m))


_SCHEMA = """
CREATE TABLE IF NOT EXISTS checksums (
    path   TEXT PRIMARY KEY,
    size   INTEGER NOT NULL,
    fnv1a  INTEGER NOT NULL
)
"""


def _connect(db_path):
    conn = sqlite3.connect(db_path)
    conn.execute(_SCHEMA)
    return conn


def register(db_path, files):
    """计算哈希并写入校验记录。键统一用绝对路径，避免相对/绝对路径查不到。"""
    conn = _connect(db_path)
    rows = []
    for path in files:
        path = os.path.abspath(path)
        t0 = time.perf_counter()
        h = hash_file(path)
        ms = (time.perf_counter() - t0) * 1e3
        size = os.path.getsize(path)
        conn.execute(
            "INSERT INTO checksums(path, size, fnv1a) VALUES(?,?,?) "
            "ON CONFLICT(path) DO UPDATE SET size=excluded.size, fnv1a=excluded.fnv1a",
            (path, size, h),
        )
        rows.append({"path": path, "size": size, "expected": h, "actual": h,
                     "match": True, "elapsed_ms": ms})
    conn.commit()
    conn.close()
    return rows


def verify(db_path, files):
    """计算哈希并与数据库记录比对。"""
    conn = _connect(db_path)
    rows = []
    for path in files:
        path = os.path.abspath(path)
        t0 = time.perf_counter()
        actual = hash_file(path)
        ms = (time.perf_counter() - t0) * 1e3
        size = os.path.getsize(path)
        cur = conn.execute("SELECT fnv1a FROM checksums WHERE path = ?", (path,))
        rec = cur.fetchone()
        expected = rec[0] if rec else None
        rows.append({"path": path, "size": size, "expected": expected,
                     "actual": actual,
                     "match": expected is not None and expected == actual,
                     "elapsed_ms": ms})
    conn.close()
    return rows


def export_report(rows, out_path):
    """导出 CSV 报告。"""
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["path", "size", "expected", "actual", "match", "elapsed_ms"])
        for r in rows:
            w.writerow([r["path"], r["size"],
                        r["expected"] if r["expected"] is not None else "",
                        r["actual"], int(r["match"]), f"{r['elapsed_ms']:.3f}"])


def _print_rows(rows):
    for r in rows:
        mark = "OK  " if r["match"] else "DIFF"
        exp = f"{r['expected']:>10}" if r["expected"] is not None else "  (无记录)"
        print(f"{mark} {r['path']}  size={r['size']}  expected={exp}  "
              f"actual={r['actual']:>10}  {r['elapsed_ms']:.3f} ms")


def _serve(db_path, port):
    """最小的按请求触发校验服务：GET /verify?path=<文件路径>。"""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import urlparse, parse_qs

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            q = parse_qs(urlparse(self.path).query)
            path = q.get("path", [None])[0]
            if not path or not os.path.isfile(path):
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b'{"error": "file not found"}')
                return
            row = verify(db_path, [path])[0]
            body = json.dumps(row).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    print(f"listening on 127.0.0.1:{port}, GET /verify?path=...")
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()


def main(argv=None):
    ap = argparse.ArgumentParser(description="FNV-1a 校验服务")
    ap.add_argument("cmd", choices=["register", "verify", "report", "serve"])
    ap.add_argument("db")
    ap.add_argument("files", nargs="*")
    ap.add_argument("-o", "--out")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)

    if args.cmd == "serve":
        _serve(args.db, args.port)
        return 0
    if args.cmd == "register":
        rows = register(args.db, args.files)
    elif args.cmd == "verify":
        rows = verify(args.db, args.files)
    else:
        rows = verify(args.db, args.files)
        out = args.out or "report.csv"
        export_report(rows, out)
        print(f"报告已导出: {out}")
    _print_rows(rows)
    return 0 if all(r["match"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
