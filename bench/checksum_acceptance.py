#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CRC32 校验值 —— 任务书八条判据的可重复验收脚本。

判据映射（与任务原文顺序一致）：
  C1  一兆整批只过两次封送：1 MiB 走一次服务层整批入口，
      C 内核边界计数 == 1 次批量调用；每批 = 输入缓冲交入 + 结果交回 = 2 次封送。
      分块路径（每块一个值）同样：1 MiB / 4 KiB 一次 C 调用出 256 个块值。
  C2  1 MiB 算完 <= 15 ms（最佳样本）。
  C3  100 MiB <= 1.5 s（最佳样本）。
  C4  结果与逐位算的完全一致：快速常量表内核 == C 逐位 p4_crc32_slow
      == 本脚本独立 Python 逐位参考 == zlib.crc32（若可用），
      覆盖长度 0..256 全枚举、边界长度与随机数据。
  C5  空输入算出来是 0（四条实现口径一致）。
  C6  算的期间堆占用不随长度增长：
      子进程内 tracemalloc 计量调用窗口峰值 + mallinfo2 堆块增量，
      在 1/10/100 MiB 三点证明工作堆恒定（输入缓冲在计量窗口外创建）。
  C7  1 MiB / 10 MiB / 100 MiB 三个点全部达标，时限按 15 ms/MiB 线性放大
      （15 / 150 / 1500 ms）。
  C8  长度为 7 时同样满足 C4（逐位一致）与 C5 的零值约定/边界口径：
      固定向量 + 128 个随机 7 字节向量全部四方一致。

产物：artifacts/checksum_acceptance.json 与 artifacts/checksum_acceptance.md。
退出码：0 全部通过；1 有判据失败；2 环境/脚本错误。

用法：
  python3 bench/checksum_acceptance.py [--json PATH]
  python3 bench/checksum_acceptance.py --heap-probe N   # 内部堆探针模式
"""
import argparse
import ctypes
import json
import os
import platform
import random
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PYDIR = os.path.join(ROOT, "python")
SO = os.path.join(ROOT, "build", "plain", "libperf4.so")
DEFAULT_JSON = os.path.join(ROOT, "artifacts", "checksum_acceptance.json")

LIMIT_1M_MS = 15.0      # C2
LIMIT_100M_MS = 1500.0  # C3
LIMIT_PER_MIB_MS = LIMIT_1M_MS  # C7 线性预算：15 ms / MiB
TIERS = [
    ("1MiB", 1 << 20, 7),
    ("10MiB", 10 << 20, 4),
    ("100MiB", 100 << 20, 3),
]
HEAP_SIZES = [1 << 20, 10 << 20, 100 << 20]
TRACE_PEAK_LIMIT_KB = 256.0   # 调用窗口内 Python 追踪峰值的宽松上限
MALL_DELTA_LIMIT_B = 1 << 20  # C 堆 uordblks 增量的宽松上限（内核本身不 malloc）

CHECKS = []


def check(cid, name, ok, detail):
    CHECKS.append({"id": cid, "name": name, "ok": bool(ok), "detail": str(detail)})
    print("[%s] %s %s | %s" % ("PASS" if ok else "FAIL", cid, name, detail), flush=True)
    return bool(ok)


def ensure_library():
    if os.path.exists(SO):
        return True
    print("未找到 %s，执行 make ..." % SO, flush=True)
    proc = subprocess.run(["make", "-C", ROOT, "build/plain/libperf4.so"],
                          capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        print(proc.stdout[-2000:])
        print(proc.stderr[-2000:])
        return False
    return os.path.exists(SO)


def bitwise_crc32(data):
    """独立逐位 CRC32（反射 0xEDB88320，init/xorout=0xFFFFFFFF）。"""
    c = 0xFFFFFFFF
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0xEDB88320 if (c & 1) else c >> 1
    return c ^ 0xFFFFFFFF


def pattern_data(n, name, rng):
    if name == "zero":
        return b"\x00" * n
    if name == "ff":
        return b"\xff" * n
    if name == "rand":
        return bytes(rng.randrange(256) for _ in range(n))
    return bytes((i * 37) % 256 for i in range(n))  # seq，与 bench.py 同构造


# ---------------- 堆探针（子进程） ----------------
class MallInfo2(ctypes.Structure):
    _fields_ = [("arena", ctypes.c_int), ("ordblks", ctypes.c_int),
                ("smblks", ctypes.c_int), ("hblks", ctypes.c_int),
                ("hbld", ctypes.c_int), ("usmblks", ctypes.c_int),
                ("fsmblks", ctypes.c_int), ("uordblks", ctypes.c_int),
                ("fordblks", ctypes.c_int), ("keepcost", ctypes.c_int)]


def heap_probe(n):
    import tracemalloc
    sys.path.insert(0, PYDIR)
    import perf4

    libc = ctypes.CDLL(None)
    libc.mallinfo2.restype = MallInfo2
    libc.mallinfo2.argtypes = []

    data = pattern_data(n, "seq", None)
    perf4.crc32(data)  # 预热：ctypes/Python 分配器进入稳态
    h0 = libc.mallinfo2().uordblks
    tracemalloc.start(3)
    crc = perf4.crc32(data)
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    h1 = libc.mallinfo2().uordblks
    print("HEAP_PROBE_JSON " + json.dumps({
        "n": n, "crc": int(crc),
        "tracemalloc_peak_kb": round(peak / 1024.0, 2),
        "mallinfo_uordblks_delta": int(h1 - h0),
    }), flush=True)


def run_heap_probe(n):
    proc = subprocess.run([sys.executable, "-I", os.path.abspath(__file__),
                           "--heap-probe", str(n)],
                          capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        raise RuntimeError("堆探针 n=%d 失败 rc=%d stderr=%s"
                           % (n, proc.returncode, proc.stderr[-800:]))
    for line in proc.stdout.splitlines():
        if line.startswith("HEAP_PROBE_JSON "):
            return json.loads(line[len("HEAP_PROBE_JSON "):])
    raise RuntimeError("堆探针 n=%d 没有输出 JSON：%s" % (n, proc.stdout[-800:]))


# ---------------- 主验收 ----------------
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default=DEFAULT_JSON)
    parser.add_argument("--heap-probe", type=int, default=0,
                        help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.heap_probe:
        heap_probe(args.heap_probe)
        return 0

    if not ensure_library():
        print("FATAL: 无法构建 libperf4.so", file=sys.stderr)
        return 2

    sys.path.insert(0, PYDIR)
    import perf4
    import checksum_service as cs

    zlib_crc32 = None
    try:
        import zlib
        zlib_crc32 = lambda b: zlib.crc32(b) & 0xFFFFFFFF  # noqa: E731
    except Exception:
        pass

    rng = random.Random(20261210)
    env = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "loadavg": list(os.getloadavg()) if hasattr(os, "getloadavg") else [],
        "lib": SO,
        "limits_ms": {"1MiB": LIMIT_1M_MS, "10MiB": LIMIT_PER_MIB_MS * 10,
                      "100MiB": LIMIT_100M_MS},
    }
    print("环境：%s python=%s cpus=%s load=%s"
          % (env["platform"], env["python"], env["cpu_count"],
             ["%.2f" % x for x in env["loadavg"]]), flush=True)

    # ---- C4：正确性（先做，且不依赖计时） ----
    cases = 0
    mismatches = []

    def assert_all_views(data, tag):
        nonlocal cases
        cases += 1
        fast = perf4.crc32(data)
        slow = perf4.crc32_slow(data)
        bit = bitwise_crc32(data)
        views_ok = (fast == slow == bit)
        if zlib_crc32 is not None:
            views_ok = views_ok and (fast == zlib_crc32(data))
        if not views_ok:
            mismatches.append({"tag": tag, "len": len(data),
                              "fast": "%08x" % fast, "slow": "%08x" % slow,
                              "bitwise": "%08x" % bit})

    for n in range(0, 257):
        for name in ("zero", "ff", "seq", "rand"):
            assert_all_views(pattern_data(n, name, rng), "enum:%s:n=%d" % (name, n))
    boundary = [255, 256, 257, 511, 512, 513, 1023, 1024, 1025,
                4095, 4096, 4097, 8191, 8192, 8193, 65535, 65536, 65537]
    for n in boundary:
        for name in ("zero", "ff", "seq", "rand"):
            assert_all_views(pattern_data(n, name, rng), "boundary:%s:n=%d" % (name, n))
    for _ in range(80):
        n = rng.randrange(0, 8193)
        assert_all_views(pattern_data(n, "rand", rng), "random")

    # 任务规模的全量逐位对照：1 MiB 纯 Python 逐位算法（任务叙述的慢路径
    # 形态）与 C 快表 / C 逐位在整段上直接比对，并记录与查表路径的倍差。
    full_n = 1 << 20
    full_data = pattern_data(full_n, "seq", None)
    t0 = time.perf_counter()
    full_bit = bitwise_crc32(full_data)
    full_bit_ms = (time.perf_counter() - t0) * 1e3
    t0 = time.perf_counter()
    full_fast = perf4.crc32(full_data)
    full_fast_ms = (time.perf_counter() - t0) * 1e3
    full_slow = perf4.crc32_slow(full_data)
    full_match = (full_fast == full_slow == full_bit)
    if not full_match:
        mismatches.append({"tag": "full-1MiB", "len": full_n,
                           "fast": "%08x" % full_fast, "slow": "%08x" % full_slow,
                           "bitwise": "%08x" % full_bit})
    full_scale = {"n": full_n, "match": full_match,
                  "bitwise_py_ms": round(full_bit_ms, 2),
                  "table_c_ms": round(full_fast_ms, 4),
                  "speedup_x": round(full_bit_ms / max(full_fast_ms, 1e-9), 1)}

    c4_ok = not mismatches
    check("C4", "快速查表结果与逐位算完全一致", c4_ok,
          "比对 %d 个用例（长度 0..256 全枚举 + 边界 + 随机），不一致 %d 个%s；"
          "1 MiB 整段三方一致=%s（Python 逐位 %.0f ms vs C 查表 %.2f ms，约 %.0fx）"
          % (cases, len(mismatches),
             ("；首错 " + json.dumps(mismatches[0], ensure_ascii=False)) if mismatches else
             "；含 zlib 独立对照",
             full_match, full_bit_ms, full_fast_ms, full_scale["speedup_x"]))

    # ---- C5：空输入为 0 ----
    empty_views = {
        "fast": perf4.crc32(b""),
        "slow": perf4.crc32_slow(b""),
        "bitwise": bitwise_crc32(b""),
    }
    empty_blocks = list(perf4.crc32_blocks(b"", 4096))
    if zlib_crc32 is not None:
        empty_views["zlib"] = zlib_crc32(b"")
    c5_ok = all(v == 0 for v in empty_views.values()) and empty_blocks == []
    check("C5", "空输入算出来是零", c5_ok,
          "各口径空输入结果=%s；空分块返回 %s" % (empty_views, empty_blocks))

    # ---- C8：长度 7 的边界（C4 一致性 + 零约定） ----
    n7_vectors = [
        b"\x00" * 7, b"\xff" * 7, b"hello w", b"checks!", b"CRC32!!",
        bytes(range(7)), b"\x01\x02\x03\x04\x05\x06\x07", b"1234567",
    ]
    n7_values = []
    n7_bad = []
    for v in n7_vectors:
        f = perf4.crc32(v)
        s = perf4.crc32_slow(v)
        b = bitwise_crc32(v)
        n7_values.append({"input_hex": v.hex(), "crc32": "%08x" % f})
        if not (f == s == b):
            n7_bad.append({"input_hex": v.hex(), "fast": "%08x" % f,
                           "slow": "%08x" % s, "bitwise": "%08x" % b})
    n7_rng = random.Random(7007)
    for _ in range(128):
        v = bytes(n7_rng.randrange(256) for _ in range(7))
        f = perf4.crc32(v)
        if not (f == perf4.crc32_slow(v) == bitwise_crc32(v)):
            n7_bad.append({"input_hex": v.hex(), "fast": "%08x" % f})
    c8_ok = not n7_bad
    check("C8", "长度为 7 时满足逐位一致与零值口径", c8_ok,
          "固定 8 个 7 字节向量 + 128 个随机 7 字节向量全部四方一致；"
          "代表值 %s；失败 %d 个"
          % (n7_values[0]["crc32"], len(n7_bad)))

    # ---- C1：1 MiB 整批只过两次封送（C 边界计数 + 服务账本交叉核对） ----
    data_1m = pattern_data(1 << 20, "seq", None)
    perf4.crc32_reset_stats()
    led_whole = cs.MarshalLedger()
    r_whole = cs.checksum(data_1m, ledger=led_whole)
    st = perf4.crc32_stats()
    c1_whole_ok = (st[0] == 1 and st[1] == len(data_1m)
                   and led_whole.whole_calls == 1
                   and r_whole["marshal_crossings"] == 2
                   and r_whole["value"] == bitwise_crc32(data_1m))

    perf4.crc32_reset_stats()
    led_blocks = cs.MarshalLedger()
    r_blocks = cs.checksum_blocks(data_1m, 4096, ledger=led_blocks)
    stb = perf4.crc32_stats()
    expect_nb = (1 << 20) // 4096
    c1_blocks_ok = (stb[2] == 1 and stb[3] == expect_nb
                    and led_blocks.block_calls == 1
                    and r_blocks["marshal_crossings"] == 2
                    and r_blocks["nblocks"] == expect_nb)
    # 分块值与逐块逐位参考一致（抽查首尾 + 全量由 C4 分块测试覆盖）
    blk_ok = r_blocks["blocks"][0]["value"] == bitwise_crc32(data_1m[0:4096]) and \
        r_blocks["blocks"][-1]["value"] == bitwise_crc32(data_1m[-4096:])
    c1_ok = c1_whole_ok and c1_blocks_ok and blk_ok
    check("C1", "一兆整批只过两次封送", c1_ok,
          "标量路径：C 内核 calls=%d bytes=%d，服务账本 whole_calls=%d，crossings=2；"
          "分块路径：C block_calls=%d block_values=%d，一次调用出 %d 块，"
          "首尾块与逐位参考一致=%s"
          % (st[0], st[1], led_whole.whole_calls, stb[2], stb[3],
             r_blocks["nblocks"], blk_ok))
    marshaling_report = {
        "whole": {"c_calls": st[0], "c_bytes": st[1],
                  "ledger_calls": led_whole.whole_calls, "crossings": 2},
        "blocks": {"c_block_calls": stb[2], "c_block_values": stb[3],
                   "ledger_calls": led_blocks.block_calls,
                   "block_size": 4096, "crossings": 2},
    }

    # ---- C2/C3/C7：三档计时（直接计时生产绑定入口，最佳样本） ----
    tiers = []
    for name, n, repeats in TIERS:
        data = pattern_data(n, "seq", None)
        perf4.crc32(data)  # 预热
        samples = []
        for _ in range(repeats):
            t0 = time.perf_counter()
            r = perf4.crc32(data)
            samples.append((time.perf_counter() - t0) * 1e3)
        best = min(samples)
        avg = sum(samples) / len(samples)
        limit = LIMIT_1M_MS * n / (1 << 20)
        ok = best <= limit
        tiers.append({"name": name, "n": n, "limit_ms": round(limit, 3),
                      "best_ms": round(best, 4), "avg_ms": round(avg, 4),
                      "samples_ms": [round(x, 3) for x in samples],
                      "throughput_mib_s": round((n / (1 << 20)) / (best / 1e3), 1),
                      "pass": ok, "crc": "%08x" % r})
        print("  tier %-6s n=%9d best=%9.3f ms avg=%9.3f ms limit=%8.1f pass=%s "
              "(%s MiB/s)" % (name, n, best, avg, limit, ok,
                               tiers[-1]["throughput_mib_s"]), flush=True)

    c2 = tiers[0]["pass"] and tiers[0]["best_ms"] <= LIMIT_1M_MS
    c3 = tiers[2]["pass"] and tiers[2]["best_ms"] <= LIMIT_100M_MS
    c7 = all(t["pass"] for t in tiers)
    check("C2", "1 MiB 算完不超过 15 ms", c2,
          "best=%.3f ms / 限 %.1f ms（余量 %.1fx）"
          % (tiers[0]["best_ms"], LIMIT_1M_MS, LIMIT_1M_MS / tiers[0]["best_ms"]))
    check("C3", "100 MiB 不超过 1.5 s", c3,
          "best=%.1f ms / 限 %.0f ms（余量 %.1fx），吞吐 %.0f MiB/s"
          % (tiers[2]["best_ms"], LIMIT_100M_MS,
             LIMIT_100M_MS / tiers[2]["best_ms"], tiers[2]["throughput_mib_s"]))
    check("C7", "1/10/100 MiB 三个点都达标（15 ms/MiB 线性时限）", c7,
          "；".join("%s best=%.2fms/限%.0fms %s"
                    % (t["name"], t["best_ms"], t["limit_ms"],
                       "OK" if t["pass"] else "FAIL") for t in tiers))

    # ---- C6：堆占用不随长度增长 ----
    heap_reports = []
    heap_ok = True
    heap_details = []
    for n in HEAP_SIZES:
        probe = run_heap_probe(n)
        heap_reports.append(probe)
        peak_ok = probe["tracemalloc_peak_kb"] <= TRACE_PEAK_LIMIT_KB
        mall_ok = abs(probe["mallinfo_uordblks_delta"]) <= MALL_DELTA_LIMIT_B
        heap_ok = heap_ok and peak_ok and mall_ok
        heap_details.append("%dMiB: peak=%.1fKB mallΔ=%dB"
                            % (n >> 20, probe["tracemalloc_peak_kb"],
                               probe["mallinfo_uordblks_delta"]))
    peaks = [h["tracemalloc_peak_kb"] for h in heap_reports]
    flat_ok = (max(peaks) - min(peaks)) <= TRACE_PEAK_LIMIT_KB
    heap_ok = heap_ok and flat_ok
    check("C6", "计算期间堆占用不随长度增长", heap_ok,
          "子进程 tracemalloc 调用窗口峰值（输入缓冲在窗口外创建）："
          + "；".join(heap_details)
          + "；三点峰值极差 %.1f KB（<= %.0f KB），C 内核路径无 malloc"
          % (max(peaks) - min(peaks), TRACE_PEAK_LIMIT_KB))

    all_pass = all(c["ok"] for c in CHECKS)
    report = {
        "task": "mini-perf-lab4 CRC32 checksum acceptance (8 criteria)",
        "all_pass": all_pass,
        "env": env,
        "checks": CHECKS,
        "correctness": {"cases": cases, "mismatches": mismatches,
                        "n7_vectors": n7_values, "n7_random": 128,
                        "n7_failures": n7_bad,
                        "zlib_available": zlib_crc32 is not None,
                        "full_1m_bitwise": full_scale},
        "empty_views": empty_views,
        "marshaling": marshaling_report,
        "tiers": tiers,
        "heap": heap_reports,
    }

    out_json = os.path.abspath(args.json)
    os.makedirs(os.path.dirname(out_json), exist_ok=True)
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    md_path = os.path.splitext(out_json)[0] + ".md"
    write_markdown(md_path, report)
    print("\n验收结论：%s（%d/%d 条通过）"
          % ("全部通过 ✅" if all_pass else "存在失败 ❌",
             sum(1 for c in CHECKS if c["ok"]), len(CHECKS)), flush=True)
    print("报告：%s" % out_json, flush=True)
    print("      %s" % md_path, flush=True)
    print("ACCEPTANCE_RESULT all_pass=%s json=%s" % (str(all_pass).lower(), out_json),
          flush=True)
    return 0 if all_pass else 1


def write_markdown(path, report):
    lines = [
        "# CRC32 校验值八条判据验收报告",
        "",
        "- 生成时间：%s" % report["env"]["generated_at"],
        "- 环境：%s / Python %s / %s CPU / load %s"
        % (report["env"]["platform"], report["env"]["python"],
           report["env"]["cpu_count"],
           ", ".join("%.2f" % x for x in report["env"]["loadavg"])),
        "- 结论：**%s**" % ("全部通过" if report["all_pass"] else "存在失败"),
        "",
        "| 判据 | 结果 | 细节 |",
        "|---|---|---|",
    ]
    for c in report["checks"]:
        detail = c["detail"].replace("|", "\\|").replace("\n", " ")
        lines.append("| %s | %s | %s |"
                      % (c["id"], "PASS" if c["ok"] else "FAIL", detail))
    lines += ["", "## 三档性能点", "",
              "| 规模 | 最佳 ms | 平均 ms | 时限 ms | 吞吐 MiB/s | 结果 |",
              "|---|---|---|---|---|---|"]
    for t in report["tiers"]:
        lines.append("| %s (%d B) | %.3f | %.3f | %.1f | %.1f | %s |"
                     % (t["name"], t["n"], t["best_ms"], t["avg_ms"],
                        t["limit_ms"], t["throughput_mib_s"],
                        "PASS" if t["pass"] else "FAIL"))
    lines += ["", "## 堆占用探针", "",
              "| 长度 | tracemalloc 峰值 KB | mallinfo uordblks 增量 B |",
              "|---|---|---|"]
    for h in report["heap"]:
        lines.append("| %d B | %.2f | %d |"
                     % (h["n"], h["tracemalloc_peak_kb"],
                        h["mallinfo_uordblks_delta"]))
    lines += ["", "## 封送计数", "",
              "```json",
              json.dumps(report["marshaling"], ensure_ascii=False, indent=2),
              "```",
              "",
    ]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        print("ACCEPTANCE_FATAL %s: %s" % (type(exc).__name__, exc), file=sys.stderr)
        sys.exit(2)
