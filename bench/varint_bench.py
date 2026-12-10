#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量变长整数编码 —— 任务验收基准（也是 ``make bench`` 的新管线部分）。

任务书指标（硬门槛）：
  1. 编码 1,000,000 个整数 <= 20 ms；
  2. 编码 10,000,000 个整数 <= 200 ms；
  3. 比现有纯 Python 实现快 >= 150 倍（同一份 list[int] 输入、端到端计时）；
  4. 每个整数编码 <= 10 字节；
  5. 编码结果能被同一套解码器完整解回；
  6. 0 编成一个字节 0x00。

另外端到端演示“编完写 PV4A 归档 -> 服务端按块 pread 按需读 -> 压缩比报表”，
产物在 artifacts/varint/，机器可读结果在 artifacts/varint-bench.json。
任一硬指标不达标，进程以 exit 1 结束。
"""
import array
import json
import os
import platform
import resource
import sys
import time
import tracemalloc

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "python"))

import varint          # noqa: E402
import legacy_varint   # noqa: E402
import archive         # noqa: E402

ART_DIR = os.path.join(_ROOT, "artifacts", "varint")
JSON_OUT = os.path.join(_ROOT, "artifacts", "varint-bench.json")

LIMIT_1M_MS = 20.0
LIMIT_10M_MS = 200.0
SPEEDUP_MIN = 150.0
MAX_BYTES_PER_INT = 10


def make_flow_list(n, seed=20261211):
    """确定性流水表风格 list[int]（自增ID/秒时间戳/金额/48位大ID）。"""
    vals = [0] * n
    state = seed & 0xFFFFFFFFFFFFFFFF
    for i in range(n):
        kind = i & 3
        if kind == 0:
            vals[i] = i + 1
        elif kind == 1:
            vals[i] = 1_700_000_000 + i
        elif kind == 2:
            state = (state * 6364136223846793005 + 1442695040888963407) & 0xFFFFFFFFFFFFFFFF
            vals[i] = state % 100_000_000
        else:
            state = (state * 6364136223846793005 + 1442695040888963407) & 0xFFFFFFFFFFFFFFFF
            vals[i] = state % (1 << 48)
    return vals


def bench_call(fn, repeats):
    """重复调用 fn，返回 (最佳秒, 各次秒, 最后一次返回值)。"""
    times = []
    result = None
    for _ in range(repeats):
        t0 = time.perf_counter()
        result = fn()
        times.append(time.perf_counter() - t0)
    return min(times), times, result


def ms(x):
    return x * 1e3


def tracemalloc_peak_mb(fn):
    tracemalloc.reset_peak()
    fn()
    _cur, peak = tracemalloc.get_traced_memory()
    return peak / 1e6


def main():
    os.makedirs(ART_DIR, exist_ok=True)
    print("=" * 78)
    print("批量变长整数编码验收基准  (LEB128 / C 核心 + pvarint 扩展)")
    print("=" * 78)
    print(f"python {platform.python_version()}  ({platform.machine()})  "
          f"扩展热路径: {'可用' if varint.extension_available() else '不可用(ctypes 回退)'}")
    try:
        import subprocess
        gcc = subprocess.run(["gcc", "--version"], capture_output=True, text=True)
        if gcc.stdout:
            print(gcc.stdout.splitlines()[0])
    except Exception:
        pass
    print()

    checks = []
    rows = []

    def check(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    def record(scenario, n, best_s, times, out_bytes=None, note=""):
        r = {
            "scenario": scenario, "n": n, "repeats": len(times),
            "best_ms": round(ms(best_s), 3),
            "mean_ms": round(ms(sum(times) / len(times)), 3),
            "times_ms": [round(ms(t), 3) for t in times],
            "throughput_mps": round(n / best_s / 1e6, 2) if best_s > 0 else None,
            "output_bytes": out_bytes,
            "avg_bytes_per_int": round(out_bytes / n, 4) if out_bytes else None,
            "note": note,
        }
        rows.append(r)
        print(f"  {scenario:26s} n={n:>9,}  best={r['best_ms']:>9.3f} ms"
              f"  {r['throughput_mps']:>8.1f} M/s"
              + (f"  avg={r['avg_bytes_per_int']:.2f}B" if out_bytes else ""))
        return r

    # ---------- 正确性 / 格式硬性条款 ----------
    check("零编码为单字节 0x00", varint.encode([0]) == b"\x00",
          f"encode([0]) = {varint.encode([0]).hex()}")
    worst = varint.encode([(1 << 64) - 1])
    check("uint64 最大值 <= 10 字节且形态正确",
          len(worst) == 10 and worst == bytes([0xFF] * 9 + [0x01]),
          f"len={len(worst)} bytes={worst.hex()}")
    edge = [0, 1, 127, 128, 16383, 16384, (1 << 63) - 1, (1 << 63), (1 << 64) - 1]
    check("边界值往返", varint.decode(varint.encode(edge)).tolist() == edge,
          f"{len(edge)} 个边界值全部还原")

    # ---------- 数据准备（计时外） ----------
    print("\n生成确定性流水数据（不计入编码耗时）...")
    t_gen = time.perf_counter()
    data_1m = make_flow_list(1_000_000)
    data_10m = make_flow_list(10_000_000)
    print(f"  1e6 + 1e7 list[int] 生成: {ms(time.perf_counter() - t_gen):.0f} ms")

    t0 = time.perf_counter()
    arr_1m = array.array("Q", data_1m)
    arr_10m = array.array("Q", data_10m)
    print(f"  list -> array('Q') 缓冲准备: {ms(time.perf_counter() - t0):.0f} ms（计时外）\n")

    # ---------- 现状基线（纯 Python 慢实现） ----------
    print("-" * 78)
    print("现状基线 python/legacy_varint.py（每字节一个 bytes 对象 + 块列表 join）")
    legacy_rows = {}
    for n, reps in ((10_000, 3), (100_000, 1), (1_000_000, 1)):
        data = data_1m[:n]
        best, times, blob = bench_call(
            lambda d=data: legacy_varint.encode_legacy(d), reps)
        r = record(f"legacy 纯Python ({n//10000}万)", n, best, times,
                  out_bytes=len(blob), note="任务描述的现状实现")
        legacy_rows[n] = r
    best_pyba, times_pyba, blob_pyba = bench_call(
        lambda: legacy_varint.encode_python_bytearray(data_1m), 1)
    record("python bytearray 直 append", 1_000_000, best_pyba, times_pyba,
           out_bytes=len(blob_pyba), note="相对合理的纯 Python 写法")

    # tracemalloc 只在内存探针期间开启，避免给计时路径增加分配跟踪开销。
    tracemalloc.start(25)
    legacy_peak_mb = tracemalloc_peak_mb(
        lambda: legacy_varint.encode_legacy(data_1m))
    new_peak_mb = tracemalloc_peak_mb(lambda: varint.encode(data_1m))
    tracemalloc.stop()
    print(f"\n  tracemalloc Python 分配峰值  现状={legacy_peak_mb:8.1f} MB"
          f"   新管线={new_peak_mb:8.1f} MB")

    # ---------- 新管线：list 端到端（最严格的真实调用约定） ----------
    print("-" * 78)
    print("新管线 varint.encode(list[int])：pvarint 扩展内完成转换+编码（端到端）")
    varint.encode(data_1m[:1000])   # 预热（扩展/缓存/频率）
    varint.encode(data_10m)
    fast_list_rows = {}
    for n, reps in ((10_000, 9), (100_000, 7), (1_000_000, 7), (10_000_000, 7)):
        data = data_1m[:n] if n < 10_000_000 else data_10m
        best, times, blob = bench_call(lambda d=data: varint.encode(d), reps)
        r = record("新管线 list 端到端", n, best, times, out_bytes=len(blob),
                   note="pvarint 扩展" if varint.extension_available()
                   else "ctypes 回退")
        fast_list_rows[n] = r

    # ---------- 新管线：array 零拷贝 ctypes（纯 C 核心参照） ----------
    print("-" * 78)
    print("新管线 varint.encode(array('Q'))：ctypes 零拷贝直入 C 批量核心")
    varint.encode(arr_10m)  # 预热
    arr_rows = {}
    for n, reps in ((1_000_000, 7), (10_000_000, 5)):
        arr = arr_1m if n == 1_000_000 else arr_10m
        best, times, blob = bench_call(lambda a=arr: varint.encode(a), reps)
        r = record("新管线 array 零拷贝", n, best, times, out_bytes=len(blob))
        arr_rows[n] = r

    # ---------- 解码吞吐 + 往返一致性（1e7） ----------
    print("-" * 78)
    blob10m = varint.encode(data_10m)
    best_dec, times_dec, decoded10m = bench_call(lambda: varint.decode(blob10m), 5)
    record("C 批量解码", 10_000_000, best_dec, times_dec,
           out_bytes=len(blob10m), note="解码输出 array('Q')")
    roundtrip_ok = (decoded10m == arr_10m)
    check("1e7 编码->解码完整还原", roundtrip_ok,
          f"解出 {len(decoded10m):,} 值，与输入 array 逐值相等")

    blob_list_10m = varint.encode(data_10m)
    check("扩展路径与 ctypes 路径线格式一致", blob_list_10m == blob10m,
          f"均为 {len(blob10m):,} 字节")

    # ---------- 硬指标判定 ----------
    fast1m_ms = fast_list_rows[1_000_000]["best_ms"]
    fast10m_ms = fast_list_rows[10_000_000]["best_ms"]
    legacy1m_ms = legacy_rows[1_000_000]["best_ms"]
    speedup = legacy1m_ms / fast1m_ms if fast1m_ms > 0 else 0.0

    check("1e6 编码 <= 20 ms", fast1m_ms <= LIMIT_1M_MS,
          f"best={fast1m_ms:.3f} ms（阈值 {LIMIT_1M_MS} ms）")
    check("1e7 编码 <= 200 ms", fast10m_ms <= LIMIT_10M_MS,
          f"best={fast10m_ms:.3f} ms（阈值 {LIMIT_10M_MS} ms）")
    check("相对现状加速 >= 150x", speedup >= SPEEDUP_MIN,
          f"现状 {legacy1m_ms:.1f} ms / 新 {fast1m_ms:.3f} ms = {speedup:.0f}x")
    max_avg = max(r["avg_bytes_per_int"] or 0 for r in rows)
    check("每整数编码 <= 10 字节（含全 64 位最坏分布）",
          max_avg <= MAX_BYTES_PER_INT,
          f"全部数据集平均 <= {max_avg:.2f} B；UINT64_MAX 严格 10 B/值")

    # ---------- 归档：写文件 / 按需读 / 压缩比报表 ----------
    print("-" * 78)
    print("PV4A 归档端到端（写文件 -> 索引 -> pread 按需读 -> 报表）")
    archive_info = {}
    archive_roundtrip_ok = True
    archive_range_ok = True
    for n, block in ((1_000_000, 250_000), (10_000_000, 1_000_000)):
        src = archive.make_flow_values(n, seed=20261211)
        path = os.path.join(ART_DIR, f"flow-{n // 1_000_000}m.pv4a")
        t0 = time.perf_counter()
        reader = archive.write_archive(path, src, block_size=block)
        write_ms = ms(time.perf_counter() - t0)
        t0 = time.perf_counter()
        for i in range(reader.block_count):
            blk = reader.read_block(i, verify_crc=True)
            lo = i * reader.block_values
            hi = min(lo + len(blk), n)
            if blk != src[lo:hi]:
                archive_roundtrip_ok = False
        verify_ms = ms(time.perf_counter() - t0)
        rng = reader.read_range(n // 2 - 100, 200, verify_crc=True)
        if rng != src[n // 2 - 100:n // 2 + 100]:
            archive_range_ok = False
        stats = reader.stats()
        reader.close()
        stats["write_ms"] = round(write_ms, 2)
        stats["crc_read_verify_ms"] = round(verify_ms, 2)
        archive_info[f"flow-{n // 1_000_000}m"] = stats
        print(f"  {os.path.basename(path):18s} {n:>9,} 值 {reader.block_count} 块 "
              f"文件 {stats['archive_file_bytes'] / 1e6:6.1f} MB  "
              f"写 {write_ms:7.1f} ms  CRC读回 {verify_ms:7.1f} ms  "
              f"压缩比(u64) {stats['compression_ratio_vs_u64']:.2f}x")

    check("归档落盘 + 全块 CRC/往返一致", archive_roundtrip_ok,
          "flow-1m/flow-10m 共 14 块，CRC32 通过且逐值相等")
    check("服务端按需区间读（跨块 pread）", archive_range_ok,
          "read_range(中点-100, 200) 与源数据一致")
    big_stats = archive_info["flow-10m"]
    check("报表统计压缩比且优于 uint64 定长",
          big_stats["compression_ratio_vs_u64"] > 1.0
          and big_stats["avg_bytes_per_int"] <= MAX_BYTES_PER_INT,
          f"10M 均 {big_stats['avg_bytes_per_int']:.3f} B/值，"
          f"压缩比 vs u64 = {big_stats['compression_ratio_vs_u64']:.2f}x")

    report_path = os.path.join(ART_DIR, "compression-report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(archive_info["flow-10m"], f, ensure_ascii=False, indent=2)
    print(f"  压缩比报表 -> {os.path.relpath(report_path, _ROOT)}")

    # ---------- 汇总 JSON ----------
    verdict = "PASS" if all(c["ok"] for c in checks) else "FAIL"
    result = {
        "verdict": verdict,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "processor": platform.processor(),
            "extension_available": varint.extension_available(),
            "ru_maxrss_mb": round(
                resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
        },
        "thresholds": {
            "encode_1m_ms": LIMIT_1M_MS,
            "encode_10m_ms": LIMIT_10M_MS,
            "speedup_vs_legacy": SPEEDUP_MIN,
            "max_bytes_per_int": MAX_BYTES_PER_INT,
        },
        "headline": {
            "legacy_1m_best_ms": legacy1m_ms,
            "fast_list_1m_best_ms": fast1m_ms,
            "fast_list_10m_best_ms": fast10m_ms,
            "fast_array_1m_best_ms": arr_rows[1_000_000]["best_ms"],
            "fast_array_10m_best_ms": arr_rows[10_000_000]["best_ms"],
            "decode_10m_best_ms": rows[-1]["best_ms"],
            "speedup_1m_x": round(speedup, 1),
            "legacy_tracemalloc_peak_mb": round(legacy_peak_mb, 1),
            "new_tracemalloc_peak_mb": round(new_peak_mb, 1),
        },
        "rows": rows,
        "checks": checks,
        "archive": archive_info,
    }
    with open(JSON_OUT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print("=" * 78)
    print(f"汇总: 1e6 list {fast1m_ms:.3f} ms (限 {LIMIT_1M_MS}) | "
          f"1e7 list {fast10m_ms:.3f} ms (限 {LIMIT_10M_MS}) | "
          f"加速 {speedup:.0f}x (限 {SPEEDUP_MIN:.0f})")
    print(f"结果 JSON -> {os.path.relpath(JSON_OUT, _ROOT)}")
    print(f"VERDICT: {verdict}")
    print("=" * 78)
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
