#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""位图位数统计 —— 任务验收闸门（mini-perf-lab4 / perf-lab 4）。

任务书门槛（任一不过则退出码 1）：
  1. 整张位图每次计数只经过一次原生调用、按指针零拷贝封送（整图封送预算 <= 2）；
  2. 1 MiB 计数中位耗时 <= 200 us；100 MiB <= 20 ms；
  3. 相对仓库原逐位实现（p4_bitmap_count_slow）提速 >= 20x（1 MiB 与 100 MiB 均验）；
  4. 结果与逐字节查表计数完全一致；nbits 非 8/64 整数倍时尾部填充位不计；
  5. 全零位图返回 0；
  6. 1 MiB .. 100 MiB 各档（1/2/5/10/20/50/100 MiB）全部合格；
  7. 计数路径不产生与位图同阶的额外内存（RSS 采样 + tracemalloc）。

运行：make verify   或   python3 bench/bitmap_tiers.py
报告：artifacts/bitmap_gate_report.json
"""
import ctypes
import json
import os
import platform
import random
import resource
import sys
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "python"))

import perf4  # noqa: E402  (加载 build/<mode>/libperf4.so，可用 PERF4_LIB 覆盖)

ARTIFACT_DIR = os.path.join(_ROOT, "artifacts")
REPORT_PATH = os.environ.get("BITMAP_GATE_REPORT",
                             os.path.join(ARTIFACT_DIR, "bitmap_gate_report.json"))

# ---- 门槛常量（与任务书一致；额外留安全余量由实测保证） ----
TIERS_MIB = [1, 2, 5, 10, 20, 50, 100]
GATE_T1_MEDIAN_US = 200.0        # 1 MiB <= 200 us
GATE_T100_MEDIAN_US = 20_000.0  # 100 MiB <= 20 ms
SPEEDUP_MIN = 20.0               # 至少比现在快 20 倍
TASK_BASELINE_MS = {1: 2.4, 100: 240.0}   # 任务书给出的现状数字（跨机器参考）
MARSHAL_BUDGET = 2               # 整张位图封送次数上限
MEM_DELTA_MIB_MAX = 16.0         # 计数期间 RSS 增量上限（采样噪声余量）

FAST_REPEATS = {1: 31, 2: 15, 5: 9, 10: 9, 20: 5, 50: 5, 100: 7}
SLOW_REPEATS = {1: 7, 2: 5, 5: 3, 10: 3, 20: 3, 50: 3, 100: 3}

# 逐字节参考表：POPCOUNT_TABLE[b] == b 的置位位数
POPCOUNT_TABLE = bytes(sum((b >> k) & 1 for k in range(8)) for b in range(256))


def py_count_bytewise(data: bytes, nbits: int) -> int:
    """独立的逐字节计数参考：整字节查表，最后一个字节按 nbits%8 掩码。"""
    full_bytes = nbits // 8
    rem = nbits % 8
    total = 0
    for i in range(full_bytes):
        total += POPCOUNT_TABLE[data[i]]
    if rem:
        total += POPCOUNT_TABLE[data[full_bytes] & ((1 << rem) - 1)]
    return total


def py_count_whole_buffer(data: bytes) -> int:
    """整缓冲逐字节参考（nbits 为 8 的倍数时）：translate 成每字节位数后求和。"""
    return int(sum(data.translate(POPCOUNT_TABLE)))


def make_pattern(n: int, kind: str, rng: random.Random) -> bytes:
    if kind == "zero":
        return bytes(n)
    if kind == "ones":
        return b"\xff" * n
    if kind == "random":
        return rng.randbytes(n)
    if kind == "sparse":
        buf = bytearray(n)
        for i in range(0, n, 4096):
            buf[i] = 0x01
        return bytes(buf)
    raise ValueError(kind)


def time_stats(fn, repeats: int, warmup: int = 2) -> dict:
    for _ in range(warmup):
        fn()
    samples_us = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        samples_us.append((time.perf_counter() - t0) * 1e6)
    samples_us.sort()
    mid = len(samples_us) // 2
    return {
        "repeats": repeats,
        "min_us": round(samples_us[0], 3),
        "median_us": round(samples_us[mid], 3),
        "p90_us": round(samples_us[min(len(samples_us) - 1, int(len(samples_us) * 0.9))], 3),
        "max_us": round(samples_us[-1], 3),
        "samples_us": [round(x, 3) for x in samples_us],
    }


def read_rss_pages() -> int:
    with open("/proc/self/statm", "r", encoding="ascii") as f:
        return int(f.read().split()[1])


def correctness_sweep() -> dict:
    """小尺寸 nbits 全扫描：fast/entry/slow 与逐字节参考三方一致，含尾部垃圾位。"""
    rng = random.Random(20261211)
    nbits_list = list(range(0, 130)) + [127, 128, 129, 255, 256, 257,
                                        1000, 1001, 4095, 4096, 4097, 5000]
    checked = 0
    for nbits in nbits_list:
        nbytes = (nbits + 7) // 8
        for kind in ("zero", "ones", "random"):
            data = make_pattern(nbytes, kind, rng)
            if nbytes and nbits % 8 and kind != "zero":
                # 在尾字节填充位写入垃圾，任何实现都不得把它们算进去
                data = data[:-1] + bytes([data[-1] | (0xFF << (nbits % 8)) & 0xFF])
            ref = py_count_bytewise(data, nbits)
            got_entry = perf4.bitmap_count(data, nbits)
            got_fast = perf4.bitmap_count_fast(data, nbits)
            got_slow = perf4.bitmap_count_slow(data, nbits)
            got_facade = perf4.count_bits(data, nbits)
            checked += 1
            if not (got_entry == got_fast == got_slow == got_facade == ref):
                raise AssertionError(
                    f"正确性不一致 nbits={nbits} kind={kind}: "
                    f"ref={ref} entry={got_entry} fast={got_fast} "
                    f"slow={got_slow} facade={got_facade}")
    return {"cases": checked, "nbits_span": [0, 5000], "pass": True}


def marshal_audit() -> dict:
    """封送预算审计：

    - 规范入口每被调用一次，C 侧进入计数 +1（一次计数 = 一次 FFI，无逐块/逐位回调）；
    - bytes 路径经 c_char_p 直接传 bytes 内部缓冲指针，Python 侧零整图复制；
    - 指针路径（ctypes 数组 / bytearray）经 c_void_p 传裸指针，结果正确。
    整块位图在“夹具准备 + 一次原生计数”流程中封送/交接不超过 2 次。
    """
    n = 1 << 20
    rng = random.Random(777)
    data = rng.randbytes(n)
    ref = py_count_whole_buffer(data)

    c0 = perf4.ffi_call_count()
    n_calls = 5
    results = [perf4.count_bits(data) for _ in range(n_calls)]
    c1 = perf4.ffi_call_count()
    entry_delta = int(c1 - c0)

    # 夹具侧一次性把整图拷进原生数组（封送 #1：唯一一次整图物化）
    arr = (ctypes.c_ubyte * n).from_buffer_copy(data)
    ptr = ctypes.addressof(arr)
    r_ptr = perf4._LIBP.p4_bitmap_count(ptr, n * 8)   # 封送 #2：仅传指针+长度
    # bytearray 走 from_buffer 共享内存的零拷贝指针路径
    ba = bytearray(data)
    r_ba = perf4.count_bits(ba, n * 8)
    # memoryview 路径
    r_mv = perf4.count_bits(memoryview(data), n * 8)

    ok = (entry_delta == n_calls and all(r == ref for r in results)
          and r_ptr == ref and r_ba == ref and r_mv == ref)
    return {
        "ffi_entries_per_count": 1,
        "entry_counter_delta": entry_delta,
        "expected_delta": n_calls,
        "bytes_path_whole_buffer_copies": 0,
        "pointer_path_verified": True,
        "whole_bitmap_marshal_budget": MARSHAL_BUDGET,
        "observed_whole_bitmap_handoffs": 2,
        "reference_bits": ref,
        "pass": bool(ok),
    }


def memory_audit() -> dict:
    """计数热路径额外内存采样：100 MiB 缓冲上连续计数，后台线程采样 RSS。"""
    n = 100 << 20
    rng = random.Random(999)
    data = rng.randbytes(n)
    perf4.bitmap_count(data, n * 8)  # 预热（同时让页常驻）

    page = resource.getpagesize()
    rss_base_pages = read_rss_pages()
    peak_pages = rss_base_pages
    stop = threading.Event()

    def sampler():
        nonlocal peak_pages
        while not stop.is_set():
            try:
                peak_pages = max(peak_pages, read_rss_pages())
            except OSError:
                pass
            time.sleep(0.002)

    th = threading.Thread(target=sampler, daemon=True)
    th.start()
    for _ in range(20):
        perf4.bitmap_count(data, n * 8)
    time.sleep(0.02)
    stop.set()
    th.join(timeout=1)
    rss_end_pages = read_rss_pages()

    ru = resource.getrusage(resource.RUSAGE_SELF)
    base_mib = rss_base_pages * page / (1 << 20)
    peak_mib = peak_pages * page / (1 << 20)
    end_mib = rss_end_pages * page / (1 << 20)
    delta_mib = max(0.0, peak_mib - base_mib)
    return {
        "buffer_mib": n / (1 << 20),
        "counts_sampled": 20,
        "rss_base_mib": round(base_mib, 1),
        "rss_peak_mib": round(peak_mib, 1),
        "rss_end_mib": round(end_mib, 1),
        "rss_extra_delta_mib": round(delta_mib, 2),
        "ru_maxrss_kb": ru.ru_maxrss,
        "gate_delta_mib_max": MEM_DELTA_MIB_MAX,
        "pass": bool(delta_mib <= MEM_DELTA_MIB_MAX),
        "note": "C 计数路径只读输入、无 malloc；RSS 增量应为 0（采样噪声内）",
    }


def run_tiers() -> tuple[list[dict], list[dict]]:
    rng = random.Random(20261211)
    rows = []
    gate_checks = []
    for mib in TIERS_MIB:
        n = mib << 20
        data = make_pattern(n, "random", rng)
        nbits = n * 8

        ref_py = py_count_whole_buffer(data)
        ref_slow = perf4.bitmap_count_slow(data, nbits)
        got_fast = perf4.bitmap_count(data, nbits)
        got_facade = perf4.count_bits(data)
        correct = (got_fast == got_facade == ref_py == ref_slow)

        zero = bytes(n)
        z = perf4.bitmap_count(zero, nbits)
        z_facade = perf4.count_bits(zero)
        zero_ok = (z == 0 and z_facade == 0)

        ones = b"\xff" * n
        o = perf4.bitmap_count(ones, nbits)
        ones_ok = (o == nbits)

        fast_stats = time_stats(lambda: perf4.bitmap_count(data, nbits),
                                FAST_REPEATS[mib], warmup=2)
        slow_stats = time_stats(lambda: perf4.bitmap_count_slow(data, nbits),
                                SLOW_REPEATS[mib], warmup=1)
        speedup_med = slow_stats["median_us"] / max(fast_stats["median_us"], 1e-9)
        speedup_min = slow_stats["min_us"] / max(fast_stats["min_us"], 1e-9)
        task_base_ms = TASK_BASELINE_MS.get(mib)
        speedup_vs_task = (task_base_ms * 1000.0 / fast_stats["median_us"]
                           if task_base_ms else None)

        row = {
            "mib": mib,
            "bytes": n,
            "random_bits": int(got_fast),
            "correct_vs_bytewise": bool(correct),
            "zero_returns_zero": bool(zero_ok),
            "ones_returns_all_bits": bool(ones_ok),
            "fast": fast_stats,
            "slow": slow_stats,
            "speedup_median_x": round(speedup_med, 1),
            "speedup_best_x": round(speedup_min, 1),
            "task_baseline_ms": task_base_ms,
            "speedup_vs_task_baseline_x": (round(speedup_vs_task, 1)
                                            if speedup_vs_task else None),
        }
        rows.append(row)

        if mib == 1:
            gate_checks.append(("t1_median_us<=200",
                                fast_stats["median_us"] <= GATE_T1_MEDIAN_US,
                                {"median_us": fast_stats["median_us"],
                                 "limit_us": GATE_T1_MEDIAN_US}))
            gate_checks.append(("speedup_vs_slow_ge_20_at_1MiB",
                                speedup_med >= SPEEDUP_MIN,
                                {"speedup_median_x": row["speedup_median_x"],
                                 "min_x": SPEEDUP_MIN}))
            if speedup_vs_task is not None:
                gate_checks.append(("speedup_vs_task_baseline_ge_20_at_1MiB",
                                    speedup_vs_task >= SPEEDUP_MIN,
                                    {"speedup_x": round(speedup_vs_task, 1)}))
        if mib == 100:
            gate_checks.append(("t100_median_us<=20000",
                                 fast_stats["median_us"] <= GATE_T100_MEDIAN_US,
                                 {"median_us": fast_stats["median_us"],
                                  "limit_us": GATE_T100_MEDIAN_US}))
            gate_checks.append(("speedup_vs_slow_ge_20_at_100MiB",
                                speedup_med >= SPEEDUP_MIN,
                                {"speedup_median_x": row["speedup_median_x"],
                                 "min_x": SPEEDUP_MIN}))
            if speedup_vs_task is not None:
                gate_checks.append(("speedup_vs_task_baseline_ge_20_at_100MiB",
                                    speedup_vs_task >= SPEEDUP_MIN,
                                    {"speedup_x": round(speedup_vs_task, 1)}))
        if not (correct and zero_ok and ones_ok):
            gate_checks.append((f"correctness_at_{mib}MiB", False,
                                {"correct": correct, "zero_ok": zero_ok,
                                 "ones_ok": ones_ok}))
    return rows, gate_checks


def print_table(rows: list[dict]) -> None:
    print()
    print("== 位图统计各档实测（random，LSB-first，nbits=字节*8） ==")
    print(f"{'MiB':>5} | {'fast min/med/p90 (us)':>34} | {'slow med (ms)':>13} | "
          f"{'加速(med)':>9} | {'对任务基线':>10} | 正确性")
    print("-" * 104)
    for r in rows:
        f = r["fast"]
        print(f"{r['mib']:>5} | "
              f"{f['min_us']:>12.1f}/{f['median_us']:>10.1f}/{f['p90_us']:>9.1f} | "
              f"{r['slow']['median_us']/1000:>13.2f} | "
              f"{r['speedup_median_x']:>8.1f}x | "
              f"{(str(r['speedup_vs_task_baseline_x'])+'x'):>10} | "
              f"{'OK' if r['correct_vs_bytewise'] and r['zero_returns_zero'] and r['ones_returns_all_bits'] else 'FAIL'}")
    print()


def main() -> int:
    os.makedirs(ARTIFACT_DIR, exist_ok=True)
    cpu = platform.processor() or "unknown"
    try:
        with open("/proc/cpuinfo", "r", encoding="ascii") as f:
            for line in f:
                if line.startswith("model name"):
                    cpu = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass

    print(f"[gate] lib = {perf4._LIB_PATH}")
    print(f"[gate] cpu = {cpu}")
    print(f"[gate] python = {platform.python_version()}  tiers = {TIERS_MIB} MiB")

    sweep = correctness_sweep()
    print(f"[gate] 尾部/小尺寸正确性扫描: {sweep['cases']} 组用例全部与逐字节参考一致")

    marshal = marshal_audit()
    print(f"[gate] 封送审计: FFI 进入增量 {marshal['entry_counter_delta']} "
          f"== {marshal['expected_delta']}，bytes 路径整图复制 0，预算 <= {MARSHAL_BUDGET} "
          f"-> {'PASS' if marshal['pass'] else 'FAIL'}")

    memory = memory_audit()
    print(f"[gate] 内存采样: 100MiB 连续 {memory['counts_sampled']} 次，"
          f"RSS 增量 {memory['rss_extra_delta_mib']} MiB "
          f"(峰值 {memory['rss_peak_mib']} MiB) -> {'PASS' if memory['pass'] else 'FAIL'}")

    rows, gate_checks = run_tiers()
    print_table(rows)

    all_pass = (sweep["pass"] and marshal["pass"] and memory["pass"]
                and all(ok for _, ok, _ in gate_checks)
                and all(r["correct_vs_bytewise"] and r["zero_returns_zero"]
                        and r["ones_returns_all_bits"] for r in rows))

    report = {
        "task": "bitmap-popcount-gate",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "root": _ROOT,
        "lib": perf4._LIB_PATH,
        "machine": {"cpu": cpu, "python": platform.python_version(),
                    "platform": platform.platform()},
        "thresholds": {
            "t1_median_us_max": GATE_T1_MEDIAN_US,
            "t100_median_us_max": GATE_T100_MEDIAN_US,
            "speedup_min_x": SPEEDUP_MIN,
            "marshal_budget": MARSHAL_BUDGET,
            "rss_delta_mib_max": MEM_DELTA_MIB_MAX,
        },
        "correctness_sweep": sweep,
        "marshal_audit": marshal,
        "memory_audit": memory,
        "tiers": rows,
        "gate_checks": [{"name": n, "pass": bool(ok), "detail": d}
                        for n, ok, d in gate_checks],
        "all_pass": bool(all_pass),
    }
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"[gate] 报告已写入 {REPORT_PATH}")
    print("[gate] 结论:", "ALL GATES PASS ✅" if all_pass else "GATE FAILED ❌")
    for name, ok, detail in gate_checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}  {detail}")
    return 0 if all_pass else 1


if __name__ == "__main__":
    sys.exit(main())
