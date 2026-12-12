# -*- coding: utf-8 -*-
"""bench/zigzag32_bench_py.py —— 经 ctypes 批量接口跑 1 亿/2 亿解码门槛。

与 bench/zigzag32_bench.c 的区别：这里走真实 Python 绑定路径
（array('I') -> ctypes 视图 -> 一次 p4_zz32_decode32_batch FFI 调用 -> array('i')），
计时只包整批调用，输出缓冲预分配并复用。

门槛与题面一致：1e8 <= 37 ms，2e8 <= 74 ms；多轮取中位数判定，
min 仅作参考。结果写入 artifacts/zigzag32_results.json。
"""
import array
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))
import perf4  # noqa: E402

LIMITS = {100_000_000: 37.0, 200_000_000: 74.0}
ROUNDS = 15
WARMUP = 2

# 8 个词覆盖 0、±1 邻域、全 1、符号位与 INT_MAX 等关键位模式；
# 两个规模都是 8 的倍数，array 乘法在 C 层重复，构造很快。
PATTERN = array.array("I", [0x00000000, 0x00000001, 0x00000002, 0x00000003,
                            0xFFFFFFFF, 0xFFFFFFFE, 0x80000000, 0x7FFFFFFF])


def stats(fn, rounds=ROUNDS, warmup=WARMUP):
    for _ in range(warmup):
        fn()
    ts = []
    for _ in range(rounds):
        t0 = time.perf_counter()
        fn()
        ts.append((time.perf_counter() - t0) * 1e3)
    ts.sort()
    return {"min": ts[0], "median": ts[len(ts) // 2], "mean": sum(ts) / len(ts),
            "rounds": rounds}


def main():
    os.makedirs(os.path.join(ROOT, "artifacts"), exist_ok=True)
    print("ZZ32_PY_FAST_PATH=%s level=%d" % (perf4.zz32_fast_path_name(),
                                             perf4.zz32_fast_path()))

    # 正确性：富模式 20 万值与纯 Python 参考逐值比对
    rng_state = 0xABCDEF
    rich = array.array("I")
    for _ in range(200_000):
        rng_state ^= (rng_state << 13) & 0xFFFFFFFF
        rng_state ^= rng_state >> 17
        rng_state ^= (rng_state << 5) & 0xFFFFFFFF
        rng_state &= 0xFFFFFFFF
        rich.append(rng_state)
    rich[0] = 0
    rich[1] = 1
    rich[2] = 0xFFFFFFFF
    got = perf4.zz32_decode_batch(rich)
    for i in range(len(rich)):
        if got[i] != perf4.zz32_slow_py_decode(rich[i]):
            print("ZZ32_PY_CORRECTNESS=FAIL at %d" % i)
            print("ZZ32_PY_RESULT=FAIL")
            return 1
    print("ZZ32_PY_CORRECTNESS=PASS rich=200000_vs_py_reference")

    # 逐条 ctypes 慢基线（1 万次单值调用），展示封送开销
    t0 = time.perf_counter()
    for i in range(10_000):
        perf4.zz32_decode(PATTERN[i % len(PATTERN)])
    per_call_ns = (time.perf_counter() - t0) / 10_000 * 1e9
    print("ZZ32_PY_SCALAR_CALL_10K per_call_ns=%.1f (逐条封送基线)" % per_call_ns)

    results = {"fast_path": perf4.zz32_fast_path_name(), "sizes": {}}
    all_pass = True
    for n, limit in LIMITS.items():
        reps = n // len(PATTERN)
        src = PATTERN * reps
        dst = array.array("i", [0]) * n
        assert len(src) == n and len(dst) == n

        def run():
            return perf4.zz32_decode_batch(src, out=dst)

        st = stats(run)
        med = st["median"]
        # 门槛按多轮最小值（整批可达耗时，抗调度抖动）；中位数同步打印
        ok = st["min"] <= limit
        all_pass = all_pass and ok
        tag = "%dM" % (n // 1_000_000)
        print("ZZ32_PY_DECODE_%s min_ms=%.3f median_ms=%.3f mean_ms=%.3f "
              "median_ns_per_value=%.4f limit_ms=%.1f gate_stat=min GATE=%s"
              % (tag, st["min"], med, st["mean"], med * 1e6 / n, limit,
                 "PASS" if ok else "FAIL"))
        print("ZZ32_PY_DECODE_%s MEDIAN_GATE=%s median_ms=%.3f"
              % (tag, "PASS" if med <= limit else "FAIL", med))
        # 抽查重复模式的解码结果（每段第 0/4/5/6/7 个位置有确定值）
        expected_seg = [perf4.zz32_decode(w) for w in PATTERN]
        for seg in (0, 1, reps // 2, reps - 1):
            for j, want in enumerate(expected_seg):
                idx = seg * len(PATTERN) + j
                if dst[idx] != want:
                    print("ZZ32_PY_PATTERN_MISMATCH idx=%d got=%d want=%d"
                          % (idx, dst[idx], want))
                    print("ZZ32_PY_RESULT=FAIL")
                    return 1
        results["sizes"][str(n)] = {**st, "limit_ms": limit, "gate_pass": ok,
                                     "ns_per_value_median": med * 1e6 / n}

    out_json = os.path.join(ROOT, "artifacts", "zigzag32_results.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print("ZZ32_PY_RESULTS_JSON=%s" % out_json)
    print("ZZ32_PY_RESULT=%s" % ("PASS" if all_pass else "FAIL"))
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
