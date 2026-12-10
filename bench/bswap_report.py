# -*- coding: utf-8 -*-
"""从数据库序列化表读结果的命令行/接口共用取数层。

用法：
    python3 -I bench/bswap_report.py            # 四档验收点 + 最近 20 批
    python3 -I bench/bswap_report.py --limit 50

HTTP 接口与前端页面由 server/app.py 提供（GET /api/summary、/api/batches），
本模块的 row_to_api 也被服务端复用。
"""
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "python"))
import serialization_db as sdb  # noqa: E402


def row_to_api(r):
    detail = r.get("detail")
    try:
        detail = json.loads(detail) if detail else None
    except (ValueError, TypeError):
        pass
    return {
        "id": r["id"],
        "ts": r["ts"],
        "batch_id": r["batch_id"],
        "source": r["source"],
        "pattern": r["pattern"],
        "kernel": r["kernel"],
        "n": r["n"],
        "nbytes": r["nbytes"],
        "elapsed_ms": r["elapsed_ms"],
        "c_ms": r["c_ms"],
        "ns_per_value": r["ns_per_value"],
        "budget_ms": r["budget_ms"],
        "marshals": r["marshals"],
        "crossings": r["crossings"],
        "baseline_ns": r["baseline_ns"],
        "speedup_x": r["speedup_x"],
        "correct": bool(r["correct"]),
        "ok": bool(r["ok"]),
        "detail": detail,
    }


def main(argv):
    limit = 20
    if "--limit" in argv:
        limit = int(argv[argv.index("--limit") + 1])
    conn = sdb.connect()
    try:
        points = [row_to_api(r)
                  for r in sdb.latest_scale_points(conn, "acceptance", "mixed")]
        recent = [row_to_api(r) for r in sdb.recent(conn, limit=limit)]
    finally:
        conn.close()
    out = {"algo": "bswap32", "db": sdb.DB_PATH,
           "limits": {"batch_1m_ms": 3.0, "single_ns": 3.0, "speedup_x": 30.0},
           "points": points, "recent": recent}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
