#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Hex 十六进制编码 —— 任务书硬指标的可重复验收脚本。

判据映射（与任务原文顺序一致）：
  H1  编出来的串一直能被解回原样：长度 0..512 全枚举 × 五模式 + 边界 +
      随机 + 任务规模点，编码结果经 bytes.fromhex 与 C 快解码两条路径
      反复解回，且 50 轮编解不漂移。
  H2  一整份只过两次封送：一次 service 整批入口 -> C 内核边界统计
      calls==1 / in==n / out==2n；服务账本 whole_calls==1、
      marshal_crossings==2（输入缓冲交入 + 结果交回）。
  H3  编一次（4800 B 档）<= 1 µs（最佳样本，预热后多次取 min）。
  H4  十兆（10,000,000 B）<= 2 ms（最佳样本）；另报 10 MiB 档。
  H5  相对“逐字节转换”基线达到 20×：同一脚本同量法测纯 Python 逐字节
      参考的最佳耗时，与生产入口最佳耗时之比 >= 20；同时记录相对任务
      锚点 12 µs 与仓库原始 C 内核的倍数。
  H6  结果与逐字节转换完全一致：fast == 独立纯 Python bytewise ==
      bytes.hex()，覆盖全枚举/边界/随机/全规模（含 10 MB 整段）。
  H7  编出来的长度是输入的两倍：每个用例 len(out)==2*n。
  H8  堆多占不超过输出的两成：子进程 tracemalloc 调用窗口峰值减去结果
      自身长度后的“额外堆” <= 0.20 * 输出长度，在 4800 / 960000 /
      10000000 三点成立；mallinfo2 堆块增量作旁证。另跑老式双缓冲
      包装探针，复现“峰值约为输出两倍”的基线症状以校验度量灵敏度。
  P1  产品路径：hex_service + SQLite 编码表落库读回 + HTTP 接口 +
      前端页面冒烟（tests/test_hex_server.py 另有完整契约测试）。

产物：artifacts/hex_acceptance.json 与 artifacts/hex_acceptance.md。
退出码：0 全部通过；1 有判据失败；2 环境/脚本错误。

用法：
  python3 bench/hex_acceptance.py [--json PATH]
  python3 bench/hex_acceptance.py --heap-probe N [--mode fast|naive]  # 内部探针
"""
import argparse
import ctypes
import json
import os
import platform
import random
import subprocess
import sys
import tempfile
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PYDIR = os.path.join(ROOT, "python")
SO = os.path.join(ROOT, "build", "plain", "libperf4.so")
DEFAULT_JSON = os.path.join(ROOT, "artifacts", "hex_acceptance.json")

N_SMALL = 4800
N_MID = 960_000
N_BIG = 10_000_000
N_MIB = 10 << 20
LIMIT_SMALL_US = 1.0      # H3
LIMIT_BIG_MS = 2.0         # H4
SPEEDUP_MIN = 20.0         # H5
HEAP_EXTRA_RATIO = 0.20    # H8
ANCHOR_SMALL_US = 12.0     # 任务叙述基线锚点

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


def pattern_data(n, name, rng=None):
    if name == "zero":
        return b"\x00" * n
    if name == "ff":
        return b"\xff" * n
    if name == "seq":
        return bytes((i * 37) % 256 for i in range(n))
    if name == "allvals":
        return bytes(i % 256 for i in range(n))
    return bytes(rng.randrange(256) for _ in range(n))


def best_us(fn, runs, warm=50):
    for _ in range(warm):
        fn()
    best = float("inf")
    med_samples = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        dt = (time.perf_counter() - t0) * 1e6
        med_samples.append(dt)
        if dt < best:
            best = dt
    med_samples.sort()
    median = med_samples[len(med_samples) // 2]
    return best, median


# ---------------- 堆探针（子进程） ----------------
class MallInfo2(ctypes.Structure):
    # glibc mallinfo2 全部字段都是 size_t（64 位），字段顺序与 mallinfo2(3) 一致。
    _fields_ = [("arena", ctypes.c_size_t), ("ordblks", ctypes.c_size_t),
                ("smblks", ctypes.c_size_t), ("hblks", ctypes.c_size_t),
                ("hblkhd", ctypes.c_size_t), ("usmblks", ctypes.c_size_t),
                ("fsmblks", ctypes.c_size_t), ("uordblks", ctypes.c_size_t),
                ("fordblks", ctypes.c_size_t), ("keepcost", ctypes.c_size_t)]


def heap_probe(n, mode):
    import tracemalloc
    sys.path.insert(0, PYDIR)
    import perf4

    libc = ctypes.CDLL(None)
    libc.mallinfo2.restype = MallInfo2
    libc.mallinfo2.argtypes = []

    data = pattern_data(n, "seq", None)

    if mode == "naive":
        # 老式包装：每调用新建 2n+1 的 ctypes 缓冲，再 string_at 拷出 2n。
        def one():
            buf = ctypes.create_string_buffer(2 * n + 1)
            k = perf4._LIB.p4_hex_encode(data, n, ctypes.addressof(buf), 2 * n + 1)
            return ctypes.string_at(ctypes.addressof(buf), k)
    else:
        def one():
            return perf4.hex_encode(data)

    one()  # 预热（分配器/稳态）
    h0 = libc.mallinfo2()
    tracemalloc.start(5)
    out = one()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    h1 = libc.mallinfo2()
    print("HEAP_PROBE_JSON " + json.dumps({
        "mode": mode, "n": n, "out_len": len(out),
        "tracemalloc_peak": int(peak),
        "extra_bytes": max(0, int(peak) - len(out)),
        "extra_ratio": round(max(0, int(peak) - len(out)) / max(1, len(out)), 6),
        "peak_over_out": round(int(peak) / max(1, len(out)), 4),
        "mall_uordblks_delta": int(h1.uordblks - h0.uordblks),
        "mall_hblkhd_delta": int(h1.hblkhd - h0.hblkhd),
    }), flush=True)


def run_heap_probe(n, mode="fast"):
    proc = subprocess.run([sys.executable, "-I", os.path.abspath(__file__),
                           "--heap-probe", str(n), "--mode", mode],
                          capture_output=True, text=True, timeout=240)
    if proc.returncode != 0:
        raise RuntimeError("堆探针 n=%d mode=%s 失败 rc=%d stderr=%s"
                           % (n, mode, proc.returncode, proc.stderr[-800:]))
    for line in proc.stdout.splitlines():
        if line.startswith("HEAP_PROBE_JSON "):
            return json.loads(line[len("HEAP_PROBE_JSON "):])
    raise RuntimeError("堆探针 n=%d 无 JSON 输出：%s" % (n, proc.stdout[-800:]))


# ---------------- 主验收 ----------------
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default=DEFAULT_JSON)
    parser.add_argument("--heap-probe", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--mode", default="fast", choices=["fast", "naive"],
                        help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.heap_probe:
        heap_probe(args.heap_probe, args.mode)
        return 0

    if not ensure_library():
        print("FATAL: 无法构建 libperf4.so", file=sys.stderr)
        return 2

    sys.path.insert(0, PYDIR)
    import perf4
    import hex_service as hs
    from hex_db import HexDB

    rng = random.Random(20261211)
    env = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "loadavg": list(os.getloadavg()) if hasattr(os, "getloadavg") else [],
        "kernel": {1: "scalar", 2: "avx2"}.get(perf4.hex_kernel_kind(), "unknown"),
        "lib": SO,
        "limits": {"small_4800_us": LIMIT_SMALL_US, "big_10m_ms": LIMIT_BIG_MS,
                   "speedup_min_x": SPEEDUP_MIN, "heap_extra_ratio": HEAP_EXTRA_RATIO,
                   "anchor_4800_us": ANCHOR_SMALL_US},
    }
    print("环境：%s python=%s kernel=%s cpus=%s load=%s"
          % (env["platform"], env["python"], env["kernel"], env["cpu_count"],
             ["%.2f" % x for x in env["loadavg"]]), flush=True)

    mismatches = []
    cases = 0

    def assert_views(data, tag, check_roundtrip=True):
        nonlocal cases
        cases += 1
        out = perf4.hex_encode(data)
        builtin = data.hex().encode("ascii")
        bytewise = hs.bytewise_hex_bytes(data)
        length_ok = len(out) == 2 * len(data)
        match = out == builtin == bytewise
        rt_std = bytes.fromhex(out.decode("ascii")) == data if check_roundtrip else True
        rt_c = perf4.hex_decode(out) == data if check_roundtrip else True
        if not (length_ok and match and rt_std and rt_c):
            mismatches.append({"tag": tag, "len": len(data),
                                "length_ok": length_ok, "match": match,
                                "rt_std": rt_std, "rt_c": rt_c,
                                "first": out[:32].hex() if isinstance(out, bytes) else str(out)[:64]})
        return length_ok and match and rt_std and rt_c

    # ---- H6/H7/H1：长度 0..512 全枚举 × 五模式 ----
    enum_ok = True
    for n in range(0, 513):
        for name in ("zero", "ff", "seq", "allvals", "rand"):
            if not assert_views(pattern_data(n, name, rng), "enum:%s:n=%d" % (name, n)):
                enum_ok = False
    boundary = [511, 512, 513, 1023, 1024, 1025, 4095, 4096, 4097,
                4799, 4800, 4801, 960000]
    boundary_ok = True
    for n in boundary:
        for name in ("zero", "ff", "seq", "rand"):
            if not assert_views(pattern_data(n, name, rng),
                                "boundary:%s:n=%d" % (name, n)):
                boundary_ok = False
    random_ok = True
    for _ in range(160):
        n = rng.randrange(0, 20000)
        if not assert_views(pattern_data(n, "rand", rng), "random"):
            random_ok = False

    # ---- H6 全规模整段对照（含 10 MB 纯 Python 逐字节） ----
    full_scales = []
    full_ok = True
    for n in (N_SMALL, N_MID, N_BIG):
        data = pattern_data(n, "seq", None)
        t0 = time.perf_counter()
        ref_py = hs.bytewise_hex(data)
        py_ms = (time.perf_counter() - t0) * 1e3
        out = perf4.hex_encode(data)
        ok = (out == ref_py.encode("ascii") and out == data.hex().encode()
              and len(out) == 2 * n
              and perf4.hex_decode(out) == data
              and bytes.fromhex(out.decode()) == data)
        full_ok = full_ok and ok
        full_scales.append({"n": n, "match": ok, "bytewise_py_ms": round(py_ms, 2),
                            "encoded_len": len(out)})
        if not ok:
            mismatches.append({"tag": "full:%d" % n, "len": n})

    # ---- H1 反复编解 50 轮不漂移 ----
    cycle_data = pattern_data(N_SMALL, "rand", random.Random(4800))
    cur = cycle_data
    cycle_ok = True
    for _ in range(50):
        cur = perf4.hex_decode(perf4.hex_encode(cur))
    cycle_ok = (cur == cycle_data)

    h1_ok = enum_ok and boundary_ok and random_ok and full_ok and cycle_ok
    check("H1", "编出来的串一直能被解回原样", h1_ok,
          "比对 %d 个用例（0..512 全枚举×5 模式 + 边界 + 160 随机 + 3 个任务规模）；"
          "50 轮编解不漂移=%s；全规模三方一致=%s；不一致 %d 个%s"
          % (cases, cycle_ok, full_ok, len(mismatches),
             ("；首错 " + json.dumps(mismatches[0], ensure_ascii=False)) if mismatches else ""))

    h6_ok = enum_ok and boundary_ok and random_ok and full_ok
    check("H6", "结果与逐字节转换完全一致", h6_ok,
          "生产入口 == 独立纯 Python bytewise == bytes.hex()，覆盖 %d 用例与 "
          "4800/960000/10000000 三档整段；10MB 逐字节参考 %.0f ms"
          % (cases, full_scales[-1]["bytewise_py_ms"]))

    h7_ok = all(m.get("length_ok", True) for m in mismatches) and True
    # 长度在上面每个用例都断言；这里用显式计数再证一次
    len_probe = all(len(perf4.hex_encode(pattern_data(n, "seq"))) == 2 * n
                    for n in (0, 1, 15, 16, 31, 32, 33, 4800, N_MID, N_BIG))
    h7_ok = h7_ok and len_probe
    check("H7", "编出来的长度是输入的两倍", h7_ok,
          "所有用例 len(out)==2*n；显式探针覆盖 0/1/15/16/31/32/33/4800/960000/10000000")

    # ---- H2：两次封送 / 一次 C 调用 ----
    data_small = pattern_data(N_SMALL, "seq", None)
    perf4.hex_reset_stats()
    led = hs.HexMarshalLedger()
    res = hs.encode_batch(data_small, ledger=led, check_roundtrip=True)
    st = perf4.hex_stats()
    h2_ok = (st == (1, N_SMALL, 2 * N_SMALL)
             and led.report()["whole_batch_calls"] == 1
             and res["marshal_crossings"] == 2
             and res["output_length"] == 2 * N_SMALL
             and res["roundtrip_ok"] is True)
    marshal_report = {
        "c_stats_after_one_batch": {"calls": st[0], "input_bytes": st[1],
                                    "output_bytes": st[2]},
        "ledger": led.report(),
        "crossings_semantics": "输入缓冲交入 1 次 + 结果 bytes 交回 1 次 = 2",
    }
    check("H2", "一整份只过两次封送", h2_ok,
          "4800 B 整批：C 内核 calls=%d in=%d out=%d（期望 1/%d/%d）；"
          "账本 whole_calls=%d，接口 crossings=%d"
          % (st[0], st[1], st[2], N_SMALL, 2 * N_SMALL,
             led.report()["whole_batch_calls"], res["marshal_crossings"]))

    # ---- H3/H4/H5：计时（生产入口，预热 + 多次最佳） ----
    data_4800 = pattern_data(N_SMALL, "seq", None)
    # 两条基线先测（与快入口同一进程、同一机器状态）；快入口的 4800 最佳
    # 直接复用下面档位表的同一次测量，保证 H3/H5 数字同源。
    py_small_best, py_small_med = best_us(
        lambda: hs.bytewise_hex(data_4800), 51, warm=5)
    naive_c_best, _ = best_us(
        lambda: perf4.hex_encode_naive_c(data_4800), 201, warm=20)

    tiers = []
    for name, n, runs, limit_ms in (
            ("4800", N_SMALL, 1501, LIMIT_SMALL_US / 1000.0),  # 时限换算 ms
            ("960000", N_MID, 81, None),
            ("10MB", N_BIG, 61, LIMIT_BIG_MS),
            ("10MiB", N_MIB, 21, None)):  # 额外信息档，不设硬性时限
        data = pattern_data(n, "seq", None)
        best_us_v, med_us_v = best_us(lambda: perf4.hex_encode(data), runs, warm=10)
        best_ms = best_us_v / 1000.0
        ok = True if limit_ms is None else best_ms <= limit_ms
        tiers.append({"name": name, "n": n, "limit_ms": limit_ms,
                      "best_ms": round(best_ms, 5), "median_ms": round(med_us_v / 1000, 5),
                      "throughput_mib_s": round((n / (1 << 20)) / (best_ms / 1e3), 2),
                      "pass": ok})
        print("  tier %-7s n=%9d best=%9.4f ms med=%9.4f ms limit=%s pass=%s (%s MiB/s)"
              % (name, n, best_ms, med_us_v / 1000,
                 "—" if limit_ms is None else "%.3f" % limit_ms, ok,
                 tiers[-1]["throughput_mib_s"]), flush=True)

    t4800 = tiers[0]
    fast_small_best = t4800["best_ms"] * 1000.0
    fast_small_med = t4800["median_ms"] * 1000.0
    h3_ok = t4800["pass"] and t4800["best_ms"] * 1000 <= LIMIT_SMALL_US
    check("H3", "4800 B 编一次不超过 1 µs", h3_ok,
          "生产入口 best=%.3f µs（median %.3f）/ 限 %.1f µs，余量 %.2fx；"
          "内核=%s" % (t4800["best_ms"] * 1000, t4800["median_ms"] * 1000,
                      LIMIT_SMALL_US, LIMIT_SMALL_US / max(t4800["best_ms"] * 1000, 1e-9),
                      env["kernel"]))

    t10m = tiers[2]
    h4_ok = t10m["pass"] and t10m["best_ms"] <= LIMIT_BIG_MS
    check("H4", "十兆不超过 2 ms", h4_ok,
          "10,000,000 B best=%.3f ms（median %.3f）/ 限 %.1f ms，余量 %.2fx，"
          "吞吐 %.0f MiB/s；10MiB 信息档 best=%.3f ms（按比例预算 %.3f，仅记录）"
          % (t10m["best_ms"], t10m["median_ms"], LIMIT_BIG_MS,
             LIMIT_BIG_MS / max(t10m["best_ms"], 1e-9), t10m["throughput_mib_s"],
             tiers[3]["best_ms"], LIMIT_BIG_MS * N_MIB / N_BIG))

    speedup_py = py_small_best / max(fast_small_best, 1e-9)
    anchor_speedup = ANCHOR_SMALL_US / max(fast_small_best, 1e-9)
    naive_speedup = naive_c_best / max(fast_small_best, 1e-9)
    h5_ok = speedup_py >= SPEEDUP_MIN
    check("H5", "相对逐字节转换达到二十倍", h5_ok,
          "4800 档同量法：纯 Python 逐字节 best=%.1f µs vs 快入口 best=%.3f µs "
          "= %.1fx（目标 %.0fx）；对照任务锚点 12µs = %.1fx；"
          "对照仓库原始 C 内核包装 %.2f µs = %.1fx"
          % (py_small_best, fast_small_best, speedup_py, SPEEDUP_MIN,
             anchor_speedup, naive_c_best, naive_speedup))
    speedup_report = {"py_bytewise_best_us": round(py_small_best, 3),
                      "fast_best_us": round(fast_small_best, 4),
                      "speedup_vs_bytewise_x": round(speedup_py, 1),
                      "anchor_12us_speedup_x": round(anchor_speedup, 1),
                      "naive_c_best_us": round(naive_c_best, 3),
                      "speedup_vs_naive_c_x": round(naive_speedup, 1)}

    # ---- H8：堆探针（子进程，三规模 + 朴素包装对照） ----
    heap_reports = []
    heap_ok = True
    heap_details = []
    for n in (N_SMALL, N_MID, N_BIG):
        probe = run_heap_probe(n, "fast")
        heap_reports.append(probe)
        ok = probe["extra_ratio"] <= HEAP_EXTRA_RATIO
        heap_ok = heap_ok and ok
        heap_details.append("%dB: 额外 %.0f B = 输出 %.2f%%（峰值/输出 %.4f，限 20%%）"
                            % (n, probe["extra_bytes"], probe["extra_ratio"] * 100,
                               probe["peak_over_out"]))
    naive_probe = run_heap_probe(N_SMALL, "naive")
    metric_sensitive = naive_probe["peak_over_out"] >= 1.5
    check("H8", "堆多占不超过输出的两成", heap_ok,
          "子进程 tracemalloc 调用窗口（结果自身长度不计入多占）："
          + "；".join(heap_details)
          + "。旁证 mallinfo 增量 uordblks/hblkhd："
          + "；".join("%dB Δ=%d/%d" % (h["n"], h["mall_uordblks_delta"],
                                      h["mall_hblkhd_delta"]) for h in heap_reports)
          + "。老式双缓冲包装探针峰值/输出=%.2f（复现任务所述‘峰值约输出两倍’，"
            "度量灵敏度=%s）"
          % (naive_probe["peak_over_out"], "OK" if metric_sensitive else "存疑"))

    # ---- P1：服务层 + SQLite 编码表 + HTTP + 前端 ----
    product = {}
    product_ok = True
    try:
        tmpdir = tempfile.mkdtemp(prefix="hex-accept-")
        db_path = os.path.join(tmpdir, "hex_accept.db")
        db = HexDB(db_path)
        led = hs.HexMarshalLedger()
        pres = hs.encode_batch(data_small, ledger=led, check_roundtrip=True)
        rowid = db.record_batch(pres)
        row = db.get_batch(pres["batch_id"])
        db_roundtrip = bytes.fromhex(row["hex_text"]) == data_small
        product["service_db"] = {"rowid": rowid, "stored_len": len(row["hex_text"]),
                                  "roundtrip": db_roundtrip, "summary": db.summary()}
        product_ok = product_ok and db_roundtrip and len(row["hex_text"]) == 9600

        sys.path.insert(0, os.path.join(ROOT, "server"))
        import app as server_app
        import threading
        import urllib.request
        httpd, sdb = server_app.make_server(db_path, "127.0.0.1", 0)
        port = httpd.server_address[1]
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        base = "http://127.0.0.1:%d" % port

        def http_post(path, body, ctype):
            req = urllib.request.Request(base + path, data=body,
                                          headers={"Content-Type": ctype}, method="POST")
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))

        status, hj = http_post("/api/encode?roundtrip=1", data_small,
                               "application/octet-stream")
        http_ok = status == 200 and hj["output_length"] == 9600 and hj["roundtrip_ok"]
        with urllib.request.urlopen(base + "/", timeout=10) as resp:
            page = resp.read().decode("utf-8")
        page_ok = (resp.status == 200 and "Hex" in page and "/api/encode" in page)
        with urllib.request.urlopen(base + "/api/health", timeout=10) as resp:
            health = json.loads(resp.read().decode("utf-8"))
        health_ok = health["ok"] and health["kernel"] in ("avx2", "scalar")
        httpd.shutdown(); httpd.server_close(); sdb.close(); db.close()
        product["http"] = {"encode_status": status, "output_length": hj.get("output_length"),
                           "roundtrip": hj.get("roundtrip_ok"), "frontend": page_ok,
                           "health_kernel": health.get("kernel")}
        product_ok = product_ok and http_ok and page_ok and health_ok
    except Exception as exc:  # noqa: BLE001
        product["error"] = "%s: %s" % (type(exc).__name__, exc)
        product_ok = False
    check("P1", "服务端编解码路径 + 编码表落库 + 前端接口", product_ok,
          "service→SQLite hex_encoding 行回读往返=%s；HTTP /api/encode 4800B "
          "out=9600 rt=%s；前端页面含 Hex/接口=%s；health 内核=%s%s"
          % (product.get("service_db", {}).get("roundtrip"),
             product.get("http", {}).get("roundtrip"),
             product.get("http", {}).get("frontend"),
             product.get("http", {}).get("health_kernel"),
             ("；异常 " + product["error"]) if "error" in product else ""))

    all_pass = all(c["ok"] for c in CHECKS)
    report = {
        "task": "mini-perf-lab4 hex encoding hard criteria (H1-H8 + P1)",
        "all_pass": all_pass,
        "env": env,
        "checks": CHECKS,
        "correctness": {"cases": cases, "mismatches": mismatches,
                        "full_scales": full_scales, "cycle_50_ok": cycle_ok},
        "marshalling": marshal_report,
        "timing": {"tiers": tiers, "speedup": speedup_report},
        "heap": heap_reports,
        "naive_heap_baseline": naive_probe,
        "product": product,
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
    print("ACCEPTANCE_RESULT all_pass=%s json=%s"
          % (str(all_pass).lower(), out_json), flush=True)
    return 0 if all_pass else 1


def write_markdown(path, report):
    e = report["env"]
    lines = [
        "# Hex 十六进制编码硬指标验收报告",
        "",
        "- 生成时间：%s" % e["generated_at"],
        "- 环境：%s / Python %s / 内核 `%s` / %s CPU / load %s"
        % (e["platform"], e["python"], e["kernel"], e["cpu_count"],
           ", ".join("%.2f" % x for x in e["loadavg"])),
        "- 结论：**%s**" % ("全部通过" if report["all_pass"] else "存在失败"),
        "",
        "| 判据 | 结果 | 细节 |",
        "|---|---|---|",
    ]
    for c in report["checks"]:
        detail = c["detail"].replace("|", "\\|").replace("\n", " ")
        lines.append("| %s | %s | %s |"
                     % (c["id"], "PASS" if c["ok"] else "FAIL", detail))
    lines += ["", "## 性能档位（生产入口最佳样本）", "",
              "| 档位 | n (B) | best ms | median ms | 时限 ms | 吞吐 MiB/s | 结果 |",
              "|---|---|---|---|---|---|---|"]
    for t in report["timing"]["tiers"]:
        lines.append("| %s | %s | %.4f | %.4f | %s | %.1f | %s |"
                     % (t["name"], f"{t['n']:,}", t["best_ms"], t["median_ms"],
                        "—" if t["limit_ms"] is None else "%.3f" % t["limit_ms"],
                        t["throughput_mib_s"], "PASS" if t["pass"] else "FAIL"))
    sp = report["timing"]["speedup"]
    lines += ["", "## 加速对照（4800 B）", "",
              "| 基线 | 最佳耗时 | 快入口最佳 | 倍数 |",
              "|---|---|---|---|",
              "| 纯 Python 逐字节转换 | %.1f µs | %.3f µs | **%.1f×**（目标 ≥20） |"
              % (sp["py_bytewise_best_us"], sp["fast_best_us"],
                 sp["speedup_vs_bytewise_x"]),
              "| 任务叙述锚点 12 µs | 12.0 µs | %.3f µs | %.1f× |"
              % (sp["fast_best_us"], sp["anchor_12us_speedup_x"]),
              "| 仓库原始 C 内核+包装 | %.2f µs | %.3f µs | %.1f× |"
              % (sp["naive_c_best_us"], sp["fast_best_us"],
                 sp["speedup_vs_naive_c_x"])]
    lines += ["", "## 堆占用探针（子进程）", "",
              "| 模式 | n | 输出 B | tracemalloc 峰值 B | 额外堆/输出 | 峰值/输出 |",
              "|---|---|---|---|---|---|"]
    for h in report["heap"]:
        lines.append("| fast | %s | %s | %s | %.3f%% | %.4f |"
                     % (f"{h['n']:,}", f"{h['out_len']:,}", f"{h['tracemalloc_peak']:,}",
                        h["extra_ratio"] * 100, h["peak_over_out"]))
    nb = report["naive_heap_baseline"]
    lines.append("| naive 双缓冲 | %s | %s | %s | %.3f%% | %.2f（基线症状复现） |"
                 % (f"{nb['n']:,}", f"{nb['out_len']:,}", f"{nb['tracemalloc_peak']:,}",
                    nb["extra_ratio"] * 100, nb["peak_over_out"]))
    lines += ["", "## 封送计数", "", "```json",
              json.dumps(report["marshalling"], ensure_ascii=False, indent=2), "```",
              "", "## 正确性规模对照", "", "```json",
              json.dumps(report["correctness"]["full_scales"], ensure_ascii=False, indent=2),
              "```", ""]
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
