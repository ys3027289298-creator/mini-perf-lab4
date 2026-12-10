# -*- coding: utf-8 -*-
"""Hex 编码结果落库：SQLite 编码表（服务端编解码路径的持久化层）。

表 ``hex_encoding`` 每一批整批编码写一行：输入/输出长度、编码耗时、
封送次数、实际内核、**编码结果串 hex_text**（小写十六进制，长度恒为
输入两倍）、结果指纹与往返校验位。只依赖标准库 sqlite3；连接可跨线程
使用（内部加锁）。
"""
import hashlib
import os
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS hex_encoding (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id          TEXT NOT NULL,
    input_len         INTEGER NOT NULL,
    output_len        INTEGER NOT NULL,
    encode_ms         REAL    NOT NULL,
    marshal_crossings INTEGER NOT NULL DEFAULT 2,
    kernel            TEXT    NOT NULL DEFAULT 'avx2',
    hex_text          TEXT    NOT NULL,
    sha256            TEXT,
    roundtrip_ok      INTEGER,
    created_at        TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_hex_encoding_created
    ON hex_encoding(created_at);
CREATE INDEX IF NOT EXISTS idx_hex_encoding_batch
    ON hex_encoding(batch_id);
"""


class HexDB:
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

    @staticmethod
    def fingerprint(hex_text):
        return hashlib.sha256(hex_text.encode("ascii")).hexdigest()

    def record_batch(self, result, hex_text=None, roundtrip_ok=None):
        """写入一条编码批次记录。

        ``result`` 是 hex_service.encode_batch 的返回 dict；
        ``hex_text`` 默认取 result["hex"]。
        """
        text = result["hex"] if hex_text is None else hex_text
        rt = result.get("roundtrip_ok") if roundtrip_ok is None else roundtrip_ok
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO hex_encoding"
                "(batch_id, input_len, output_len, encode_ms, marshal_crossings,"
                " kernel, hex_text, sha256, roundtrip_ok)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (result["batch_id"], int(result["length"]),
                 int(result["output_length"]), float(result["elapsed_ms"]),
                 int(result.get("marshal_crossings", 2)),
                 str(result.get("kernel", "unknown")), text,
                 self.fingerprint(text),
                 None if rt is None else (1 if rt else 0)))
            self._conn.commit()
            return cur.lastrowid

    def get_batch(self, batch_id):
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM hex_encoding WHERE batch_id=? ORDER BY id DESC LIMIT 1",
                (batch_id,)).fetchone()
            return dict(row) if row else None

    def recent(self, limit=50, include_text=False):
        cols = ("id, batch_id, input_len, output_len, encode_ms,"
                 " marshal_crossings, kernel, sha256, roundtrip_ok, created_at"
                 + (", hex_text" if include_text else ""))
        with self._lock:
            rows = self._conn.execute(
                "SELECT %s FROM hex_encoding ORDER BY id DESC LIMIT ?" % cols,
                (int(limit),)).fetchall()
            return [dict(r) for r in rows]

    def summary(self):
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS batches, COALESCE(SUM(input_len),0) AS input_bytes,"
                " COALESCE(SUM(output_len),0) AS output_bytes,"
                " COALESCE(MAX(encode_ms),0) AS max_encode_ms,"
                " COALESCE(AVG(encode_ms),0) AS avg_encode_ms"
                " FROM hex_encoding").fetchone()
            return dict(row)

    def verify_stored_roundtrip(self, limit=20):
        """把最近 ``limit`` 条记录的 hex_text 解回并核对长度/字符集。

        没有原始输入时无法比对内容，但可验证库内编码串自身合法且长度为
        输入两倍；返回 (checked, bad)。
        """
        rows = self.recent(limit=limit, include_text=True)
        bad = []
        for r in rows:
            text = r["hex_text"] or ""
            ok = (len(text) == 2 * r["input_len"]
                  and len(text) == r["output_len"]
                  and _is_lower_hex(text))
            if not ok:
                bad.append(r["batch_id"])
        return len(rows), bad


def _is_lower_hex(text):
    if len(text) % 2:
        return False
    for c in text:
        if not ("0" <= c <= "9" or "a" <= c <= "f"):
            return False
    return True
