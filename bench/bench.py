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


def main():
    data = bytes((i * 37) % 256 for i in range(1 << 16))
    print("bytes =", len(data))
    print(f"  crc32       {timed(perf4.crc32, data)*1e3:8.2f} ms")
    print(f"  crc32_slow  {timed(perf4.crc32_slow, data)*1e3:8.2f} ms")
    print(f"  adler32     {timed(perf4.adler32, data)*1e3:8.2f} ms")
    t_bm_fast = timed(perf4.bitmap_count, data, len(data) * 8)
    t_bm_slow = timed(perf4.bitmap_count_slow, data, len(data) * 8)
    print(f"  bitmap_cnt  {t_bm_fast*1e6:8.2f} us (slow {t_bm_slow*1e3:8.3f} ms, "
          f"{t_bm_slow / max(t_bm_fast, 1e-12):6.1f}x)  # 各档闸门见 bench/bitmap_tiers.py")
    # 逐条调用：一万次单值操作
    t0 = time.perf_counter()
    for i in range(10000):
        perf4.popcount(i)
    print(f"  popcount x1e4 {time.perf_counter()-t0:8.4f} s")
    print()
    print("逐条调用：上面每次调用都过一次封送")


if __name__ == "__main__":
    main()
