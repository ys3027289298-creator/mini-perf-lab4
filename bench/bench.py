# -*- coding: utf-8 -*-
"""基线。"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4


def timed(fn, *a, repeat=1):
    t0 = time.perf_counter()
    for _ in range(repeat):
        fn(*a)
    return (time.perf_counter() - t0) / repeat


def checksum_tiers():
    """任务八条判据的三档规模点：1/10/100 MiB，时限按 15 ms/MiB 线性放大。

    每档预热一次后取 3 次最佳（秒 -> ms）。权威验收在
    bench/checksum_acceptance.py（含封送计数、堆探针与逐位全量对照）。
    """
    print("checksum 三档（best of 3，整批一次 ctypes 调用）:")
    for mib, limit_ms in ((1, 15.0), (10, 150.0), (100, 1500.0)):
        n = mib << 20
        data = bytes((i * 37) % 256 for i in range(n))
        perf4.crc32(data)  # 预热
        best_ms = min(timed(perf4.crc32, data) for _ in range(3)) * 1e3
        print(f"  {mib:3d} MiB  {best_ms:9.3f} ms  limit {limit_ms:7.1f}  "
              f"{'PASS' if best_ms <= limit_ms else 'FAIL'}  "
              f"({mib / (best_ms / 1e3):.0f} MiB/s)")


def main():
    data = bytes((i * 37) % 256 for i in range(1 << 16))
    print("bytes =", len(data))
    print(f"  crc32       {timed(perf4.crc32, data)*1e3:8.2f} ms")
    print(f"  crc32_slow  {timed(perf4.crc32_slow, data)*1e3:8.2f} ms")
    print(f"  adler32     {timed(perf4.adler32, data)*1e3:8.2f} ms")
    print(f"  bitmap_cnt  {timed(perf4.bitmap_count, data, len(data)*8)*1e3:8.2f} ms")
    print()
    checksum_tiers()
    print()
    # 逐条调用：一万次单值操作
    t0 = time.perf_counter()
    for i in range(10000):
        perf4.popcount(i)
    print(f"  popcount x1e4 {time.perf_counter()-t0:8.4f} s")
    print()
    print("逐条调用：上面每次调用都过一次封送；整批路径见 checksum_tiers / checksum_acceptance")


if __name__ == "__main__":
    main()
