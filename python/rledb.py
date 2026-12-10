# -*- coding: utf-8 -*-
"""RLE 批次与验收基准的统一 SQLite 表（bench/rle_report.db）。

bench/bench_rle.py（对比基准）、bench/rle_acceptance.py（六条判据验收）、
bench/rle_report.py（压缩比报表）、server/app.py（HTTP 接口 + 页面）共用。
数据库路径可用环境变量 RLE_DB 覆盖（测试用临时库）。仅用标准库。
"""
import os
import sqlite3
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("RLE_DB") or os.path.join(ROOT, "bench", "rle_report.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS rle_shards (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT    NOT NULL,
    name          TEXT    NOT NULL,
    pattern       TEXT    NOT NULL,
    seed          INTEGER NOT NULL DEFAULT 0,
    orig_size     INTEGER NOT NULL,
    comp_size     INTEGER NOT NULL,
    ratio         REAL    NOT NULL,
    chunks        INTEGER NOT NULL DEFAULT 1,
    kernel        TEXT,
    compress_best_us REAL,
    correct       INTEGER NOT NULL DEFAULT 0,
    source        TEXT    NOT NULL DEFAULT 'batch',
    detail        TEXT
);
CREATE INDEX IF NOT EXISTS idx_rle_shards_pattern ON rle_shards(pattern, ts);

CREATE TABLE IF NOT EXISTS rle_bench (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT    NOT NULL,
    point         TEXT    NOT NULL,
    pattern       TEXT    NOT NULL,
    n             INTEGER NOT NULL,
    impl          TEXT    NOT NULL,
    best_us       REAL,
    med_us        REAL,
    limit_us      REAL,
    pass          INTEGER,
    speedup_vs_py REAL,
    ratio         REAL,
    kernel        TEXT,
    reps          INTEGER,
    detail        TEXT
);
CREATE INDEX IF NOT EXISTS idx_rle_bench_point ON rle_bench(point, pattern, impl, ts);

CREATE TABLE IF NOT EXISTS rle_acceptance (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    cid         TEXT NOT NULL,
    name        TEXT NOT NULL,
    ok          INTEGER NOT NULL,
    detail      TEXT,
    report_json TEXT
);
"""


def connect(path=None):
    """打开（必要时建表）数据库，返回 Row 工厂连接。"""
    path = path or DB_PATH
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def insert_shard(conn, **r):
    r.setdefault("ts", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    cols = ["ts", "name", "pattern", "seed", "orig_size", "comp_size",
            "ratio", "chunks", "kernel", "compress_best_us", "correct",
            "source", "detail"]
    vals = [r.get(c) for c in cols]
    placeholders = ",".join("?" for _ in cols)
    cur = conn.execute(
        "INSERT INTO rle_shards (%s) VALUES (%s)" % (",".join(cols), placeholders),
        vals)
    conn.commit()
    return cur.lastrowid


def insert_bench(conn, **r):
    r.setdefault("ts", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    cols = ["ts", "point", "pattern", "n", "impl", "best_us", "med_us",
            "limit_us", "pass", "speedup_vs_py", "ratio", "kernel",
            "reps", "detail"]
    vals = [r.get(c) for c in cols]
    placeholders = ",".join("?" for _ in cols)
    cur = conn.execute(
        "INSERT INTO rle_bench (%s) VALUES (%s)" % (",".join(cols), placeholders),
        vals)
    conn.commit()
    return cur.lastrowid


def insert_acceptance(conn, checks, report_json):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for c in checks:
        conn.execute(
            "INSERT INTO rle_acceptance (ts,cid,name,ok,detail,report_json)"
            " VALUES (?,?,?,?,?,?)",
            (ts, c["id"], c["name"], 1 if c["ok"] else 0, c["detail"],
             report_json))
    conn.commit()


def latest_shards(conn, limit=200):
    rows = conn.execute(
        "SELECT * FROM rle_shards ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def shard_summary(conn):
    """按 pattern 汇总批次压缩比与数量。"""
    rows = conn.execute("""
        SELECT pattern,
               COUNT(*) AS files,
               SUM(orig_size) AS orig_bytes,
               SUM(comp_size) AS comp_bytes,
               AVG(ratio) AS avg_ratio,
               MIN(ratio) AS min_ratio,
               MAX(ratio) AS max_ratio
        FROM rle_shards GROUP BY pattern ORDER BY pattern
    """).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["total_ratio"] = (d["comp_bytes"] / d["orig_bytes"]) if d["orig_bytes"] else 0.0
        out.append(d)
    total = conn.execute(
        "SELECT COUNT(*) files, COALESCE(SUM(orig_size),0) orig_bytes,"
        " COALESCE(SUM(comp_size),0) comp_bytes FROM rle_shards").fetchone()
    summary = dict(total)
    summary["total_ratio"] = (summary["comp_bytes"] / summary["orig_bytes"]
                              if summary["orig_bytes"] else 0.0)
    return {"by_pattern": out, "total": summary}


def latest_bench_points(conn):
    """每个 (point,pattern,impl) 取最近一次记录。"""
    rows = conn.execute("""
        SELECT b.* FROM rle_bench b
        WHERE b.id = (SELECT MAX(id) FROM rle_bench
                      WHERE point=b.point AND pattern=b.pattern AND impl=b.impl)
        ORDER BY b.point, b.pattern, b.impl
    """).fetchall()
    return [dict(r) for r in rows]
