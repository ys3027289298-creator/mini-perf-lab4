# -*- coding: utf-8 -*-
"""
编码表存储。结果写进数据库的编码表（hex_batches），
记录每批的输入/输出规模、解码耗时、命中路径与状态。
"""
import os
import sqlite3

_SCHEMA = """
CREATE TABLE IF NOT EXISTS hex_batches (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at    TEXT    NOT NULL DEFAULT (datetime('now')),
    n_chars       INTEGER NOT NULL,          -- 输入十六进制字符数
    n_bytes       INTEGER NOT NULL,          -- 解码输出字节数
    elapsed_us    REAL    NOT NULL,          -- 本批解码耗时（微秒）
    path          TEXT    NOT NULL,          -- avx2 / ssse3 / scalar
    status        TEXT    NOT NULL,          -- ok / invalid
    sha256        TEXT    NOT NULL,          -- 解码结果的摘要，便于核对
    error         TEXT
);
"""


class BatchStore:
    def __init__(self, db_path):
        self.db_path = db_path
        first = not os.path.exists(db_path)
        if first:
            os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def insert(self, *, n_chars, n_bytes, elapsed_us, path, status,
               sha256, error=None):
        cur = self._conn.execute(
            "INSERT INTO hex_batches"
            " (n_chars, n_bytes, elapsed_us, path, status, sha256, error)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (n_chars, n_bytes, elapsed_us, path, status, sha256, error))
        self._conn.commit()
        return cur.lastrowid

    def list_batches(self, limit=50):
        cur = self._conn.execute(
            "SELECT id, created_at, n_chars, n_bytes, elapsed_us, path,"
            " status, sha256, error FROM hex_batches"
            " ORDER BY id DESC LIMIT ?", (limit,))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def stats(self):
        cur = self._conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(n_chars),0),"
            " COALESCE(SUM(n_bytes),0), COALESCE(SUM(elapsed_us),0),"
            " COALESCE(AVG(elapsed_us),0) FROM hex_batches WHERE status='ok'")
        total, sum_chars, sum_bytes, sum_us, avg_us = cur.fetchone()
        return {
            "batches": total,
            "total_chars": sum_chars,
            "total_bytes": sum_bytes,
            "total_elapsed_us": round(sum_us, 3),
            "avg_elapsed_us": round(avg_us, 3),
        }

    def close(self):
        self._conn.close()
