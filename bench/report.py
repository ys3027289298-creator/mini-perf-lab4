# -*- coding: utf-8 -*-
"""前端取数接口（命令行 JSON 形态）：从基准表读每批数了多少位与耗时。

用法：
    python3 bench/report.py            # 四档验收点最近一次 + 最近 20 批
    python3 bench/report.py --limit 50

HTTP 接口与可视化页面由 server/app.py 提供（GET /api/summary、/api/batches，
页面 GET /）。本脚本与服务端共用 python/benchdb.py 和 bench/benchmark.db。
"""
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "python"))
import benchdb  # noqa: E402


def _row_to_api(r):
    detail = r.get("detail")
    try:
        detail = json.loads(detail) if detail else None
    except (ValueError, TypeError):
        pass
    return {
        "id": r["id"],
        "ts": r["ts"],
        "algo": r["algo"],
        "source": r["source"],
        "pattern": r["pattern"],
        "kernel": r["kernel"],
        "n": r["n"],
        "total_bits": r["total_bits"],
        "avg_bits_per_word": (r["total_bits"] / r["n"]) if r["n"] else 0.0,
        "c_ms": (r["c_seconds"] * 1e3) if r["c_seconds"] is not None else None,
        "e2e_ms": (r["e2e_seconds"] * 1e3) if r["e2e_seconds"] is not None else None,
        "budget_ms": (r["budget_seconds"] * 1e3) if r["budget_seconds"] is not None else None,
        "ns_per_elem": r["ns_per_elem"],
        "e2e_ns_per_elem": (r["e2e_seconds"] / r["n"] * 1e9)
                           if r["e2e_seconds"] is not None and r["n"] else None,
        "marshals": r["marshals"],
        "correct": bool(r["correct"]),
        "ok": bool(r["ok"]),
        "detail": detail,
    }


def main(argv):
    limit = 20
    if "--limit" in argv:
        limit = int(argv[argv.index("--limit") + 1])
    conn = benchdb.connect()
    try:
        points = [_row_to_api(r) for r in benchdb.latest_bench_points(conn, "popcount")]
        recent = [_row_to_api(r) for r in benchdb.recent(conn, limit=limit)]
    finally:
        conn.close()
    out = {
        "algo": "popcount",
        "db": benchdb.DB_PATH,
        "budget_ns_per_elem": 2.0,
        "points": points,
        "recent": recent,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
