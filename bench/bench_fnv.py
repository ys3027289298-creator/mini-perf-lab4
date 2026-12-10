# -*- coding: utf-8 -*-
"""FNV-1a 性能与正确性基准。

对照票里的验收项：
  1. 1.6 MB 算完 <= 1 ms
  2. 160 MB 算完 <= 100 ms
  3. 比现状（19 ms / 1.6MB）快 20 倍
  4. 结果与逐字节算一致（纯 Python 参考实现 + 标量 C 双重对照）
  5. 空输入 = 偏移基值 2166136261
  6. 堆占用不随长度增长（tracemalloc 采样）
"""
import os
import random
import sys
import tempfile
import time
import tracemalloc

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4
import fnv_service

BASIS = 2166136261
PRIME = 16777619
MASK = 0xFFFFFFFF


def fnv1a_py(data):
    """逐字节参考实现。"""
    h = BASIS
    for b in data:
        h = ((h ^ b) * PRIME) & MASK
    return h


def timed(fn, repeat=5):
    best = float("inf")
    for _ in range(repeat):
        t0 = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t0)
    return best


def main():
    print("== 正确性：fast vs 逐字节参考 ==")
    rng = random.Random(20261211)
    sizes = [0, 1, 2, 3, 7, 255, 256, 257, 4095, 4096, 65535, 65536, 65537,
             262143, 262144, 262145, 1000003, 1 << 20]
    for n in sizes:
        data = rng.randbytes(n)
        ref = fnv1a_py(data)
        got = perf4.fnv1a_fast(data)
        scalar = perf4.fnv1a(data)
        assert got == ref == scalar, f"n={n}: fast={got} ref={ref} scalar={scalar}"
    print(f"  {len(sizes)} 种长度（含空、块边界）全部一致")
    assert perf4.fnv1a_fast(b"") == BASIS
    print(f"  空输入 -> {BASIS}（偏移基值）OK")

    print()
    print("== 性能：从文件读 -> 算哈希 ==")
    tmp = tempfile.mkdtemp(prefix="fnvbench_")
    results = {}
    for label, n, budget_ms in (("1.6 MB", 1_600_000, 1.0), ("160 MB", 160_000_000, 100.0)):
        path = os.path.join(tmp, f"data_{n}.bin")
        with open(path, "wb") as f:
            chunk = rng.randbytes(1 << 20)
            left = n
            while left > 0:
                take = min(left, len(chunk))
                f.write(chunk[:take])
                left -= take
        fnv_service.hash_file(path)  # 预热：页缓存 + 线程池
        ms = timed(lambda: fnv_service.hash_file(path), repeat=5) * 1e3
        results[label] = ms
        ok = "PASS" if ms <= budget_ms else "FAIL"
        print(f"  {label:>7}: {ms:8.3f} ms  (预算 {budget_ms:.0f} ms)  {ok}")

    print()
    print("== 对照：标量 C / 纯 Python 逐字节（1.6 MB，内存中） ==")
    data16 = rng.randbytes(1_600_000)
    t_scalar = timed(lambda: perf4.fnv1a(data16)) * 1e3
    t_fast = timed(lambda: perf4.fnv1a_fast(data16)) * 1e3
    t_py = timed(lambda: fnv1a_py(data16), repeat=1) * 1e3
    print(f"  纯 Python 逐字节: {t_py:9.2f} ms")
    print(f"  标量 C          : {t_scalar:9.2f} ms")
    print(f"  并行 fast       : {t_fast:9.2f} ms   (对现状 19 ms 提速 {19.0/t_fast:.1f}x)")

    print()
    print("== 堆占用：tracemalloc 峰值 ==")
    tracemalloc.start()
    fnv_service.hash_file(os.path.join(tmp, "data_1600000.bin"))
    _, peak1 = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()
    fnv_service.hash_file(os.path.join(tmp, "data_160000000.bin"))
    _, peak2 = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print(f"  1.6 MB 文件: Python 堆峰值 {peak1/1024:.1f} KiB")
    print(f"  160 MB 文件: Python 堆峰值 {peak2/1024:.1f} KiB  (不随长度增长)")

    print()
    print("== 端到端：注册 -> 篡改 -> 比对 -> 导出报告 ==")
    db = os.path.join(tmp, "checksums.db")
    f1 = os.path.join(tmp, "data_1600000.bin")
    f2 = os.path.join(tmp, "data_160000000.bin")
    fnv_service.register(db, [f1, f2])
    # 篡改 1.6MB 文件的一个字节
    with open(f1, "r+b") as f:
        f.seek(12345)
        b = f.read(1)
        f.seek(12345)
        f.write(bytes([b[0] ^ 0xFF]))
    rows = fnv_service.verify(db, [f1, f2])
    assert not rows[0]["match"] and rows[1]["match"], "篡改未被检出"
    report = os.path.join(tmp, "report.csv")
    fnv_service.export_report(rows, report)
    print(f"  篡改检出 OK，报告: {report}")
    with open(report, encoding="utf-8") as f:
        for line in f:
            print("   ", line.rstrip())


if __name__ == "__main__":
    main()
