# -*- coding: utf-8 -*-
"""校验结果落库：SQLite 校验表（服务端编解码路径的持久化层）。

两张表：
  checksum_record —— 每次整批校验一条（整段一个值，或分块批次的汇总）；
  checksum_block  —— 分块路径下“每块的值”，按 batch_id 归属。

只依赖 Python 标准库 sqlite3；连接可跨线程使用（内部加锁）。
"""
import os
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS checksum_record (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id     TEXT NOT NULL,
    kind         TEXT NOT NULL,              -- 'whole' | 'blocks'
    length       INTEGER NOT NULL,
    block_size   INTEGER NOT NULL DEFAULT 0,
    nblocks      INTEGER NOT NULL DEFAULT 1,
    crc32        INTEGER,                    -- whole 路径的整批 CRC32
    elapsed_ms   REAL NOT NULL DEFAULT 0,
    crossings    INTEGER NOT NULL DEFAULT 2,
    created_at   TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS checksum_block (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id     TEXT NOT NULL,
    block_index  INTEGER NOT NULL,
    block_offset INTEGER NOT NULL,
    block_len    INTEGER NOT NULL,
    crc32        INTEGER NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_checksum_block_batch
    ON checksum_block(batch_id, block_index);
CREATE INDEX IF NOT EXISTS idx_checksum_record_created
    ON checksum_record(created_at);
"""


class ChecksumDB:
    def __init__(self, path):
        self.path = path
        if path != ":memory:":
            directory = os.path.dirname(os.path.abspath(path))
            os.makedirs(directory, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self):
        with self._lock:
            self._conn.close()

    def record_whole(self, batch_id, length, crc, elapsed_ms, crossings=2):
        """整段一个校验值，写 checksum_record。"""
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO checksum_record"
                "(batch_id, kind, length, block_size, nblocks, crc32,"
                " elapsed_ms, crossings) VALUES (?,?,?,?,?,?,?,?)",
                (batch_id, "whole", int(length), 0, 1, int(crc),
                 float(elapsed_ms), int(crossings)))
            self._conn.commit()
            return cur.lastrowid

    def record_blocks(self, batch_id, length, block_size, blocks,
                      elapsed_ms, crossings=2):
        """分块批次：写一条汇总 + 每块一行。

        blocks 为可迭代的 (index, offset, length, crc32)。
        """
        blocks = list(blocks)
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO checksum_record"
                "(batch_id, kind, length, block_size, nblocks, crc32,"
                " elapsed_ms, crossings) VALUES (?,?,?,?,?,?,?,?)",
                (batch_id, "blocks", int(length), int(block_size),
                 len(blocks), None, float(elapsed_ms), int(crossings)))
            record_id = cur.lastrowid
            self._conn.executemany(
                "INSERT INTO checksum_block"
                "(batch_id, block_index, block_offset, block_len, crc32)"
                " VALUES (?,?,?,?,?)",
                [(batch_id, int(i), int(off), int(ln), int(crc))
                 for i, off, ln, crc in blocks])
            self._conn.commit()
            return record_id

    def recent_blocks(self, limit=100):
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, batch_id, block_index, block_offset, block_len,"
                " crc32, created_at FROM checksum_block"
                " ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
            return [dict(r) for r in rows]

    def recent_records(self, limit=50):
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, batch_id, kind, length, block_size, nblocks,"
                " crc32, elapsed_ms, crossings, created_at"
                " FROM checksum_record ORDER BY id DESC LIMIT ?",
                (int(limit),)).fetchall()
            return [dict(r) for r in rows]

    def summary(self):
        with self._lock:
            rec = self._conn.execute(
                "SELECT COUNT(*) AS batches, COALESCE(SUM(length),0) AS bytes,"
                " COALESCE(MAX(elapsed_ms),0) AS max_ms"
                " FROM checksum_record").fetchone()
            blk = self._conn.execute(
                "SELECT COUNT(*) AS blocks FROM checksum_block").fetchone()
            return {"batches": rec["batches"], "bytes": rec["bytes"],
                    "block_rows": blk["blocks"], "max_elapsed_ms": rec["max_ms"]}
