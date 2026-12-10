# -*- coding: utf-8 -*-
"""基线。"""
import base64
import os
import sys
import time
import tracemalloc

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4


def timed(fn, *a, repeat=1):
    t0 = time.perf_counter()
    for _ in range(repeat):
        fn(*a)
    return (time.perf_counter() - t0) / repeat


def best(fn, *a, repeat=1, batches=5):
    return min(timed(fn, *a, repeat=repeat) for _ in range(batches))


def check(name, ok, detail):
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    return ok


def bench_base32():
    print("base32（对照系统 base64.b32encode）")
    fails = 0

    # 正确性：全长度逐字节一致 + 系统解码器往返
    for n in list(range(0, 130)) + [3200, 1 << 16, 1 << 20]:
        data = bytes((i * 37 + 11) % 256 for i in range(n))
        if perf4.base32_encode(data) != base64.b32encode(data):
            fails += 1
            print(f"  [FAIL] 与 b32encode 不一致 n={n}")
    big = bytes((i * 37 + 11) % 256 for i in range(10 * 1024 * 1024))
    out = perf4.base32_encode(big)
    fails += not check("系统解码器往返", base64.b32decode(out) == big, "10 MB 一个字节不差")

    # 字母表与填充
    alpha = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567=")
    fails += not check("字母表", set(out) <= alpha, "只含 A-Z、2-7 与填充 =")
    pad = {0: 0, 1: 6, 2: 4, 3: 3, 4: 1}
    ok = True
    for r, want in pad.items():
        data = bytes(range(100, 100 + (5 if r == 0 else r)))
        got = len(perf4.base32_encode(data)) - len(perf4.base32_encode(data).rstrip(b"="))
        if got != want:
            ok = False
    fails += not check("填充等号数", ok, "余 0..4 字节 -> 0/6/4/3/1 个 =")

    # 速度：3200 字节单次、10 MB 单次、相对基线倍数
    small = bytes((i * 37 + 11) % 256 for i in range(3200))
    t_base_small = best(base64.b32encode, small, repeat=200, batches=3)
    t_small = best(perf4.base32_encode, small, repeat=3000)
    fails += not check("3200 B 单次", t_small <= 1e-6, f"{t_small*1e6:.2f} us（要求 <= 1.00 us）")
    t_base_big = best(base64.b32encode, big, repeat=3, batches=3)
    t_big = best(perf4.base32_encode, big, repeat=20, batches=3)
    fails += not check("10 MB 单次", t_big <= 2e-3, f"{t_big*1e3:.2f} ms（要求 <= 2.00 ms）")
    speedup = t_base_small / t_small
    fails += not check("相对基线提速", speedup >= 20, f"{speedup:.0f}x（要求 >= 20x）")

    # 峰值内存：不超过输出的 1.2 倍
    tracemalloc.start()
    perf4.base32_encode(big)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    ratio = peak / len(out)
    fails += not check("峰值内存", ratio <= 1.2, f"{ratio:.2f}x 输出（要求 <= 1.20x）")
    print(f"  （参考：基线 3200 B {t_base_small*1e6:.1f} us，10 MB {t_base_big*1e3:.0f} ms）")
    return fails


def main():
    data = bytes((i * 37) % 256 for i in range(1 << 16))
    print("bytes =", len(data))
    print(f"  crc32       {timed(perf4.crc32, data)*1e3:8.2f} ms")
    print(f"  crc32_slow  {timed(perf4.crc32_slow, data)*1e3:8.2f} ms")
    print(f"  adler32     {timed(perf4.adler32, data)*1e3:8.2f} ms")
    print(f"  bitmap_cnt  {timed(perf4.bitmap_count, data, len(data)*8)*1e3:8.2f} ms")
    # 逐条调用：一万次单值操作
    t0 = time.perf_counter()
    for i in range(10000):
        perf4.popcount(i)
    print(f"  popcount x1e4 {time.perf_counter()-t0:8.4f} s")
    print()
    print("逐条调用：上面每次调用都过一次封送")
    print()
    sys.exit(1 if bench_base32() else 0)


if __name__ == "__main__":
    main()
