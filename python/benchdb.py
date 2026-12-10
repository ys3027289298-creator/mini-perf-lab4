# -*- coding: utf-8 -*-
"""基准表 bench/benchmark.db 的统一读写。

bench/bench_popcount.py（验收基准）、bench/report.py（命令行取数接口）、
server/app.py（HTTP 接口 + 前端）共用同一张 benchmark_batch 表。
数据库路径可用环境变量 P4_DB 覆盖（测试用临时库）。
"""
import os
import sqlite3
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("P4_DB") or os.path.join(ROOT, "bench", "benchmark.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS benchmark_batch (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              TEXT    NOT NULL,
    algo            TEXT    NOT NULL,
    source          TEXT    NOT NULL DEFAULT 'bench',
    pattern         TEXT,
    kernel          TEXT,
    n               INTEGER NOT NULL,
    total_bits      INTEGER NOT NULL,
    c_seconds       REAL,
    e2e_seconds     REAL,
    budget_seconds  REAL,
    ns_per_elem     REAL,
    marshals        INTEGER,
    correct         INTEGER NOT NULL DEFAULT 0,
    ok              INTEGER NOT NULL DEFAULT 0,
    detail          TEXT
);
CREATE INDEX IF NOT EXISTS idx_benchmark_batch_algo_ts
    ON benchmark_batch(algo, ts);
"""

COLUMNS = ["ts", "algo", "source", "pattern", "kernel", "n", "total_bits",
           "c_seconds", "e2e_seconds", "budget_seconds", "ns_per_elem",
           "marshals", "correct", "ok", "detail"]


def connect(path=None):
    """打开（必要时建表）基准库，返回 Row 工厂连接。"""
    path = path or DB_PATH
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def insert_run(conn, **r):
    """插入一批结果，返回新行 id。缺省 ts 取本地时间。"""
    r.setdefault("ts", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    cols = [c for c in COLUMNS if c in r or c == "ts"]
    placeholders = ",".join("?" for _ in cols)
    conn.execute(
        "INSERT INTO benchmark_batch (%s) VALUES (%s)"
        % (",".join(cols), placeholders),
        [r.get(c) for c in cols],
    )
    conn.commit()
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


def latest_bench_points(conn, algo="popcount", pattern="mixed"):
    """每个 n 取验收脚本（source='bench'）最近一次指定 pattern 的记录，按 n 升序。

    四档阈值图用 pattern='mixed' 的四个规模点；negative 等专项点在
    recent()/前端表格里单独可见。
    """
    sql = """SELECT b.* FROM benchmark_batch b
           WHERE b.algo = ? AND b.source = 'bench'"""
    args = [algo]
    if pattern is not None:
        sql += " AND b.pattern = ?"
        args.append(pattern)
    sql += """ AND b.id = (SELECT MAX(id) FROM benchmark_batch
                          WHERE algo = b.algo AND source = 'bench'
                            AND n = b.n"""
    if pattern is not None:
        sql += " AND pattern = b.pattern"
    sql += """) ORDER BY b.n"""
    rows = conn.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


def recent(conn, limit=50, algo=None):
    """最近若干批（含 server/codec 来源），新的在前。"""
    if algo:
        rows = conn.execute(
            "SELECT * FROM benchmark_batch WHERE algo = ? ORDER BY id DESC LIMIT ?",
            (algo, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM benchmark_batch ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]
