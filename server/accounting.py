# -*- coding: utf-8 -*-
"""位图内存账目路径。

位统计本身跑在 C/ctypes 快速路径（python/perf4.py -> src/perf4.c，
POPCNT/AVX-512 运行时分派）：整块位图一次 FFI、按指针零拷贝、无额外分配。
统计结果（每张图用了多少位）写入 SQLite 账目表 ``bitmap_account``，
前端经 server/app.py 的 HTTP 接口读取。
"""
import os
import random
import sqlite3
import sys
import time

SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SERVER_DIR)
sys.path.insert(0, os.path.join(ROOT_DIR, "python"))

import perf4  # noqa: E402

DEFAULT_DB = os.path.join(ROOT_DIR, "data", "accounting.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS bitmap_account (
    image_id       TEXT PRIMARY KEY,
    nbytes         INTEGER NOT NULL,          -- 位图字节数
    nbits          INTEGER NOT NULL,          -- 逻辑位数（含尾部非整字节）
    bit_count      INTEGER NOT NULL,          -- 统计出的置位位数（用量）
    density        REAL NOT NULL,             -- bit_count / nbits
    source         TEXT NOT NULL DEFAULT 'api',
    created_at     TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at     TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
"""


def connect(db_path: str) -> sqlite3.Connection:
    """打开（必要时创建）账目库并确保表存在；每次操作使用独立连接。"""
    parent = os.path.dirname(os.path.abspath(db_path))
    os.makedirs(parent, exist_ok=True)
    con = sqlite3.connect(db_path, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout = 10000")
    con.executescript(SCHEMA)
    return con


def count_bitmap(bm: bytes, nbits: int | None = None) -> int:
    """对整块位图做一次快速位统计（零拷贝门面）。"""
    return perf4.count_bits(bm, nbits)


def record_image(db_path: str, image_id: str, bm, nbits: int | None = None,
                 source: str = "api") -> dict:
    """统计一张位图并 upsert 进账目表，返回该行 dict。"""
    if not isinstance(image_id, str) or not image_id.strip():
        raise ValueError("image_id 不能为空")
    image_id = image_id.strip()
    if isinstance(bm, bytearray):
        bm = bytes(bm)
    if not isinstance(bm, (bytes, memoryview)):
        raise TypeError("位图必须是 bytes/bytearray/memoryview")
    bm = bytes(bm) if isinstance(bm, memoryview) else bm
    max_bits = len(bm) * 8
    if nbits is None:
        nbits = max_bits
    if not isinstance(nbits, int) or nbits < 0 or nbits > max_bits:
        raise ValueError(f"nbits 必须在 [0, {max_bits}] 之间，收到 {nbits!r}")

    bit_count = int(count_bitmap(bm, nbits))
    density = (bit_count / nbits) if nbits else 0.0
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    con = connect(db_path)
    try:
        con.execute(
            """
            INSERT INTO bitmap_account
                (image_id, nbytes, nbits, bit_count, density, source,
                 created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(image_id) DO UPDATE SET
                nbytes     = excluded.nbytes,
                nbits      = excluded.nbits,
                bit_count  = excluded.bit_count,
                density    = excluded.density,
                source     = excluded.source,
                updated_at = excluded.updated_at
            """,
            (image_id, len(bm), nbits, bit_count, density, source, now, now),
        )
        con.commit()
        row = con.execute(
            "SELECT image_id, nbytes, nbits, bit_count, density, source, "
            "created_at, updated_at FROM bitmap_account WHERE image_id=?",
            (image_id,),
        ).fetchone()
    finally:
        con.close()
    return dict(row)


def list_images(db_path: str) -> list[dict]:
    con = connect(db_path)
    try:
        rows = con.execute(
            "SELECT image_id, nbytes, nbits, bit_count, density, source, "
            "created_at, updated_at FROM bitmap_account "
            "ORDER BY updated_at DESC, image_id ASC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def get_image(db_path: str, image_id: str) -> dict | None:
    con = connect(db_path)
    try:
        row = con.execute(
            "SELECT image_id, nbytes, nbits, bit_count, density, source, "
            "created_at, updated_at FROM bitmap_account WHERE image_id=?",
            (image_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def summary(db_path: str) -> dict:
    images = list_images(db_path)
    total_bytes = sum(r["nbytes"] for r in images)
    total_bits = sum(r["nbits"] for r in images)
    used_bits = sum(r["bit_count"] for r in images)
    return {
        "image_count": len(images),
        "total_bytes": total_bytes,
        "total_nbits": total_bits,
        "total_bit_count": used_bits,
        "mean_density": (used_bits / total_bits) if total_bits else 0.0,
    }


def seed_demo(db_path: str) -> list[dict]:
    """写入一组确定性演示账目（全零/全一/随机/稀疏/尾部非整字节）。

    只把统计用量写入账目表，不保存位图本体；10 MiB 随机图用于展示大档路径。
    """
    rng = random.Random(20261211)
    demos = [
        ("demo-zero-1m", b"\x00" * (1 << 20), None, "seed"),
        ("demo-ones-1m", b"\xff" * (1 << 20), None, "seed"),
        ("demo-random-1m", rng.randbytes(1 << 20), None, "seed"),
        ("demo-random-10m", rng.randbytes(10 << 20), None, "seed"),
        ("demo-sparse-64k",
         bytes(0x01 if i % 4096 == 0 else 0 for i in range(1 << 16)), None, "seed"),
    ]
    # 尾部非整字节：13 字节但只算 100 位，尾字节填充位写垃圾
    tail = bytearray(rng.randbytes(13))
    tail[-1] |= (0xFF << (100 % 8)) & 0xFF
    demos.append(("demo-tail-100bits", bytes(tail), 100, "seed"))

    rows = []
    for image_id, bm, nbits, source in demos:
        rows.append(record_image(db_path, image_id, bm, nbits, source=source))
    return rows


if __name__ == "__main__":
    # 简易命令行：python3 server/accounting.py [db路径]  -> 播种并打印账目
    db = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DB
    seeded = seed_demo(db)
    for r in seeded:
        print(f"{r['image_id']:<22} bytes={r['nbytes']:>9} "
              f"nbits={r['nbits']:>10} bits={r['bit_count']:>10} "
              f"density={r['density']:.4f}")
    print("summary:", summary(db))
