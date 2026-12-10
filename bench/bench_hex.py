#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Hex 编码专项基准（make bench-hex）。

复现任务叙述的三个观测点并对照硬指标：
  * 4800 B 逐字节转换的慢路径（纯 Python）与任务基线锚点 12 µs；
  * 规模 4800 -> 960,000 B（200 倍）耗时近似线性增长；
  * 硬指标：4800 B 编一次 <= 1 µs、10 MB <= 2 ms、相对逐字节转换 >= 20×、
    结果与 bytes.hex()/独立逐字节参考完全一致、输出恰为 2 倍长、
    调用窗口额外堆 <= 输出的 20%。

每档结果通过 hex_service 走生产入口并写入 SQLite 编码表
（build/bench/hex_encoding.sqlite 的 hex_encoding 表，含完整编码串），
前端 /api/records 与 server/app.py 读的是同一套表结构。

权威的八条判据验收与 artifacts 报告在 bench/hex_acceptance.py。
"""
import os
import platform
import statistics
import sys
import time
import tracemalloc

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))

import perf4  # noqa: E402
import hex_service as hs  # noqa: E402
from hex_db import HexDB  # noqa: E402

TASK_ANCHOR_4800_US = 12.0      # 任务叙述：4800 B 基线 12 µs
GATE_4800_US = 1.0              # 硬指标：编一次不超过 1 µs
GATE_10M_MS = 2.0               # 硬指标：十兆不超过 2 ms
HEAP_EXTRA_RATIO = 0.20         # 堆多占 <= 输出的两成

SIZES = [
    ("4800", 4_800, 401),
    ("960000", 960_000, 51),
    ("10M", 10_000_000, 15),
]
DB_PATH = os.path.join(ROOT, "build", "bench", "hex_encoding.sqlite")


def pattern(n):
    return bytes((i * 37) % 256 for i in range(n))


def best_samples(fn, runs, warm=30):
    for _ in range(warm):
        fn()
    samples = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1e6)  # µs
    return min(samples), statistics.median(samples), samples


def heap_extra_ratio(n):
    """预热后在 tracemalloc 窗口内调一次生产入口，算“超出结果本身”的堆。"""
    data = pattern(n)
    perf4.hex_encode(data)  # 预热（分配器/指令缓存稳态）
    tracemalloc.start(5)
    out = perf4.hex_encode(data)
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    extra = max(0, peak - len(out))
    return extra / max(1, len(out)), peak, len(out)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print("=" * 78)
    print("Hex 整批编码基准  内核=%s  Python=%s  %s %s CPU=%s"
          % (perf4.hex_kernel_kind(), platform.python_version(),
             platform.system(), platform.machine(), os.cpu_count()))
    try:
        print("loadavg:", " ".join("%.2f" % x for x in os.getloadavg()))
    except Exception:
        pass
    print("=" * 78)

    # ---- 慢路径基线：独立纯 Python 逐字节转换（4800 档） ----
    n0 = 4800
    d0 = pattern(n0)
    py_best, py_med, _ = best_samples(lambda: hs.bytewise_hex(d0), 51, warm=5)
    print("\n[基线] 4800 B 纯 Python 逐字节转换: best=%.1f µs med=%.1f µs"
          % (py_best, py_med))
    print("       任务叙述锚点: %.0f µs（不同机器/实现的叙述值，仅作对照）"
          % TASK_ANCHOR_4800_US)
    naive_best, _, _ = best_samples(lambda: perf4.hex_encode_naive_c(d0), 201)
    print("       仓库原始 p4_hex_encode + ctypes 包装: best=%.2f µs" % naive_best)

    # ---- 三档快路径计时 + 正确性 + 堆 ----
    rows = []
    first_best_4800 = None
    best_10m_ms = None
    for name, n, runs in SIZES:
        data = pattern(n)
        fast_best_us, fast_med_us, _ = best_samples(
            lambda: perf4.hex_encode(data), runs)
        out = perf4.hex_encode(data)  # 再取一次用于核对/落库
        ref = data.hex().encode("ascii")
        match_builtin = out == ref
        match_bytewise = out == hs.bytewise_hex_bytes(data)
        rt = hs.roundtrip_ok(out, data)
        ratio, peak, outlen = heap_extra_ratio(n)
        rows.append((name, n, fast_best_us, fast_med_us, match_builtin,
                     match_bytewise, rt, ratio))
        print("\n[快路径] %-7s n=%9d  out=%9d" % (name, n, len(out)))
        print("         best=%9.3f µs  med=%9.3f µs  吞吐=%7.2f MB/s(输入)"
              % (fast_best_us, fast_med_us, n / (fast_best_us * 1e-6) / 1e6))
        print("         与 bytes.hex 一致=%s  与逐字节参考一致=%s  往返=%s"
              % (match_builtin, match_bytewise, rt))
        print("         tracemalloc 峰值=%d B，额外堆/输出=%.3f%%（限 20%%）"
              % (peak, ratio * 100))
        if n == 4800:
            first_best_4800 = fast_best_us
        if n == 10_000_000:
            best_10m_ms = fast_best_us / 1000.0

    # ---- 缩放线性度：4800 -> 960000 是 200 倍 ----
    t4800 = rows[0][2]
    t960k = rows[1][2]
    print("\n[缩放] 字节 4800 -> 960,000（%.0f×）；最佳耗时 %.3f -> %.3f µs"
          "（%.1f×），每字节 %.3f -> %.3f ns"
          % (960_000 / 4800, t4800, t960k, t960k / t4800,
             t4800 / 4800 * 1000, t960k / 960_000 * 1000))

    # ---- 二十倍对照（对真实逐字节参考，同脚本同量法） ----
    speedup_py = py_best / first_best_4800
    anchor_speedup = TASK_ANCHOR_4800_US / first_best_4800
    print("\n[加速] 4800 档相对本脚本实测逐字节参考 %.1f×（硬目标 20×）；"
          "相对任务锚点 12µs 为 %.1f×" % (speedup_py, anchor_speedup))

    # ---- 硬指标判定 ----
    gate_4800_ok = first_best_4800 <= GATE_4800_US
    gate_10m_ok = best_10m_ms <= GATE_10M_MS
    heap_ok = all(r[7] <= HEAP_EXTRA_RATIO for r in rows)
    correct_ok = all(r[4] and r[5] and r[6] for r in rows)
    speedup_ok = speedup_py >= 20.0
    print("\n" + "=" * 78)
    print("硬指标：4800≤1µs %s（best %.3f µs）｜ 10MB≤2ms %s（best %.3f ms）"
          % ("PASS" if gate_4800_ok else "FAIL", first_best_4800,
             "PASS" if gate_10m_ok else "FAIL", best_10m_ms))
    print("        20× 加速 %s（实测 %.1f×）｜ 完全一致+往返 %s ｜ "
          "堆≤两成 %s"
          % ("PASS" if speedup_ok else "FAIL", speedup_py,
             "PASS" if correct_ok else "FAIL", "PASS" if heap_ok else "FAIL"))
    print("=" * 78)

    # ---- 落 SQLite 编码表（走服务层生产入口 + 账本） ----
    db = HexDB(DB_PATH)
    ledger = hs.HexMarshalLedger()
    for name, n, _runs in SIZES:
        data = pattern(n)
        result = hs.encode_batch(data, ledger=ledger, check_roundtrip=True)
        rowid = db.record_batch(result)
        print("落表 hex_encoding id=%-3d %-7s in=%9d out=%9d encode=%9.3f ms "
              "crossings=%d rt=%s"
              % (rowid, name, result["length"], result["output_length"],
                 result["elapsed_ms"], result["marshal_crossings"],
                 result["roundtrip_ok"]))
    print("编码表：%s" % DB_PATH)
    print("表汇总：", db.summary())
    checked, bad = db.verify_stored_roundtrip(limit=10)
    print("库内编码串自检：checked=%d bad=%s" % (checked, bad))
    db.close()

    ok = gate_4800_ok and gate_10m_ok and heap_ok and correct_ok and speedup_ok
    print("\nBENCH_HEX_RESULT %s" % ("ALL_GATES_PASS" if ok else "SOME_GATE_FAIL"))
    return 0 if correct_ok else 1


if __name__ == "__main__":
    sys.exit(main())
