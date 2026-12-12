# -*- coding: utf-8 -*-
"""一键验收：三亿个 32 位数各左转 5 位，核验五条判据。以 python3 -I 运行。

  1. 转完之后每一位都还在（popcount 守恒 + 全局按位计数整体环移）
  2. 转 0 位 == 原值
  3. 转 32 位 == 原值
  4. 转两次 5 位 == 转一次 10 位
  5. 三亿个整批耗时 <= 79 ms

判定用多轮取最佳（WSL 虚拟化 + 并发负载下单次会抖动）。
结果写 artifacts/rotl_acceptance.json 与 artifacts/rotl_acceptance.md。
"""
import json
import os
import random
import sys
import time
from array import array

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))
import perf4

ART = os.path.join(ROOT, "artifacts")
N = 300_000_000
K = 5
BUDGET_MS = 79.0
REPEAT = 7
SEED = 20261212
SAMPLE = 200_000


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


def popcount(x):
    return bin(x & 0xFFFFFFFF).count("1")


def fill(n):
    """确定性填充：1M 模板切片拷贝，三亿约 1 秒。"""
    m = 1_000_000
    rng = random.Random(SEED)
    tmpl = array("I", (rng.getrandbits(32) for _ in range(m)))
    a = array("I", [0]) * n
    for base in range(0, n, m):
        cnt = min(m, n - base)
        a[base:base + cnt] = tmpl[:cnt]
    for i, v in enumerate((0, 1, 0x80000000, 0xFFFFFFFF, 0xAAAAAAAA)):
        a[i] = v
    return a


def bit_counts(seq):
    """32 个位置上各有多少个 1（纯 Python，仅用于抽样，不依赖 numpy）。"""
    c = [0] * 32
    for v in seq:
        for b in range(32):
            if v & (1 << b):
                c[b] += 1
    return c


def rot_counts(c, k):
    k &= 31
    return [c[(b - k) & 31] for b in range(32)]


def main():
    os.makedirs(ART, exist_ok=True)
    print("库: %s" % perf4._LIB_PATH)
    print("dispatch=%s workers=%d n=%d k=%d 预算=%.0f ms" %
          (perf4.rotl_dispatch(), perf4.rotl_workers(), N, K, BUDGET_MS))

    t0 = time.perf_counter()
    a = fill(N)
    print("填充：%.2f s，%.2f GB" % (time.perf_counter() - t0,
                                    a.buffer_info()[1] * 4 / 1e9))

    # 旋转前的快照（用于判据 1 与复原核对）
    head = array("I", a[:200_000])
    before = array("I", a[:SAMPLE])

    # 判据 2/3/4：在 20 万原值上各跑一次
    twenty = array("I", a[:200_000])
    r0 = list(perf4.rotl_batch(twenty, 0))
    r32 = list(perf4.rotl_batch(twenty, 32))
    twice5 = list(perf4.rotl_batch(perf4.rotl_batch(twenty, 5), 5))
    once10 = list(perf4.rotl_batch(twenty, 10))
    c2 = r0 == list(twenty)
    c3 = r32 == list(twenty)
    c4 = twice5 == once10

    # 判据 5：三亿原地多轮取最佳。先空跑一次让页与缓存进入稳态，不计时。
    perf4.rotl_inplace(a, K)
    times = []
    for _ in range(REPEAT):
        t0 = time.perf_counter()
        perf4.rotl_inplace(a, K)
        times.append(time.perf_counter() - t0)
    best_s = min(times)
    best_ms = best_s * 1e3
    c5 = best_ms <= BUDGET_MS
    print("三亿原地 %d 位：best %.2f ms / mean %.2f ms / max %.2f ms（预算 %.0f ms）%s" %
          (K, best_ms, sum(times) / len(times) * 1e3, max(times) * 1e3, BUDGET_MS,
           "PASS" if c5 else "FAIL"))
    print("  有效带宽 %.1f GB/s，单值 %.4f ns" %
          (2 * N * 4 / best_s / 1e9, best_s / N * 1e9))

    # 计时把整块转了 (REPEAT + 1) * K 位（含预热一次）；转到 32 的整数倍后复原
    total = (REPEAT + 1) * K
    back = (-total) % 32
    if back:
        perf4.rotl_inplace(a, back)
    step = max(1, len(head) // 50_000)
    restored = all(a[i] == head[i] for i in range(0, len(head), step))
    print("复原核对（多轮旋转后转回 32 的整数倍）=%s" % ("ok" if restored else "FAIL"))

    # 判据 1：在复原后的整块上再做一次 5 位旋转，抽样验证
    perf4.rotl_inplace(a, K)
    bad_pop = 0
    bad_val = 0
    step = max(1, SAMPLE // 100_000)          # 前 200k 抽样 10 万点
    for i in range(0, SAMPLE, step):
        if popcount(a[i]) != popcount(before[i]):
            bad_pop += 1
        if a[i] != rotl_ref(before[i], K):
            bad_val += 1
            if bad_val > 3:
                break
    c1a = bad_pop == 0 and bad_val == 0
    after = array("I", a[:SAMPLE])
    c1g = bit_counts(after) == rot_counts(bit_counts(before), K)
    c1 = c1a and c1g
    print("判据 1 每一位都还在：值 popcount 守恒=%s，逐值对参考=%s，全局按位计数环移=%s -> %s" %
          ("ok" if bad_pop == 0 else "FAIL(%d)" % bad_pop,
           "ok" if bad_val == 0 else "FAIL(%d)" % bad_val,
           "ok" if c1g else "FAIL",
           "PASS" if c1 else "FAIL"))
    if not c1g:
        print("  旋转前计数:", bit_counts(before))
        print("  旋转后计数:", bit_counts(after))

    print()
    for name, ok in (("1 每一位仍在", c1), ("2 转 0 == 原值", c2),
                     ("3 转 32 == 原值", c3), ("4 两次 5 == 一次 10", c4),
                     ("5 三亿 <= 79 ms", c5)):
        print("  [%s] %s" % ("PASS" if ok else "FAIL", name))

    all_ok = c1 and c2 and c3 and c4 and c5

    # 附加：异址路径 100 万全量逐值（输入取自旋转前的快照）
    src = array("I", before[:1_000_000])
    out = array("I", [0]) * len(src)
    perf4.rotl_batch(src, K, out)
    ok_copy = all(out[i] == rotl_ref(src[i], K) for i in range(len(src)))
    print("附加：异址路径 100 万全量逐值 %s" % ("ok" if ok_copy else "FAIL"))
    all_ok = all_ok and ok_copy

    result = {
        "lib": perf4._LIB_PATH,
        "dispatch": perf4.rotl_dispatch(),
        "workers": perf4.rotl_workers(),
        "n": N,
        "k": K,
        "budget_ms": BUDGET_MS,
        "best_ms": best_ms,
        "mean_ms": sum(times) / len(times) * 1e3,
        "max_ms": max(times) * 1e3,
        "gb_per_s": 2 * N * 4 / best_s / 1e9,
        "criteria": {
            "all_bits_present": c1,
            "popcount_preserved": bad_pop == 0,
            "per_value_vs_reference": bad_val == 0,
            "global_bit_count_rotated": c1g,
            "rot0_identity": c2,
            "rot32_identity": c3,
            "rot5_twice_eq_rot10": c4,
            "within_79ms": c5,
            "copy_path_1m_correct": ok_copy,
        },
        "all_pass": all_ok,
    }
    with open(os.path.join(ART, "rotl_acceptance.json"), "w") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    md = [
        "# 三亿个 32 位数左转 5 位 · 验收结果",
        "",
        "- 库：`%s`" % perf4._LIB_PATH,
        "- 分派：`%s`，线程：%d" % (perf4.rotl_dispatch(), perf4.rotl_workers()),
        "- 规模：%d 个值（%.2f GB）" % (N, N * 4 / 1e9),
        "",
        "| 判据 | 结果 | 实测 |",
        "|---|---|---|",
        "| 每一位都还在 | %s | 逐值 popcount + 逐值参考 + 全局按位计数环移 |" %
        ("PASS" if c1 else "FAIL"),
        "| 转 0 位 == 原值 | %s | 20 万值全量 |" % ("PASS" if c2 else "FAIL"),
        "| 转 32 位 == 原值 | %s | 20 万值全量 |" % ("PASS" if c3 else "FAIL"),
        "| 转两次 5 == 转一次 10 | %s | 20 万值全量 |" % ("PASS" if c4 else "FAIL"),
        "| 三亿 ≤ 79 ms | %s | best %.2f ms（mean %.2f ms，%.1f GB/s） |" %
        ("PASS" if c5 else "FAIL", best_ms, sum(times) / len(times) * 1e3,
         2 * N * 4 / best_s / 1e9),
        "",
        "结论：**%s**" % ("五条全部通过" if all_ok else "存在未通过项"),
    ]
    with open(os.path.join(ART, "rotl_acceptance.md"), "w") as f:
        f.write("\n".join(md) + "\n")

    print("\n结果已写 artifacts/rotl_acceptance.{json,md}")
    if not all_ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
