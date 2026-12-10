# -*- coding: utf-8 -*-
"""批量 popcount 验收基准（perf5）——任务书阈值的唯一权威入口。

核查项（对应任务书条款）：
  1. 一百万个整数整批只过两次封送：_marshal_in 一次、_marshal_out 一次、
     底层 p4_popcount_batch 仅一次 ctypes 调用；
  2. 数一百万个 <= 2 ms（Python 批量 API + 连续 uint32 缓冲 + bytearray 结果）；
  3. 单个 32 位词的硬件内核 <= 2 ns/词（raw C 入口中位数的 ns/elem 口径，
     C 侧 test_popcount_batch 另测单值调用 1 ns 量级）；
  4. 结果与逐位判断完全一致：全量对 int.bit_count，边界/抽样对 32 步逐位循环，
     C 侧四档全量对 p4_popcount 逐词比对（make test）；
  5. 0 与 0xFFFFFFFF 两个边界在每档数据中注入并核验；
  6. 10_000 / 100_000 / 1_000_000 / 10_000_000 四档逐档达标；
  7. 负数按 32 位补码表示计数，同样满足第 2、3 条（负数列表契约 + 1M 补码词计时）。

结果写入 bench/benchmark.db 表 benchmark_batch（python/benchdb.py），
bench/report.py 与 server/app.py + 前端页面从同一张表取数。
退出码：全部达标 0，否则 1（可直接作为 CI/验收命令）。
"""
import array
import ctypes
import json
import os
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "python"))
import perf4  # noqa: E402
import benchdb  # noqa: E402

SIZES = [10_000, 100_000, 1_000_000, 10_000_000]
NS_PER_ELEM_BUDGET = 2.0          # 任务书：单个 <= 2 ns（= 每词 2 ns）
HEADLINE_N = 1_000_000
SEED = 20261210

SPECIAL = [
    0x00000000, 0xFFFFFFFF, 0x00000001, 0x80000000, 0xFFFFFFFE,
    0x7FFFFFFF, 0x55555555, 0xAAAAAAAA, 0x0F0F0F0F, 0xF0F0F0F0,
    0x0000FFFF, 0xFFFF0000, 0x01010101, 0x80808080,
]
NEG_INTS = [-1, -2, -3, -4, -128, -256, -65536, -1000000000,
            -2147483647, -2147483648]
MASK = 0xFFFFFFFF


def popcount_bitwise(x):
    """逐位判断参考：32 次移位 + 与（负数先取 32 位补码）。"""
    x &= MASK
    c = 0
    for i in range(32):
        c += (x >> i) & 1
    return c


def _xorshift_words(n, seed):
    st = (seed ^ 0x9E3779B9) & MASK or 1
    out = array.array("I")
    chunk = []
    for _ in range(n):
        st ^= (st << 13) & MASK
        st ^= st >> 17
        st ^= (st << 5) & MASK
        st &= MASK
        chunk.append(st)
        if len(chunk) >= 200_000:
            out.extend(chunk)
            chunk.clear()
    if chunk:
        out.extend(chunk)
    return out


def gen_words(n, pattern="mixed", seed=SEED):
    """生成 n 个 uint32 词。mixed 在随机数据上注入全部边界值。"""
    if pattern == "zero":
        return array.array("I", [0]) * n
    if pattern == "ones":
        return array.array("I", [0xFFFFFFFF]) * n
    if pattern == "alt":
        return array.array("I", ((0x55555555 if (i & 1) == 0 else 0xAAAAAAAA)
                                 for i in range(n)))
    if pattern == "boundary":
        return array.array("I", (SPECIAL[i % len(SPECIAL)] for i in range(n)))
    if pattern == "negative":
        # 负数的 32 位补码表示（与 Python 侧 x & 0xFFFFFFFF 同形态）
        return array.array("I", (NEG_INTS[i % len(NEG_INTS)] & MASK
                                 for i in range(n)))
    words = _xorshift_words(n, seed ^ n)
    for k, v in enumerate(SPECIAL):
        if k < n:
            words[k] = v
    words[0] = 0x00000000
    words[1] = 0xFFFFFFFF
    words[n - 1] = 0xFFFFFFFF
    if n >= 2:
        words[n - 2] = 0x00000000
    return words


def verify_counts(words, counts):
    """全量对 int.bit_count（C 级独立实现）+ 边界/等距抽样对逐位循环。"""
    n = len(words)
    bad_full = 0
    first_bad = None
    for i, w in enumerate(words):
        if counts[i] != w.bit_count():
            bad_full += 1
            if first_bad is None:
                first_bad = (i, w, counts[i], w.bit_count())
    bit_bad = 0
    idxs = set(range(min(n, len(SPECIAL) + 4)))
    idxs.add(n - 1)
    idxs.add(n - 2)
    step = max(1, n // 20_000)
    idxs.update(range(0, n, step))
    for i in idxs:
        if counts[i] != popcount_bitwise(words[i]):
            bit_bad += 1
    return (bad_full == 0 and bit_bad == 0), {
        "n": n, "bad_vs_bit_count": bad_full, "bad_vs_bitwise_sample": bit_bad,
        "first_bad": first_bad, "bitwise_sample": len(idxs),
    }


def count_crossings(seq):
    """包一层钩子/入口计数器，核实整批恰好 1 进 1 出 1 次 C 调用。"""
    stat = {"in": 0, "out": 0, "c": 0}
    oi, oo, oc = perf4._marshal_in, perf4._marshal_out, perf4._batch_call

    def cin(v):
        stat["in"] += 1
        return oi(v)

    def cout(v):
        stat["out"] += 1
        return oo(v)

    def ccall(*a, **k):
        stat["c"] += 1
        return oc(*a, **k)

    perf4._marshal_in = cin
    perf4._marshal_out = cout
    perf4._batch_call = ccall
    try:
        total, out = perf4.popcount_batch(seq)
    finally:
        perf4._marshal_in = oi
        perf4._marshal_out = oo
        perf4._batch_call = oc
    return stat, total, out


def _median(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2]


def time_raw_kernel(words, reps):
    """直接计时已配置签名的 C 批量入口（指针/视图只建一次），中位数。"""
    n = len(words)
    out = bytearray(n)
    in_view = (perf4._U32 * n).from_buffer(words)
    out_view = (ctypes.c_uint8 * n).from_buffer(out)
    call = perf4._batch_call
    for _ in range(3):
        call(in_view, n, out_view)
    ts = []
    for _ in range(reps):
        t0 = time.perf_counter()
        call(in_view, n, out_view)
        ts.append(time.perf_counter() - t0)
    return _median(ts)


def time_e2e_api(words, reps):
    """计时 Python 批量 API（含两次封送钩子、视图构造、一次 ctypes 调用）。"""
    out = bytearray(len(words))
    for _ in range(3):
        perf4.popcount_batch(words, out)
    ts = []
    for _ in range(reps):
        t0 = time.perf_counter()
        perf4.popcount_batch(words, out)
        ts.append(time.perf_counter() - t0)
    return _median(ts)


def time_baseline_million(words):
    """旧架构复现：100 万次逐条 p4_popcount 调用 = 100 万次封送。"""
    t0 = time.perf_counter()
    sink = 0
    for i in range(HEADLINE_N):
        sink += perf4.popcount(words[i])
    return time.perf_counter() - t0, sink


def run_point(conn, n, pattern, label):
    words = gen_words(n, pattern)
    kernel = perf4.popcount_kernel()

    crossings, total, counts = count_crossings(words)
    correct, verify_detail = verify_counts(words, counts)

    # 负数契约：真正的 Python 负整数走 list 掩码路径（11 个不同补码词重复成批）
    neg_list = [NEG_INTS[i % len(NEG_INTS)] for i in range(max(1, n // 9))]
    neg_total, neg_counts = perf4.popcount_batch(neg_list)
    neg_expect = sum(popcount_bitwise(x) for x in neg_list)
    neg_correct = (neg_total == neg_expect and
                   all(neg_counts[i] == popcount_bitwise(neg_list[i])
                       for i in range(len(neg_list))))

    reps = 25 if n <= 1_000_000 else 7
    c_t = time_raw_kernel(words, reps)
    e_t = time_e2e_api(words, reps)

    budget_s = n * NS_PER_ELEM_BUDGET * 1e-9
    c_ns = c_t / n * 1e9
    e_ns = e_t / n * 1e9
    perf_ok = c_ns <= NS_PER_ELEM_BUDGET and e_t <= budget_s
    cross_ok = crossings == {"in": 1, "out": 1, "c": 1}
    ok = correct and neg_correct and cross_ok and perf_ok

    row_id = benchdb.insert_run(
        conn, algo="popcount", source="bench", pattern=label, kernel=kernel,
        n=n, total_bits=total, c_seconds=c_t, e2e_seconds=e_t,
        budget_seconds=budget_s, ns_per_elem=c_ns, marshals=2,
        correct=int(correct and neg_correct), ok=int(ok),
        detail=json.dumps(verify_detail, ensure_ascii=False),
    )

    row = dict(id=row_id, n=n, pattern=label, kernel=kernel, total_bits=total,
               c_ms=c_t * 1e3, e2e_ms=e_t * 1e3, c_ns_per_elem=c_ns,
               e_ns_per_elem=e_ns, budget_ms=budget_s * 1e3,
               correct=correct, neg_correct=neg_correct,
               crossings=crossings, cross_ok=cross_ok, perf_ok=perf_ok, ok=ok)
    print(f"n={n:>9,} [{label:<8}] 内核={kernel:<6} "
          f"C侧 {c_t*1e3:9.4f} ms ({c_ns:5.3f} ns/词)  "
          f"端到端 {e_t*1e3:9.4f} ms ({e_ns:5.3f} ns/词)  "
          f"预算 {budget_s*1e3:8.3f} ms  "
          f"正确={'✓' if correct else '✗'} 负数={'✓' if neg_correct else '✗'} "
          f"封送={crossings['in']}进{crossings['out']}出/{crossings['c']}C调用 "
          f"{'达标' if ok else '不达标'}")
    return row


def main():
    kernel = perf4.popcount_kernel()
    print("=" * 108)
    print(f"批量 popcount 验收  内核={kernel}  阈值：每词 <= {NS_PER_ELEM_BUDGET:.0f} ns；"
          f"100 万端到端 <= {2.0:.0f} ms；四档 {SIZES}")
    print("=" * 108)

    conn = benchdb.connect()
    rows = []
    baseline = None
    try:
        for n in SIZES:
            label = "mixed"
            rows.append(run_point(conn, n, label, label))
            if n == HEADLINE_N:
                words_1m = gen_words(HEADLINE_N, "mixed")
                # 用与主点同形态的数据复现旧的一百万次封送基线
                baseline_s, baseline_sink = time_baseline_million(words_1m)
                e2e_1m = next(r["e2e_ms"] for r in rows if r["n"] == HEADLINE_N) / 1e3
                baseline = {
                    "n": HEADLINE_N,
                    "calls": HEADLINE_N,
                    "seconds": baseline_s,
                    "ns_per_call": baseline_s / HEADLINE_N * 1e9,
                    "fast_e2e_seconds": e2e_1m,
                    "speedup_vs_batch_e2e": baseline_s / max(e2e_1m, 1e-12),
                    "sink": baseline_sink,
                }
                benchdb.insert_run(
                    conn, algo="popcount-baseline", source="bench",
                    pattern="per-call-ctypes", kernel="p4_popcount(slow-loop)+ctypes",
                    n=HEADLINE_N, total_bits=baseline_sink & 0xFFFFFFFFFFFFFFFF,
                    c_seconds=baseline_s, e2e_seconds=baseline_s,
                    budget_seconds=None, ns_per_elem=baseline_s / HEADLINE_N * 1e9,
                    marshals=HEADLINE_N, correct=1, ok=1,
                    detail=json.dumps({"note": "旧路径：每词一次 ctypes 封送"}),
                )
                print(f"基线对照：旧逐条路径 100 万次封送 = {baseline_s:7.3f} s "
                      f"({baseline['ns_per_call']:7.1f} ns/次)；"
                      f"新批量端到端 = {e2e_1m*1e3:6.3f} ms；"
                      f"加速约 {baseline['speedup_vs_batch_e2e']:7.0f}x")

        # 负数补码在 100 万规模上的吞吐（第 7 条的性能口径）
        neg_row = run_point(conn, HEADLINE_N, "negative", "negative")
        rows.append(neg_row)
    finally:
        conn.close()

    all_ok = all(r["ok"] for r in rows)
    headline = next(r for r in rows if r["n"] == HEADLINE_N and r["pattern"] == "mixed")
    headline_ok = headline["e2e_ms"] <= 2.0 and headline["c_ns_per_elem"] <= 2.0
    all_ok = all_ok and headline_ok

    summary = {"kernel": kernel, "budget_ns_per_elem": NS_PER_ELEM_BUDGET,
               "headline_1m_e2e_ms": headline["e2e_ms"],
               "headline_1m_ok": headline_ok, "all_ok": all_ok,
               "points": rows, "baseline": baseline,
               "db": benchdb.DB_PATH}
    out_json = os.path.join(_HERE, "last_run.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print("-" * 108)
    print(f"100 万头条：端到端 {headline['e2e_ms']:.4f} ms（预算 2.000 ms），"
          f"C 内核 {headline['c_ns_per_elem']:.3f} ns/词（预算 2.000 ns）"
          f" -> {'达标' if headline_ok else '不达标'}")
    print(f"全部条款：{'全部达标 ✅' if all_ok else '存在不达标 ❌'}")
    print(f"基准表：{benchdb.DB_PATH}（表 benchmark_batch）")
    print(f"机器可读结果：{out_json}")
    print(json.dumps({"all_ok": all_ok,
                      "headline_1m_e2e_ms": headline["e2e_ms"],
                      "points": [{k: r[k] for k in ("n", "pattern", "c_ms", "e2e_ms",
                                                    "c_ns_per_elem", "ok")} for r in rows]},
                     ensure_ascii=False))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
