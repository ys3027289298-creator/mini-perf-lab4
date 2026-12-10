# -*- coding: utf-8 -*-
"""字节序翻转结果落库：数据库的「序列化表」。

两张表（只依赖标准库 sqlite3）：

* ``serialization``       —— 每批翻转一条汇总（验收四档点、服务端请求、
                            codec 线路径、库级账本都写这里）；
* ``serialization_value`` —— 交互式/小批次“每个值翻完是什么”的逐值行，
                            按 batch_id 归属，前端 /api/values 读取。

bench/bswap_acceptance.py、server/app.py、python/serialization_service.py
共用同一个库；路径可用环境变量 ``P4_SERIALIZATION_DB`` 覆盖（测试用临时库）。
"""
import json
import os
import sqlite3
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("P4_SERIALIZATION_DB") or os.path.join(
    ROOT, "data", "serialization.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS serialization (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              TEXT    NOT NULL,
    batch_id        TEXT,
    source          TEXT    NOT NULL DEFAULT 'server',
    pattern         TEXT,
    kernel          TEXT,
    n               INTEGER NOT NULL DEFAULT 0,
    nbytes           INTEGER NOT NULL DEFAULT 0,
    elapsed_ms      REAL,
    c_ms            REAL,
    ns_per_value    REAL,
    budget_ms       REAL,
    marshals        INTEGER NOT NULL DEFAULT 2,
    crossings       INTEGER NOT NULL DEFAULT 2,
    baseline_ns     REAL,
    speedup_x       REAL,
    correct         INTEGER NOT NULL DEFAULT 0,
    ok              INTEGER NOT NULL DEFAULT 0,
    detail          TEXT
);
CREATE INDEX IF NOT EXISTS idx_serialization_source_ts
    ON serialization(source, ts);
CREATE INDEX IF NOT EXISTS idx_serialization_n
    ON serialization(n);

CREATE TABLE IF NOT EXISTS serialization_value (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id       TEXT    NOT NULL,
    idx            INTEGER NOT NULL,
    in_value       INTEGER NOT NULL,
    out_value      INTEGER NOT NULL,
    in_hex         TEXT    NOT NULL,
    out_hex        TEXT    NOT NULL,
    in_le_hex      TEXT,
    moved_hex      TEXT,
    roundtrip_ok  INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_serialization_value_batch
    ON serialization_value(batch_id, idx);
"""

COLUMNS = ["ts", "batch_id", "source", "pattern", "kernel", "n", "nbytes",
           "elapsed_ms", "c_ms", "ns_per_value", "budget_ms", "marshals",
           "crossings", "baseline_ns", "speedup_x", "correct", "ok", "detail"]


def connect(path=None):
    """打开（必要时建表）序列化库，返回 Row 工厂连接。"""
    path = path or DB_PATH
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def insert_run(conn, **r):
    """插入一批汇总，返回新行 id。缺省 ts 取本地时间。"""
    r.setdefault("ts", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    if isinstance(r.get("detail"), (dict, list)):
        r["detail"] = json.dumps(r["detail"], ensure_ascii=False)
    cols = [c for c in COLUMNS if c in r or c == "ts"]
    placeholders = ",".join("?" for _ in cols)
    conn.execute(
        "INSERT INTO serialization (%s) VALUES (%s)"
        % (",".join(cols), placeholders),
        [r.get(c) for c in cols],
    )
    conn.commit()
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


def insert_values(conn, batch_id, rows):
    """批量写入逐值行；rows 为 dict 可迭代（字段见表结构）。返回写入条数。"""
    rows = list(rows)
    if not rows:
        return 0
    conn.executemany(
        """INSERT INTO serialization_value
           (batch_id, idx, in_value, out_value, in_hex, out_hex,
            in_le_hex, moved_hex, roundtrip_ok)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        [(batch_id, int(r["idx"]), int(r["in_value"]) & 0xFFFFFFFF,
          int(r["out_value"]) & 0xFFFFFFFF, r["in_hex"], r["out_hex"],
          r.get("in_le_hex"), r.get("moved_hex"),
          1 if r.get("roundtrip_ok", True) else 0) for r in rows],
    )
    conn.commit()
    return len(rows)


def latest_scale_points(conn, source="acceptance", pattern="mixed"):
    """每个规模 n 取验收脚本最近一次 mixed 记录，按 n 升序（前端四档图）。"""
    sql = """SELECT s.* FROM serialization s
             WHERE s.source = ? AND s.pattern = ?
               AND s.id = (SELECT MAX(id) FROM serialization
                           WHERE source = s.source AND pattern = s.pattern
                             AND n = s.n)
             ORDER BY s.n"""
    return [dict(r) for r in conn.execute(sql, (source, pattern)).fetchall()]


def recent(conn, limit=50, source=None):
    """最近若干批（新的在前）。"""
    if source:
        rows = conn.execute(
            "SELECT * FROM serialization WHERE source = ? "
            "ORDER BY id DESC LIMIT ?", (source, int(limit))).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM serialization ORDER BY id DESC LIMIT ?",
            (int(limit),)).fetchall()
    return [dict(r) for r in rows]


def get_values(conn, batch_id, limit=5000, offset=0):
    rows = conn.execute(
        "SELECT * FROM serialization_value WHERE batch_id = ? "
        "ORDER BY idx ASC LIMIT ? OFFSET ?",
        (batch_id, int(limit), int(offset))).fetchall()
    return [dict(r) for r in rows]


def counts(conn):
    run = conn.execute("SELECT COUNT(*) AS c FROM serialization").fetchone()["c"]
    val = conn.execute(
        "SELECT COUNT(*) AS c FROM serialization_value").fetchone()["c"]
    return {"runs": run, "values": val}
