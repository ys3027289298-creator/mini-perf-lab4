# -*- coding: utf-8 -*-
"""格雷码还原验收基准：八百万个，判定线 19 ms。以 python3 -I 运行。

五项验收（全部满足才 PASS，任一失败 exit 1）：
  1) 还原结果与原码相等
  2) 原码为零时还原为零
  3) 原码为一时还原为一
  4) 来回一趟结果不变
  5) 八百万个不超过十九毫秒

计时口径两种都给：
  - C 内核：排除 ctypes 固定封送开销，只量库计算（判 19 ms 用这个作主指标）
  - 端到端：Python 一次 gray_decode_batch 调用（含封送），同表列出作参考
输出 artifacts/gray_bench.csv，供落库基准表逐行引用。
"""
import csv
import os
import sys
import time
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4

N = 8_000_000
LIMIT_MS = 19.0
WARMUP = 3
REPEAT = 9
CSV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "..", "artifacts", "gray_bench.csv")


def gray_ref_decode_one(g):
    out = 0
    acc = 0
    for i in range(31, -1, -1):
        acc ^= (g >> i) & 1
        out |= acc << i
    return out


def time_min(fn):
    for _ in range(WARMUP):
        fn()
    best = float("inf")
    times = []
    for _ in range(REPEAT):
        t0 = time.perf_counter()
        fn()
        dt = time.perf_counter() - t0
        times.append(dt)
        best = min(best, dt)
    return best, times


def main():
    print("库: %s   内核: %s" % (perf4._LIB_PATH, perf4.gray_kernel()))
    print("规模: %d 个 32 位整数   判定线: %.1f ms" % (N, LIMIT_MS))

    orig = array("I", range(N))
    gray = array("I", [0]) * N
    perf4.gray_encode_batch(orig, gray)
    out = array("I", [0]) * N

    # ---- 1) 还原 == 原码 ----
    perf4.gray_decode_batch(gray, out)
    equal = out == orig
    if not equal:
        for i, (a, b) in enumerate(zip(orig, out)):
            if a != b:
                print("首个不一致: index=%d 原码=%d 还原=%d" % (i, a, b))
                break
    print("① 还原结果与原码相等: %s" % ("PASS" if equal else "FAIL"))

    # ---- 2) 零 -> 零 ----
    zero_ok = (perf4.gray_decode(perf4.gray_encode(0)) == 0
               and perf4.gray_decode_batch(array("I", [0]))[0] == 0)
    print("② 原码为零还原为零: %s" % ("PASS" if zero_ok else "FAIL"))

    # ---- 3) 一 -> 一 ----
    one_ok = (perf4.gray_decode(perf4.gray_encode(1)) == 1
              and perf4.gray_decode_batch(array("I", [1]))[0] == 1)
    print("③ 原码为一还原为一: %s" % ("PASS" if one_ok else "FAIL"))

    # ---- 4) 来回一趟结果不变 ----
    rt = perf4.gray_encode_batch(perf4.gray_decode_batch(gray))
    roundtrip_ok = rt == gray
    print("④ 来回一趟结果不变: %s" % ("PASS" if roundtrip_ok else "FAIL"))

    # ---- 5) 八百万个 <= 19 ms ----
    from ctypes import c_uint32
    src = (c_uint32 * N).from_buffer(gray)
    dst = (c_uint32 * N).from_buffer(out)
    c_best, c_times = time_min(lambda: perf4._LIB.p4_gray_decode_batch(src, dst, N))
    e2e_best, e2e_times = time_min(lambda: perf4.gray_decode_batch(gray, out))
    perf_ok = c_best * 1e3 <= LIMIT_MS and e2e_best * 1e3 <= LIMIT_MS
    print("⑤ 八百万个 <= %.0f ms: %s" % (LIMIT_MS, "PASS" if perf_ok else "FAIL"))
    print("   C 内核 best %.3f ms（%.2f ns/个）" % (c_best * 1e3, c_best / N * 1e9))
    print("   端到端 best %.3f ms（%.2f ns/个）" % (e2e_best * 1e3, e2e_best / N * 1e9))

    # 与逐位参考对拍（抽样：纯 Python 参考 800 万太慢）
    step = max(1, N // 5000)
    sample_ok = all(out[i] == gray_ref_decode_one(gray[i]) for i in range(0, N, step))
    sample_ok &= out[0] == 0 and out[1] == 1 and out[8] == 8
    print("   逐位参考抽样对拍: %s" % ("match" if sample_ok else "MISMATCH"))

    os.makedirs(os.path.dirname(CSV_PATH), exist_ok=True)
    rows = [
        {"metric": "n", "value": N},
        {"metric": "kernel", "value": perf4.gray_kernel()},
        {"metric": "c_kernel_best_ms", "value": "%.4f" % (c_best * 1e3)},
        {"metric": "c_kernel_each_ms", "value": " ".join("%.4f" % (t * 1e3) for t in c_times)},
        {"metric": "e2e_best_ms", "value": "%.4f" % (e2e_best * 1e3)},
        {"metric": "e2e_each_ms", "value": " ".join("%.4f" % (t * 1e3) for t in e2e_times)},
        {"metric": "per_elem_ns", "value": "%.3f" % (c_best / N * 1e9)},
        {"metric": "limit_ms", "value": "%.1f" % LIMIT_MS},
        {"metric": "check_equal", "value": int(equal)},
        {"metric": "check_zero", "value": int(zero_ok)},
        {"metric": "check_one", "value": int(one_ok)},
        {"metric": "check_roundtrip", "value": int(roundtrip_ok)},
        {"metric": "check_perf", "value": int(perf_ok)},
        {"metric": "check_bitwise_ref", "value": int(sample_ok)},
    ]
    with open(CSV_PATH, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["metric", "value"])
        w.writeheader()
        w.writerows(rows)
    print("\n基准已写: %s" % os.path.relpath(CSV_PATH))

    all_ok = equal and zero_ok and one_ok and roundtrip_ok and perf_ok and sample_ok
    if not all_ok:
        print("存在未达标项")
        sys.exit(1)
    print("五项验收全部 PASS")


if __name__ == "__main__":
    main()
