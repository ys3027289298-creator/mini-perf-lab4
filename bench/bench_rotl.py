# -*- coding: utf-8 -*-
"""批量循环左移基准 + 任务书五条判据验收。以 python3 -I 运行。

判据（缺一不可）：
  A. 转完之后每一位都还在（逐值 popcount 不变；整批按位计数整体环移）
  B. 转 0 位 == 原值
  C. 转 32 位 == 原值
  D. 转两次 5 位 == 转一次 10 位
  E. 三亿个值整批旋转不超过 79 ms

规模档：1e4 / 1e6 / 1e7 / 3e8。小档全量逐值对拍；三亿档抽验并对整批做
按位计数守恒（在 2M 抽样上）与耗时判定。
"""
import json
import os
import random
import sys
import time
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4

HERE = os.path.dirname(os.path.abspath(__file__))
ART = os.path.join(HERE, "..", "artifacts")
N_BIG = 300_000_000
BIG_BUDGET_S = 0.079            # 三亿个不超过 79 ms
SIZES = [10_000, 1_000_000, 10_000_000]
SEED = 20261212


def rotl_ref(x, k):
    k &= 31
    x &= 0xFFFFFFFF
    if not k:
        return x
    r = 0
    for i in range(32):
        if x & (1 << i):
            r |= 1 << ((i + k) & 31)
    return r


def popcount_py(x):
    return bin(x & 0xFFFFFFFF).count("1")


def fill(n, seed):
    rng = random.Random(seed)
    a = array("I", [0]) * n
    for i in range(n):
        a[i] = rng.getrandbits(32)
    for i, v in enumerate((0, 1, 0x80000000, 0xFFFFFFFF, 0xAAAAAAAA)):
        if i < n:
            a[i] = v
    return a


def fill_template(n, seed):
    """大缓冲快速填充：先造 1M 模板再切片批量拷贝。"""
    m = min(n, 1_000_000)
    rng = random.Random(seed)
    tmpl = array("I", (rng.getrandbits(32) for _ in range(m)))
    a = array("I", [0]) * n
    for base in range(0, n, m):
        cnt = min(m, n - base)
        a[base:base + cnt] = tmpl[:cnt]
    for i, v in enumerate((0, 1, 0x80000000, 0xFFFFFFFF)):
        if i < n:
            a[i] = v
    return a


def timed(fn, repeat):
    best = float("inf")
    for _ in range(repeat):
        t0 = time.perf_counter()
        fn()
        dt = time.perf_counter() - t0
        if dt < best:
            best = dt
    return best


def bit_counts(a):
    """32 个位置各有多少个 1（纯 Python；只在小样本上用）。"""
    counts = [0] * 32
    for v in a:
        for b in range(32):
            if v & (1 << b):
                counts[b] += 1
    return counts


def rotate_counts(counts, k):
    k &= 31
    return [counts[(b - k) & 31] for b in range(32)]


def check_five_criteria(a, k, out, label, full=True, global_limit=2_000_000):
    """在输入 a 与输出 out 上核验 A–D。B/C/D 额外调用库完成。"""
    results = {}
    # A1: popcount 守恒（每一位都还在）
    if full:
        results["bits_preserved_values"] = all(
            popcount_py(x) == popcount_py(y) for x, y in zip(a, out))
    else:
        step = max(1, len(a) // 100_000)
        results["bits_preserved_values"] = all(
            popcount_py(a[i]) == popcount_py(out[i]) for i in range(0, len(a), step))
    # A2: 全批按位计数整体环移（仅在不超过 global_limit 时做）
    if len(a) <= global_limit:
        results["bits_preserved_global"] = \
            bit_counts(out) == rotate_counts(bit_counts(a), k)
    else:
        results["bits_preserved_global"] = None
    # B / C: 0 位与 32 位
    small = a[: min(len(a), 200_000)]
    results["rot0_identity"] = list(perf4.rotl_batch(small, 0)) == list(small)
    results["rot32_identity"] = list(perf4.rotl_batch(small, 32)) == list(small)
    # D: 两次 5 == 一次 10
    results["rot5_twice_eq_rot10"] = \
        list(perf4.rotl_batch(perf4.rotl_batch(small, 5), 5)) == \
        list(perf4.rotl_batch(small, 10))
    ok = all(v for v in results.values() if v is not None)
    print("  %-10s A(values)=%s A(global)=%s B=%s C=%s D=%s -> %s" % (
        label,
        "ok" if results["bits_preserved_values"] else "FAIL",
        "n/a" if results["bits_preserved_global"] is None else
        ("ok" if results["bits_preserved_global"] else "FAIL"),
        "ok" if results["rot0_identity"] else "FAIL",
        "ok" if results["rot32_identity"] else "FAIL",
        "ok" if results["rot5_twice_eq_rot10"] else "FAIL",
        "PASS" if ok else "FAIL"))
    if not ok:
        print("    detail:", results)
    return ok


def measure_sizes(rows):
    all_ok = True
    for n in SIZES:
        a = fill(n, SEED + n)
        out = array("I", [0]) * n
        t_copy = timed(lambda: perf4.rotl_batch(a, 5, out), 7)
        ai = array("I", a)
        t_inplace = timed(lambda: perf4.rotl_inplace(ai, 5), 5)
        # 时间测量会把 ai 转了 25 位；捕获基准后用 7 位补回 32 位复原
        # 正确性：异址结果全量逐值、原地结果全量逐值
        perf4.rotl_batch(a, 5, out)
        want = [rotl_ref(x, 5) for x in a]
        ok_copy = list(out) == want
        perf4.rotl_inplace(ai, 7)          # 5*5 + 7 = 32
        ok_inplace = list(ai) == list(a)
        ok_crit = check_five_criteria(a, 5, out, "n=%d" % n, full=True)
        all_ok &= ok_copy and ok_inplace and ok_crit
        rows.append({"n": n, "copy_ms": t_copy * 1e3, "inplace_ms": t_inplace * 1e3,
                     "copy_ns_per_value": t_copy / n * 1e9,
                     "inplace_ns_per_value": t_inplace / n * 1e9,
                     "copy_correct": ok_copy, "inplace_correct": ok_inplace,
                     "criteria": ok_crit})
        print("  n=%-10d copy %8.3f ms  in-place %8.3f ms  (%.3f ns/value)" %
              (n, t_copy * 1e3, t_inplace * 1e3, t_copy / n * 1e9))
    return all_ok


def measure_big(rows):
    n = N_BIG
    t0 = time.perf_counter()
    a = fill_template(n, SEED + n)
    print("  填充三亿个值：%.1f s，缓冲 %.2f GB" %
          (time.perf_counter() - t0, a.buffer_info()[1] * 4 / 1e9))

    # 基准：原地旋转三次取最佳
    orig_head = array("I", a[:200_000])   # 旋转前的原值，用于复原核对
    t_inplace = timed(lambda: perf4.rotl_inplace(a, 5), 3)
    print("  三亿原地 5 位：best %.2f ms（门槛 %.0f ms）%s" %
          (t_inplace * 1e3, BIG_BUDGET_S * 1e3,
           "PASS" if t_inplace < BIG_BUDGET_S else "FAIL"))
    print("  有效带宽：%.1f GB/s；单值 %.4f ns" %
          (2 * n * 4 / t_inplace / 1e9, t_inplace / n * 1e9))

    # 异址路径：额外 1.2 GB 输出；本机内存足够
    out = array("I", [0]) * n
    t_copy = timed(lambda: perf4.rotl_batch(a, 5, out), 3)
    print("  三亿异址 5 位：best %.2f ms（门槛 %.0f ms）%s" %
          (t_copy * 1e3, BIG_BUDGET_S * 1e3,
           "PASS" if t_copy < BIG_BUDGET_S else "FAIL"))
    print("  有效带宽：%.1f GB/s；单值 %.4f ns" %
          (2 * n * 4 / t_copy / 1e9, t_copy / n * 1e9))

    # 三次原地旋转共 15 位；再转 17 位应复原（抽验 5 万点）
    perf4.rotl_inplace(a, 17)          # 15 + 17 = 32
    step = max(1, len(orig_head) // 50_000)
    restored_ok = all(a[i] == orig_head[i]
                      for i in range(0, len(orig_head), step))

    # 2M 抽样上核验 A2/B/C/D；A1 抽 10 万点
    sample = array("I", a[:2_000_000])
    perf4.rotl_inplace(sample, 5)
    crit_ok = check_five_criteria(array("I", a[:2_000_000]), 5, sample,
                                  "big-sample", full=False, global_limit=2_000_000)

    within = t_inplace < BIG_BUDGET_S and t_copy < BIG_BUDGET_S
    rows.append({"n": n, "inplace_ms": t_inplace * 1e3, "copy_ms": t_copy * 1e3,
                 "inplace_ns_per_value": t_inplace / n * 1e9,
                 "copy_ns_per_value": t_copy / n * 1e9,
                 "budget_ms": BIG_BUDGET_S * 1e3,
                 "inplace_within_budget": t_inplace < BIG_BUDGET_S,
                 "copy_within_budget": t_copy < BIG_BUDGET_S,
                 "restored_after_17": restored_ok,
                 "criteria": crit_ok})
    return (within and restored_ok and crit_ok), within


def main():
    os.makedirs(ART, exist_ok=True)
    print("库: %s" % perf4._LIB_PATH)
    print("dispatch=%s workers=%d" % (perf4.rotl_dispatch(), perf4.rotl_workers()))
    rows = []
    print("\n[小规模] 全量逐值对拍")
    ok_small = measure_sizes(rows)
    print("\n[三亿档]")
    big_ok, big_within = measure_big(rows)
    ok_big = big_ok

    n = 100_000
    b = fill(n, 99)
    t0 = time.perf_counter()
    for i in range(n):
        perf4.rotl(b[i], 5)
    scalar_s = time.perf_counter() - t0
    print("\n逐条封送基线：%d 次标量 rotl 用 %.2f ms，单次 %.0f ns" %
          (n, scalar_s * 1e3, scalar_s / n * 1e9))

    result = {
        "lib": perf4._LIB_PATH,
        "dispatch": perf4.rotl_dispatch(),
        "workers": perf4.rotl_workers(),
        "sizes": rows,
        "scalar_call_ns": scalar_s / n * 1e9,
        "criteria_all_pass": bool(ok_small and ok_big),
        "criteria": {"small_sizes": bool(ok_small), "big": bool(ok_big)},
        "big_within_budget": bool(big_within),
    }
    path = os.path.join(ART, "rotl_results.json")
    with open(path, "w") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print("\n结果已写: %s" % os.path.relpath(path))

    if not result["criteria_all_pass"]:
        print("存在未通过项")
        sys.exit(1)
    if not result["big_within_budget"]:
        print("三亿档超出 79 ms 门槛")
        sys.exit(1)
    print("五条判据全部通过；三亿档异址与原地均在门槛内")


if __name__ == "__main__":
    main()
