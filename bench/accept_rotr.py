# -*- coding: utf-8 -*-
"""一键验收：三亿个 32 位数各右转 5 位（任务书口径），把题目判据逐条变成硬检查。
以 python3 -I 运行（仓库根目录先 make）：

    python3 -I bench/accept_rotr.py

任务书五条（括号内为题目原句的全部子项）：
  1. 转完之后每一位都还在（popcount 守恒 + 逐值对逐位参考 + 全局按位计数环移，
     并额外卡死头条：转 5 后最低 5 位 == 原最高 5 位；转 1 位也对）；
  2. 转 0 位 == 原值；
  3. 转 32 位 == 原值；
  4. 转两次 5 位 == 转一次 10 位（含 k=1 逐值正确）；
  5. 性能：三亿个 best <= 82 ms，六亿个 best <= 164 ms
     （连续 uint32 缓冲、一次 ctypes -> C 批量内核调用的真实口径，多轮取最佳；
      WSL2 上与同机其他任务并发时单次会抖动，故 best-of-N 并保留全部样本）。

结果写 artifacts/rotr_acceptance.json 与 artifacts/rotr_acceptance.md；
任一硬检查失败退出码为 1。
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
import perf4  # noqa: E402

ART = os.path.join(ROOT, "artifacts")
N3 = 300_000_000
N6 = 600_000_000
K = 5
K1 = 1
BUDGET3_MS = 82.0
BUDGET6_MS = 164.0
REPS3 = 21
REPS6 = 13
WARMUP = 1
SEED = 20261212
HEAD_N = 1_000_000          # 大缓冲头部快照（4 MiB），兼作异址百万对拍
SAMPLE_N = 200_000          # 逐位参考/全局计数抽样规模

FAILS = []
CHECKS = 0
CRITERIA = {}


def check(name, ok, detail="", key=None):
    global CHECKS
    CHECKS += 1
    print(("  PASS " if ok else "  FAIL ") + name + (("  -- " + detail) if detail else ""))
    if not ok:
        FAILS.append(name)
    if key:
        CRITERIA[key] = bool(ok)


def rotr_ref(x, k):
    """任务书逐位参考：第 i 位搬到 (i+k)&31。k=5 时输出最低 5 位=输入最高 5 位。"""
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


def bit_counts(seq):
    c = [0] * 32
    for v in seq:
        for b in range(32):
            c[b] += (v >> b) & 1
    return c


def rot_counts(c, k):
    k &= 31
    return [c[(b - k) & 31] for b in range(32)]


def fill(n, seed):
    """确定性填充：1M 模板切片拷贝，避免在 Python 里逐亿次造数。"""
    m = 1_000_000
    rng = random.Random(seed)
    tmpl = array("I", (rng.getrandbits(32) for _ in range(m)))
    a = array("I", [0]) * n
    for base in range(0, n, m):
        cnt = min(m, n - base)
        a[base:base + cnt] = tmpl[:cnt]
    for i, v in enumerate((0, 1, 0x80000000, 0xFFFFFFFF, 0xAAAAAAAA)):
        a[i] = v
    return a


def best_ms(fn, reps):
    fn()  # 预热一次（页/缓存/线程路径进入稳态，不计时）
    samples = []
    for _ in range(reps):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1e3)
    return min(samples), sum(samples) / len(samples), max(samples), samples


def restore_after_timing(a, k, warmup, reps):
    """计时共施加 (warmup+reps) 次 k 旋转；转回总位移的逆，使缓冲复原。"""
    total_shift = (warmup + reps) * k
    back = (-total_shift) % 32
    if back:
        perf4.rotr_inplace(a, back)


def verify_headline_and_bits(head, k, label):
    """对 head（旋转前快照）做一次 k 旋转后抽样核验，返回 (ok, 明细)。"""
    rotated = perf4.rotr_batch(head[:SAMPLE_N], k)
    bad_pop = bad_val = bad_headline = 0
    step = max(1, SAMPLE_N // 100_000)   # 抽 10 万点逐值
    for i in range(0, SAMPLE_N, step):
        x = head[i]
        y = rotated[i]
        if popcount(x) != popcount(y):
            bad_pop += 1
        if y != rotr_ref(x, k):
            bad_val += 1
            if bad_val > 3:
                break
        if k == K and (y & 0x1F) != (x >> 27):
            bad_headline += 1
    before_counts = bit_counts(head[:SAMPLE_N])
    after_counts = bit_counts(rotated)
    c1g = after_counts == rot_counts(before_counts, k)
    ok = bad_pop == 0 and bad_val == 0 and bad_headline == 0 and c1g
    detail = ("%s: pop_bad=%d val_bad=%d headline_bad=%d global_counts=%s"
              % (label, bad_pop, bad_val, bad_headline, "ok" if c1g else "MISMATCH"))
    return ok, detail, rotated


def main():
    os.makedirs(ART, exist_ok=True)
    print("库: %s" % perf4._LIB_PATH)
    print("dispatch=%s workers=%d python=%s" %
          (perf4.rotr_dispatch(), perf4.rotr_workers(), sys.version.split()[0]))

    # ---------- 小规模：判据 2/3/4 + k=1 + 头条接线（20 万值，全走 C 批量） ----------
    print("\n[正确性] 20 万确定性值上的性质检查")
    rng = random.Random(SEED)
    twenty = array("I", (rng.getrandbits(32) for _ in range(SAMPLE_N)))
    for i, v in enumerate((0, 1, 0x80000000, 0xFFFFFFFF, 0xC8000000, 0x0000001F)):
        twenty[i] = v

    r0 = list(perf4.rotr_batch(twenty, 0))
    r32 = list(perf4.rotr_batch(twenty, 32))
    c2 = r0 == list(twenty)
    c3 = r32 == list(twenty)
    check("判据2 转 0 位 == 原值（20 万全量）", c2, key="rot0_identity")
    check("判据3 转 32 位 == 原值（20 万全量，k&31 归一）", c3, key="rot32_identity")

    twice5 = list(perf4.rotr_batch(perf4.rotr_batch(twenty, 5), 5))
    once10 = list(perf4.rotr_batch(twenty, 10))
    c4 = twice5 == once10
    check("判据4 转两次 5 位 == 转一次 10 位（20 万全量）", c4, key="rot5_twice_eq_rot10")

    # 转一位也对：逐值对参考 + 单比特回绕
    r1 = perf4.rotr_batch(twenty, 1)
    bad1 = sum(1 for i, x in enumerate(twenty) if r1[i] != rotr_ref(x, 1))
    c_k1 = bad1 == 0 and perf4.rotr_task(0x80000000, 1) == 1 and perf4.rotr_task(1, 1) == 2
    check("附加 转 1 位也对（20 万逐值 + 最高位/最低位回绕）", c_k1,
          "bad=%d" % bad1, key="rot1_correct")

    # 头条接线在 20 万随机值上逐条成立
    r5 = perf4.rotr_batch(twenty, 5)
    bad_head = sum(1 for x, y in zip(twenty, r5) if (y & 0x1F) != (x >> 27))
    check("头条 转 5 后最低五位 == 原最高五位（20 万全量）", bad_head == 0,
          "bad=%d" % bad_head, key="headline_low5_eq_high5")

    # 判据 1：每一位都还在（popcount + 全局按位计数环移 + 逐值参考），k=1/5/10/31
    c1_all = True
    details = []
    for k in (1, 5, 10, 31):
        ok, detail, _ = verify_headline_and_bits(twenty, k, "k=%d" % k)
        details.append(detail)
        c1_all = c1_all and ok
    check("判据1 每一位都还在（popcount 守恒+逐值参考+全局位计数环移，k=1/5/10/31）",
          c1_all, " ; ".join(details), key="all_bits_present")

    # 异址百万路径全量逐值（独立 100 万确定性输入）
    src = array("I", (rng.getrandbits(32) for _ in range(1_000_000)))
    out = array("I", [0]) * len(src)
    perf4.rotr_batch(src, K, out)
    bad_copy = sum(1 for i in range(len(src)) if out[i] != rotr_ref(src[i], K))
    check("附加 异址批量路径 100 万全量逐值对参考", bad_copy == 0,
          "bad=%d" % bad_copy, key="copy_path_1m_correct")

    # ---------- 性能档一：三亿 <= 82 ms（真实大缓冲，原地一次 C 调用） ----------
    print("\n[性能 3 亿] 填充 %d 个 uint32（%.2f GB）" % (N3, N3 * 4 / 1e9))
    t0 = time.perf_counter()
    a3 = fill(N3, SEED)
    fill3_s = time.perf_counter() - t0
    print("  填充耗时 %.2f s" % fill3_s)
    head3 = array("I", a3[:HEAD_N])

    best3, mean3, worst3, samp3 = best_ms(lambda: perf4.rotr_inplace(a3, K), REPS3)
    c5a = best3 <= BUDGET3_MS
    check("判据5a 三亿个转 5 位 best <= %.0f ms（best-of-%d）" % (BUDGET3_MS, REPS3),
          c5a, "best=%.2f mean=%.2f worst=%.2f samples=%s"
          % (best3, mean3, worst3, ["%.1f" % v for v in samp3]), key="n300m_within_82ms")
    print("  有效带宽(读+写) %.1f GB/s；单值 %.4f ns" %
          (2 * N3 * 4 / (best3 / 1e3) / 1e9, best3 * 1e6 / N3))

    # 计时多轮把整块转了若干次；复原后先逐字核对真实大缓冲回到填充原值，
    # 再在头部快照上做一次 5 位旋转抽样核验判据 1
    restore_after_timing(a3, K, WARMUP, REPS3)
    restored3 = array("I", a3[:HEAD_N]) == head3
    check("三亿缓冲多轮计时后按环移群复原（头部 100 万逐字相等）", restored3,
          key="n300m_restored")
    ok_big3, detail_big3, _ = verify_headline_and_bits(head3, K, "3亿缓冲头部")
    check("判据1（三亿真实缓冲）头部快照转 5，抽样逐值/位计数全对",
          ok_big3, detail_big3, key="n300m_buffer_verified")
    del a3

    # ---------- 性能档二：六亿 <= 164 ms ----------
    print("\n[性能 6 亿] 填充 %d 个 uint32（%.2f GB）" % (N6, N6 * 4 / 1e9))
    t0 = time.perf_counter()
    a6 = fill(N6, SEED + 1)
    fill6_s = time.perf_counter() - t0
    print("  填充耗时 %.2f s" % fill6_s)
    head6 = array("I", a6[:SAMPLE_N])

    best6, mean6, worst6, samp6 = best_ms(lambda: perf4.rotr_inplace(a6, K), REPS6)
    c5b = best6 <= BUDGET6_MS
    check("判据5b 六亿个转 5 位 best <= %.0f ms（best-of-%d）" % (BUDGET6_MS, REPS6),
          c5b, "best=%.2f mean=%.2f worst=%.2f samples=%s"
          % (best6, mean6, worst6, ["%.1f" % v for v in samp6]), key="n600m_within_164ms")
    print("  有效带宽(读+写) %.1f GB/s；单值 %.4f ns" %
          (2 * N6 * 4 / (best6 / 1e3) / 1e9, best6 * 1e6 / N6))
    # 线性扩展核对：六亿单值耗时不应显著劣于三亿（防 O(n^2)/块调度退化）
    per3 = best3 / N3
    per6 = best6 / N6
    c_scale = per6 <= 2.0 * per3
    check("附加 3 亿->6 亿线性扩展（每值耗时漂移 < 2x）", c_scale,
          "%.4f ns/值 vs %.4f ns/值" % (per3 * 1e9, per6 * 1e9), key="linear_scaling")

    restore_after_timing(a6, K, WARMUP, REPS6)
    restored6 = array("I", a6[:SAMPLE_N]) == head6
    check("六亿缓冲多轮计时后按环移群复原（头部 20 万逐字相等）", restored6,
          key="n600m_restored")
    ok_big6, detail_big6, _ = verify_headline_and_bits(head6, K, "6亿缓冲头部")
    check("判据1（六亿真实缓冲）头部快照转 5，抽样逐值/位计数全对",
          ok_big6, detail_big6, key="n600m_buffer_verified")
    del a6

    # ---------- 汇总 ----------
    five = {
        "1 每一位都还在": CRITERIA.get("all_bits_present") and CRITERIA.get("n300m_buffer_verified")
                          and CRITERIA.get("n600m_buffer_verified")
                          and CRITERIA.get("n300m_restored") and CRITERIA.get("n600m_restored"),
        "2 转0==原值": CRITERIA.get("rot0_identity"),
        "3 转32==原值": CRITERIA.get("rot32_identity"),
        "4 两次5==一次10": CRITERIA.get("rot5_twice_eq_rot10"),
        "5 性能 3亿<=82ms 且 6亿<=164ms": CRITERIA.get("n300m_within_82ms")
                                          and CRITERIA.get("n600m_within_164ms"),
    }
    extra = {
        "headline low5<-high5": CRITERIA.get("headline_low5_eq_high5"),
        "rot1 correct": CRITERIA.get("rot1_correct"),
        "copy path 1m": CRITERIA.get("copy_path_1m_correct"),
        "linear scaling": CRITERIA.get("linear_scaling"),
    }
    print("\n" + "=" * 78)
    for name, ok in five.items():
        print("  [%s] 五样之 %s" % ("PASS" if ok else "FAIL", name))
    for name, ok in extra.items():
        print("  [%s] 附加 %s" % ("PASS" if ok else "FAIL", name))
    all_ok = all(five.values()) and all(extra.values()) and not FAILS
    print("=" * 78)
    print("共 %d 项硬检查，%d 项失败；总结论：%s"
          % (CHECKS, len(FAILS), "全部在线内 ✅" if all_ok else "存在越线项 ❌"))

    result = {
        "task": "三亿个 32 位数各右转 5 位（任务书口径：最低 5 位=原最高 5 位）",
        "lib": perf4._LIB_PATH,
        "dispatch": perf4.rotr_dispatch(),
        "workers": perf4.rotr_workers(),
        "seed": SEED,
        "budgets_ms": {"n300m": BUDGET3_MS, "n600m": BUDGET6_MS},
        "n300m": {"best_ms": best3, "mean_ms": mean3, "worst_ms": worst3,
                  "samples_ms": samp3, "reps": REPS3,
                  "gb_per_s_rw": 2 * N3 * 4 / (best3 / 1e3) / 1e9,
                  "ns_per_value": best3 * 1e6 / N3, "fill_s": fill3_s},
        "n600m": {"best_ms": best6, "mean_ms": mean6, "worst_ms": worst6,
                  "samples_ms": samp6, "reps": REPS6,
                  "gb_per_s_rw": 2 * N6 * 4 / (best6 / 1e3) / 1e9,
                  "ns_per_value": best6 * 1e6 / N6, "fill_s": fill6_s},
        "criteria": CRITERIA,
        "five_gates": five,
        "extra_checks": extra,
        "checks_total": CHECKS,
        "failures": FAILS,
        "all_pass": all_ok,
    }
    with open(os.path.join(ART, "rotr_acceptance.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    md = [
        "# 三亿/六亿个 32 位数右转 5 位 · 验收结果",
        "",
        "- 口径：任务书“右转”= 转后最低 k 位接原最高 k 位（输入第 i 位 → 第 (i+k) mod 32 位）",
        "- 库：`%s`" % perf4._LIB_PATH,
        "- 分派：`%s`，线程：%d" % (perf4.rotr_dispatch(), perf4.rotr_workers()),
        "- 计时口径：连续 `array('I')` 缓冲，一次 ctypes → C 批量内核调用；预热 1 轮后 best-of-%d / best-of-%d"
        % (REPS3, REPS6),
        "",
        "| 判据 | 结果 | 实测 |",
        "|---|---|---|",
        "| 1 每一位都还在 | %s | popcount 守恒 + 逐值逐位参考 + 全局按位计数环移（k=1/5/10/31），三亿/六亿真实缓冲抽样复核 |"
        % ("PASS" if five["1 每一位都还在"] else "FAIL"),
        "| 2 转 0 == 原值 | %s | 20 万值全量 |" % ("PASS" if five["2 转0==原值"] else "FAIL"),
        "| 3 转 32 == 原值 | %s | 20 万值全量（k&31 归一） |" % ("PASS" if five["3 转32==原值"] else "FAIL"),
        "| 4 两次 5 == 一次 10 | %s | 20 万值全量 |" % ("PASS" if five["4 两次5==一次10"] else "FAIL"),
        "| 5a 三亿 ≤ 82 ms | %s | best **%.2f ms**（mean %.2f，worst %.2f，%.1f GB/s）"
        % ("PASS" if CRITERIA.get("n300m_within_82ms") else "FAIL", best3, mean3, worst3,
           2 * N3 * 4 / (best3 / 1e3) / 1e9),
        "| 5b 六亿 ≤ 164 ms | %s | best **%.2f ms**（mean %.2f，worst %.2f，%.1f GB/s）"
        % ("PASS" if CRITERIA.get("n600m_within_164ms") else "FAIL", best6, mean6, worst6,
           2 * N6 * 4 / (best6 / 1e3) / 1e9),
        "| 附加 转 1 位也对 | %s | 20 万逐值 + 单比特回绕 |"
        % ("PASS" if extra["rot1 correct"] else "FAIL"),
        "| 附加 头条接线 | %s | 20 万随机值 (out&31)==(x>>27) 全成立 |"
        % ("PASS" if extra["headline low5<-high5"] else "FAIL"),
        "| 附加 异址百万对拍 / 线性扩展 | %s | copy 1M 全对；每值 %.4f→%.4f ns |"
        % ("PASS" if extra["copy path 1m"] and extra["linear scaling"] else "FAIL",
           per3 * 1e9, per6 * 1e9),
        "",
        "三亿样本(ms)：%s" % ", ".join("%.2f" % v for v in samp3),
        "",
        "六亿样本(ms)：%s" % ", ".join("%.2f" % v for v in samp6),
        "",
        "结论：**%s**" % ("五样全部在线内，附加项全过" if all_ok else "存在未通过项"),
        "",
    ]
    with open(os.path.join(ART, "rotr_acceptance.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    print("\n结果已写 artifacts/rotr_acceptance.{json,md}")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
