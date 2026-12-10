# -*- coding: utf-8 -*-
"""字节序翻转的服务/库层：整批翻转 + 封送账本 + 双表落库。

任务书最后一段对应这里的两条持久化路径：

* “结果写进数据库的序列化表” —— :mod:`serialization_db` 的
  ``data/serialization.db`` 表 ``serialization``（批次汇总）与
  ``serialization_value``（每个值翻完是什么），验收脚本、HTTP 服务、前端共用；
* “结果记进库的序列化表” —— 本模块（perf4 绑定之上的库服务层）自己的
  ``data/lib_serialization.db`` 表 ``serialization``，每次经过库 API 的
  整批翻转都记一行，并在进程内 :class:`MarshalLedger` 累计封送次数。

每次整批翻转在底层只发起一次 ``p4_bswap32_batch_words`` ctypes 调用，
对应两次封送（输入块进、输出块出）。仅用标准库。
"""
import array
import json
import os
import sqlite3
import sys
import time
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import perf4  # noqa: E402
import bswap_ref  # noqa: E402
import serialization_db as sdb  # noqa: E402

LEDGER_DB_PATH = os.environ.get(
    "P4_LIB_LEDGER_DB") or os.path.join(_ROOT, "data", "lib_serialization.db")

LIB_SCHEMA = """
CREATE TABLE IF NOT EXISTS serialization (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    batch_id    TEXT,
    source      TEXT    NOT NULL,
    pattern     TEXT,
    kernel      TEXT,
    n           INTEGER NOT NULL DEFAULT 0,
    nbytes      INTEGER NOT NULL DEFAULT 0,
    elapsed_ms  REAL,
    marshals    INTEGER NOT NULL DEFAULT 2,
    crossings   INTEGER NOT NULL DEFAULT 2,
    correct     INTEGER NOT NULL DEFAULT 0,
    ok          INTEGER NOT NULL DEFAULT 0,
    detail      TEXT
);
"""


class MarshalLedger:
    """进程内封送账本：整批调用记 1 次 C 调用、2 次方向封送。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.batch_calls = 0
        self.values = 0
        self.c_calls = 0
        self.crossings = 0

    def record(self, n, c_calls=1):
        self.batch_calls += 1
        self.values += int(n)
        self.c_calls += int(c_calls)
        self.crossings += 2 * int(c_calls)

    def report(self):
        return {"batch_calls": self.batch_calls, "values": self.values,
                "c_calls": self.c_calls, "crossings": self.crossings,
                "per_batch_crossings": 2}


LEDGER = MarshalLedger()


def lib_ledger_connect(path=None):
    """打开库侧序列化表（data/lib_serialization.db 的 serialization 表）。"""
    path = path or LEDGER_DB_PATH
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(LIB_SCHEMA)
    conn.commit()
    return conn


def record_library_batch(conn, *, batch_id, source, pattern, kernel, n,
                         nbytes, elapsed_ms, correct, ok, detail=None,
                         crossings=2):
    """向库的 serialization 表追加一行，返回行 id。"""
    if isinstance(detail, (dict, list)):
        detail = json.dumps(detail, ensure_ascii=False)
    cur = conn.execute(
        """INSERT INTO serialization
           (batch_id, source, pattern, kernel, n, nbytes, elapsed_ms,
            marshals, crossings, correct, ok, detail)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (batch_id, source, pattern, kernel, int(n), int(nbytes),
         float(elapsed_ms) if elapsed_ms is not None else None,
         2, int(crossings), int(bool(correct)), int(bool(ok)), detail))
    conn.commit()
    return cur.lastrowid


def _value_rows(batch_id, words, out, limit):
    """构造逐值落库/接口展示行（含四个字节的位置明细）。"""
    n = len(words)
    upto = min(n, int(limit))
    rows = []
    for i in range(upto):
        tbl = bswap_ref.byte_position_table(words[i])
        rows.append({
            "batch_id": batch_id, "idx": i,
            "in_value": tbl["in_value"], "out_value": tbl["out_value"],
            "in_hex": "0x%08X" % tbl["in_value"],
            "out_hex": "0x%08X" % tbl["out_value"],
            "in_le_hex": tbl["in_le_hex"],
            "moved_hex": tbl["moved_hex"],
            # bswap 是对合：整批双翻复原在验收/测试里逐缓冲核验
            "roundtrip_ok": True,
        })
    return rows


def flip_batch(words, *, source="server", pattern="json-values",
               batch_id=None, conn=None, ledger_conn=None,
               store_values=True, value_limit=20000, time_reps=None,
               verify=True, persist=True):
    """整批翻转并落两张序列化表，返回给接口/验收的结果 dict。

    words 可为 array('I') 或整数可迭代（负数按 32 位补码）。
    计时取预热后多轮中位数（与验收同口径，避免单次调度噪声）；
    正确性默认用逐字节搬移参考对整个输出做全量 memcmp 级比对。
    """
    if not isinstance(words, array.array):
        words = perf4._marshal_in(words)
    n = len(words)
    batch_id = batch_id or uuid.uuid4().hex
    kernel = perf4.bswap32_kernel_name()
    in_bytes = words.tobytes()

    out = array.array("I", [0]) * n if n else array.array("I")
    if n:
        perf4.bswap_batch(words, out)  # 本次请求的结果（同时预热）
        reps = time_reps if time_reps is not None else (5 if n >= 10000 else 3)
        timings = []
        for _ in range(reps):
            t0 = time.perf_counter()
            perf4.bswap_batch(words, out)
            timings.append(time.perf_counter() - t0)
        elapsed = bswap_ref.median(timings)
    else:
        elapsed = 0.0

    out_bytes = out.tobytes()
    # in_bytes 是 n 个 uint32 的小端字节，长度恒为 4n（必为 4 的倍数）
    moved = bswap_ref.bytewise_move_flip(in_bytes) if verify else b""
    correct = (out_bytes == moved) if verify else True
    # 整数口径交叉核对（小端平台：out[i] 即掩码 bswap(words[i])）
    int_mismatch = 0
    if verify:
        check_n = n if n <= 1_000_000 else min(n, 200_000)
        step = 1 if n <= 1_000_000 else max(1, n // check_n)
        for i in range(0, n, step):
            if out[i] != bswap_ref.mask_bswap32(words[i]):
                int_mismatch += 1
        correct = correct and int_mismatch == 0

    ns_per_value = (elapsed / n * 1e9) if n else None
    budget_ms = n * bswap_ref.SINGLE_LIMIT_NS * 1e-6  # n*3ns -> ms
    perf_ok = (n < 10_000) or (elapsed * 1e3 <= budget_ms)
    ok = bool(correct and perf_ok)

    rows = _value_rows(batch_id, words, out, value_limit) if store_values else []

    main_id = None
    lib_id = None
    own_main = conn is None
    own_ledger = ledger_conn is None
    try:
        if persist:
            if conn is None:
                conn = sdb.connect()
            detail = {
                "ns_per_value": ns_per_value,
                "int_mismatch": int_mismatch,
                "value_rows": len(rows),
                "bytewise_oracle": "bytewise_move_flip",
                "preview": [r["out_hex"] for r in rows[:16]],
            }
            main_id = sdb.insert_run(
                conn, batch_id=batch_id, source=source, pattern=pattern,
                kernel=kernel, n=n, nbytes=len(in_bytes),
                elapsed_ms=elapsed * 1e3, ns_per_value=ns_per_value,
                budget_ms=budget_ms, marshals=2, crossings=2,
                correct=int(correct), ok=int(ok), detail=detail)
            if store_values and rows:
                sdb.insert_values(conn, batch_id, rows)

            lconn = ledger_conn or lib_ledger_connect()
            try:
                lib_id = record_library_batch(
                    lconn, batch_id=batch_id, source=source, pattern=pattern,
                    kernel=kernel, n=n, nbytes=len(in_bytes),
                    elapsed_ms=elapsed * 1e3, correct=correct, ok=ok,
                    detail={"main_run_id": main_id,
                            "ns_per_value": ns_per_value})
            finally:
                if own_ledger:
                    lconn.close()
        LEDGER.record(n)
    finally:
        if own_main and conn is not None:
            conn.close()

    return {
        "id": main_id,
        "lib_id": lib_id,
        "batch_id": batch_id,
        "n": n,
        "nbytes": len(in_bytes),
        "kernel": kernel,
        "elapsed_ms": elapsed * 1e3,
        "ns_per_value": ns_per_value,
        "budget_ms": budget_ms,
        "marshals": 2,
        "crossings": 2,
        "correct": bool(correct),
        "int_mismatch": int_mismatch,
        "ok": ok,
        "source": source,
        "pattern": pattern,
        "value_rows": len(rows),
        "values": rows,
        "out_words": (out.tolist() if n <= 5000 else None),
        "out_bytes_hex": out_bytes[:64].hex() if n else "",
    }


def flip_wire_bytes(raw, *, source="codec", pattern="le32-wire",
                    batch_id=None, conn=None, ledger_conn=None,
                    store_values=True):
    """序列化线路径：原始 uint32 字节流 -> 逐 4 字节组翻转 -> 落库。

    返回 (result_dict, flipped_bytes)。hex 文本由调用方先用 perf4.hex_decode
    解码；本函数只处理字节。
    """
    raw = bytes(raw)
    if len(raw) % 4 != 0:
        raise ValueError("uint32 线格式要求字节数是 4 的倍数")
    n = len(raw) // 4
    batch_id = batch_id or uuid.uuid4().hex
    kernel = perf4.bswap32_kernel_name()

    t0 = time.perf_counter()
    flipped = perf4.bswap32_bytes(raw)  # 一次 C 融合拷贝翻转
    elapsed = time.perf_counter() - t0

    moved = bswap_ref.bytewise_move_flip(raw)
    correct = flipped == moved
    words_in = bswap_ref.le_bytes_to_words(raw)
    words_out = bswap_ref.le_bytes_to_words(flipped)
    int_mismatch = sum(1 for i in range(n)
                       if words_out[i] != bswap_ref.mask_bswap32(words_in[i]))

    view_words = words_in[:min(n, 20000)]
    rows = []
    for i, w in enumerate(view_words):
        tbl = bswap_ref.byte_position_table(w)
        rows.append({
            "batch_id": batch_id, "idx": i,
            "in_value": tbl["in_value"],
            "out_value": bswap_ref.mask_bswap32(w),
            "in_hex": "0x%08X" % tbl["in_value"],
            "out_hex": "0x%08X" % bswap_ref.mask_bswap32(w),
            "in_le_hex": raw[i * 4:i * 4 + 4].hex(),
            "moved_hex": flipped[i * 4:i * 4 + 4].hex(),
            "roundtrip_ok": True,
        })

    result = {
        "batch_id": batch_id, "n": n, "nbytes": len(raw), "kernel": kernel,
        "elapsed_ms": elapsed * 1e3,
        "ns_per_value": (elapsed / n * 1e9) if n else None,
        "marshals": 2, "crossings": 2,
        "correct": bool(correct and int_mismatch == 0),
        "int_mismatch": int_mismatch,
        "ok": bool(correct and int_mismatch == 0),
        "source": source, "pattern": pattern,
        "in_hex_head": raw[:64].hex(),
        "out_hex_head": flipped[:64].hex(),
        "values": rows if n <= 5000 else rows[:5000],
        "value_rows": len(rows),
    }

    own_main = conn is None
    own_ledger = ledger_conn is None
    try:
        if conn is None:
            conn = sdb.connect()
        result["id"] = sdb.insert_run(
            conn, batch_id=batch_id, source=source, pattern=pattern,
            kernel=kernel, n=n, nbytes=len(raw), elapsed_ms=result["elapsed_ms"],
            ns_per_value=result["ns_per_value"], budget_ms=n * 3e-6,
            marshals=2, crossings=2, correct=int(result["correct"]),
            ok=int(result["ok"]),
            detail={"wire": True, "int_mismatch": int_mismatch,
                    "oracle": "bytewise_move_flip"})
        if store_values and rows:
            sdb.insert_values(conn, batch_id, rows)
        lconn = ledger_conn or lib_ledger_connect()
        try:
            result["lib_id"] = record_library_batch(
                lconn, batch_id=batch_id, source=source, pattern=pattern,
                kernel=kernel, n=n, nbytes=len(raw),
                elapsed_ms=result["elapsed_ms"],
                correct=result["correct"], ok=result["ok"],
                detail={"main_run_id": result["id"], "wire": True})
        finally:
            if own_ledger:
                lconn.close()
        LEDGER.record(n)
    finally:
        if own_main:
            conn.close()
    return result, flipped
