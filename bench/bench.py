# -*- coding: utf-8 -*-
"""基线 + 批量 varint 验收基准。

两部分：
  1. 原有位运算/校验基线
  2. varint 慢路径（逐条封送）对照批量路径（整批两次封送），四个规模点；
     批量结果的字节数落进 SQLite 基准表，前端按接口查每批编了多长。
"""
import os
import sqlite3
import sys
import time
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4

UINT64_MAX = (1 << 64) - 1
SIZES = (10_000, 100_000, 1_000_000, 10_000_000)
SLOW_PATH_LIMIT = 100_000          # 逐条封送只跑到十万，百万级要数秒
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "..", "build", "bench", "varint_baseline.sqlite")


def timed(fn, *a, repeat=1):
    t0 = time.perf_counter()
    for _ in range(repeat):
        fn(*a)
    return (time.perf_counter() - t0) / repeat


def best_ms(fn, *a, runs=3):
    return min(timed(fn, *a) for _ in range(runs)) * 1e3


def elapsed_ms(fn, *a):
    t0 = time.perf_counter()
    r = fn(*a)
    return (time.perf_counter() - t0) * 1e3, r


def make_values(n):
    a = array('Q', [0]) * n
    state = 0x123456789ABCDEF0
    for i in range(n):
        state = (state * 6364136223846793005 + 1442695040888963407) & UINT64_MAX
        a[i] = state
    a[0] = 0
    a[1] = UINT64_MAX
    a[n // 2] = 0
    a[n - 1] = UINT64_MAX
    return a


def baseline():
    data = bytes((i * 37) % 256 for i in range(1 << 16))
    print("bytes =", len(data))
    print(f"  crc32       {timed(perf4.crc32, data)*1e3:8.2f} ms")
    print(f"  crc32_slow  {timed(perf4.crc32_slow, data)*1e3:8.2f} ms")
    print(f"  adler32     {timed(perf4.adler32, data)*1e3:8.2f} ms")
    print(f"  bitmap_cnt  {timed(perf4.bitmap_count, data, len(data)*8)*1e3:8.2f} ms")
    t0 = time.perf_counter()
    for i in range(10000):
        perf4.popcount(i)
    print(f"  popcount x1e4 {time.perf_counter()-t0:8.4f} s")
    print("  逐条调用：上面每次调用都过一次封送\n")


def slow_path(vals):
    """逐条：每个整数两次封送（编一次、解一次）。"""
    t0 = time.perf_counter()
    total = 0
    for v in vals:
        total += len(perf4.varint_encode_one(v))
    enc_s = time.perf_counter() - t0
    t0 = time.perf_counter()
    for v in vals:
        perf4.varint_decode_one(perf4.varint_encode_one(v))
    dec_s = time.perf_counter() - t0
    return enc_s, dec_s, total


def open_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS varint_batch_baseline (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            n_values     INTEGER NOT NULL,
            n_bytes      INTEGER NOT NULL,
            bytes_per    REAL    NOT NULL,
            encode_ms    REAL    NOT NULL,
            decode_ms    REAL    NOT NULL,
            marshals     INTEGER NOT NULL,
            measured_at  TEXT    NOT NULL DEFAULT (datetime('now'))
        )""")
    conn.execute("DELETE FROM varint_batch_baseline")  # 每次基准重跑刷新整表
    conn.commit()
    return conn


def main():
    baseline()
    conn = open_db()

    print("varint 批量编码：整批一块缓冲，往返只过两次封送")

    # 原始问题复现：1e6 整数逐条封送（只编，不解，避免双倍等待）
    million = make_values(1_000_000)
    perf4.reset_marshals()
    t0 = time.perf_counter()
    slow_bytes = 0
    for v in million:
        slow_bytes += len(perf4.varint_encode_one(v))
    slow_1e6_s = time.perf_counter() - t0
    slow_1e6_marshals = perf4.reset_marshals()
    print(f"[慢路径复现] 1e6 整数逐条编码 {slow_1e6_s*1e3:9.1f} ms，"
          f"封送 {slow_1e6_marshals:,} 次，字节 {slow_bytes:,}")
    perf4.reset_marshals()
    fast_1e6_ms, fast_stream = elapsed_ms(perf4.varint_encode_batch, million)
    print(f"[批量路径]   1e6 整数整批编码 {fast_1e6_ms:9.1f} ms，"
          f"封送 1 次，字节 {len(fast_stream):,}（与慢路径一致："
          f"{len(fast_stream) == slow_bytes}），加速约 "
          f"{slow_1e6_s*1e3 / max(fast_1e6_ms, 1e-9):.0f} 倍\n")

    print(f"{'规模':>11} | {'慢-编(ms)':>11} {'慢-解(ms)':>11} | "
          f"{'批-编(ms)':>11} {'批-解(ms)':>11} | {'字节数':>12} {'B/值':>6} | 封送")
    print("-" * 105)

    for n in SIZES:
        vals = make_values(n)

        if n <= SLOW_PATH_LIMIT:
            slow_enc, slow_dec, slow_bytes = slow_path(vals[:min(n, SLOW_PATH_LIMIT)])
            slow_enc_ms, slow_dec_ms = slow_enc * 1e3, slow_dec * 1e3
        else:
            slow_enc_ms = slow_dec_ms = float('nan')

        # 计时取多次最佳；封送计数单独用一次干净往返验证
        enc_ms = best_ms(perf4.varint_encode_batch, vals)
        stream = perf4.varint_encode_batch(vals)
        dec_ms = best_ms(perf4.varint_decode_batch, stream, n)

        perf4.reset_marshals()
        stream = perf4.varint_encode_batch(vals)
        back = perf4.varint_decode_batch(stream, n)
        marshals = perf4.reset_marshals()
        assert marshals == 2, f"整批往返封送次数应为 2，实际 {marshals}"
        assert bytes(back) == vals.tobytes(), "批量往返不一致"
        assert len(stream) <= n * 10, "存在超过 10 字节的编码"

        # 前端按接口看每批编了多长
        counted = perf4.varint_count(stream)
        assert counted == n

        conn.execute(
            "INSERT INTO varint_batch_baseline "
            "(n_values, n_bytes, bytes_per, encode_ms, decode_ms, marshals) "
            "VALUES (?,?,?,?,?,?)",
            (n, len(stream), len(stream) / n, enc_ms, dec_ms, 2))
        conn.commit()

        print(f"{n:>11,} | {slow_enc_ms:>11.2f} {slow_dec_ms:>11.2f} | "
              f"{enc_ms:>11.2f} {dec_ms:>11.2f} | "
              f"{len(stream):>12,} {len(stream)/n:>6.2f} | 2")

    print("\n基准表（字节数落库）：", os.path.relpath(DB_PATH))
    for row in conn.execute(
            "SELECT n_values, n_bytes, bytes_per, encode_ms, decode_ms, marshals, measured_at "
            "FROM varint_batch_baseline ORDER BY n_values"):
        print(f"  n={row[0]:>10,} bytes={row[1]:>12,} {row[2]:.2f}B/值 "
              f"enc={row[3]:7.2f}ms dec={row[4]:7.2f}ms 封送={row[5]} @{row[6]}")
    conn.close()


if __name__ == "__main__":
    main()
