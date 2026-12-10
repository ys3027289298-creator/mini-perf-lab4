# -*- coding: utf-8 -*-
"""clz 批量基准：逐档放大 1e4 -> 1e7。以 python3 -I 运行。

判定线（来自需求）：
  - 100 万个整数整批 < 2 ms
  - 折算单元素 < 2 ns
  - 与逐位参考完全一致（另见 tests/test_clz_batch.py）
输出 CSV（artifacts/clz_bench.csv）作为落库基准表的一行行原始数据。
"""
import csv
import os
import random
import sys
import time
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4

SIZES = [10_000, 100_000, 1_000_000, 10_000_000]
WARMUP = 3
REPEAT = 9
TARGET_N = 1_000_000
TARGET_BATCH_S = 0.002          # 2 ms
CSV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "..", "artifacts", "clz_bench.csv")


def clz_ref(x):
    # 与逐位判断等价：位宽 w 时前导零为 32-w；0 为 32。
    return 32 if x == 0 else 32 - x.bit_length()


def make_input(n, seed):
    rng = random.Random(seed)
    a = array("I", [0]) * n
    for i in range(n):
        a[i] = rng.randrange(0, 1 << 32)
    a[0] = 0
    a[1] = 1
    a[2] = 0x80000000
    return a


def time_min(fn):
    for _ in range(WARMUP):
        fn()
    best = float("inf")
    for _ in range(REPEAT):
        t0 = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t0)
    return best


def main():
    rows = []
    print("库: %s" % perf4._LIB_PATH)
    print("%12s %12s %12s %12s %10s %s" %
          ("n", "整批(ms)", "纯C(ms)", "单元素(ns)", "通过", "正确性"))
    all_ok = True
    for n in SIZES:
        a = make_input(n, seed=1234 + n)
        out = array("I", [0]) * n

        # 整批：用户视角的一次调用（含 from_buffer 等固定封送开销）
        batch_s = time_min(lambda: perf4.clz_batch(a, out))

        # 纯 C：把固定的 ctypes 包装/取址开销排除，只量库计算
        from ctypes import c_uint32
        inp = (c_uint32 * n).from_buffer(a)
        dst = (c_uint32 * n).from_buffer(out)
        c_s = time_min(lambda: perf4._LIB.p4_clz_batch(inp, dst, n))

        # 正确性抽样 + 三个边界
        perf4.clz_batch(a, out)
        sample = list(range(0, n, max(1, n // 5000)))[:5000]
        ok = all(out[i] == clz_ref(a[i]) for i in sample)
        ok &= out[0] == 32 and out[1] == 31 and out[2] == 0
        all_ok &= ok

        per_elem_ns = batch_s / n * 1e9
        passed = ""
        if n == TARGET_N:
            passed = "PASS" if batch_s < TARGET_BATCH_S and per_elem_ns < 2.0 else "FAIL"
            all_ok &= (passed == "PASS")
        print("%12d %12.4f %12.4f %12.4f %10s %s" %
              (n, batch_s * 1e3, c_s * 1e3, per_elem_ns, passed,
               "match" if ok else "MISMATCH"))
        rows.append({
            "n": n,
            "batch_ms": "%.4f" % (batch_s * 1e3),
            "pure_c_ms": "%.4f" % (c_s * 1e3),
            "per_elem_ns": "%.4f" % per_elem_ns,
            "marshal_calls": 1,
            "correct": int(ok),
            "target_pass": int(passed == "PASS") if n == TARGET_N else "",
        })

    # 逐条封送基线（只在 1e4 档跑，避免 1e7 太慢）：放大说明旧路径成本
    base_n = 10_000
    base = make_input(base_n, seed=99)
    t0 = time.perf_counter()
    for i in range(base_n):
        perf4.clz(base[i])
    scalar_s = time.perf_counter() - t0
    target_per_elem = float(rows[2]["per_elem_ns"])
    print("\n逐条封送基线: %d 次标量 clz 用时 %.4f ms，单次 %.0f ns"
          % (base_n, scalar_s * 1e3, scalar_s / base_n * 1e9))
    print("批量 %d 的单次封送摊到每元素: %.2f ns（整批只 1 次调用）"
          % (TARGET_N, target_per_elem))

    os.makedirs(os.path.dirname(CSV_PATH), exist_ok=True)
    with open(CSV_PATH, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print("\n基准已写: %s" % os.path.relpath(CSV_PATH))

    if not all_ok:
        print("存在未达标或不一致项")
        sys.exit(1)
    print("全部档位达标且与逐位参考一致")


if __name__ == "__main__":
    main()
