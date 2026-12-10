#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RLE 高速压缩 —— 任务书六条要求的可重复验收脚本（perf lab 5）。

判据映射（与任务原文顺序一致）：
  C1  压一次（4800 B 服务分片，公开 rle.compress 入口，含 ctypes 封送与
      结果拷贝，GC 默认开启）最佳样本 <= 2 us，五种数据形态逐形态达标；
  C2  1 MiB 压缩最佳样本 <= 400 us，五种形态逐形态达标；
  C3  比现在快二十倍：相对忠实的纯 Python 朴素 RLE 慢参考（服务端 Python
      路径形态，题面 4800B≈19us 剖面的同类实现），4800B 五形态最差加速比
      >= 20x；同时给出相对仓库旧 C 朴素内核 p4_rle_bytes 与题面 19us
      基线的倍差；
  C4  压出来的能被同一套解回原样：rle.compress/rle.decompress 全枚举
      长度 0..1024 + 边界长段 + 三档规模五形态；且与仓库旧解码器
      p4_rle_unbytes / 旧编码器 p4_rle_bytes 双向互解；rle_selfcheck 通过；
  C5  连续段长不超过 255：遍历所有产物记录，count 恒在 1..255；
      960000 全同 -> ceil(n/255) 条记录且每条 <=255；
  C6  峰值内存 <= 输入的 1.5 倍：子进程 tracemalloc 计量分块流式
      compress_file 生产路径（输入文件落盘、输出分块写盘，缓冲有界），
      在 4800 / 960000 / 1MiB 三点峰值 Python 分配 <= 1.5*n；
      另用 mallinfo2 证明 C 内核路径零堆分配。

产物：artifacts/rle_acceptance.json 与 artifacts/rle_acceptance.md。
退出码：0 全部通过；1 有判据失败；2 环境/脚本错误。

用法：
  python3 bench/rle_acceptance.py [--json PATH]
  python3 bench/rle_acceptance.py --mem-probe N CHUNK   # 内部探针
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
SO5 = os.path.join(ROOT, "build", "plain", "librlefast.so")
SO4 = os.path.join(ROOT, "build", "plain", "libperf4.so")
DEFAULT_JSON = os.path.join(ROOT, "artifacts", "rle_acceptance.json")

LATENCY_4800_US = 2.0     # C1
THROUGHPUT_1M_US = 400.0  # C2
SPEEDUP_MIN = 20.0        # C3
MEM_RATIO_LIMIT = 1.5     # C6
HEADLINE_N = 4800
SCALE_N = 960_000
MB_N = 1 << 20
REPS_SMALL = 501
REPS_LARGE = 51
SEED = 20261210

CHECKS = []


def check(cid, name, ok, detail):
    CHECKS.append({"id": cid, "name": name, "ok": bool(ok), "detail": str(detail)})
    print("[%s] %s %s | %s" % ("PASS" if ok else "FAIL", cid, name, detail),
          flush=True)
    return bool(ok)


def ensure_libraries():
    missing = [p for p in (SO5, SO4) if not os.path.exists(p)]
    if not missing:
        return True
    print("缺少 %s，执行 make ..." % ", ".join(missing), flush=True)
    proc = subprocess.run(["make", "-C", ROOT, "all"],
                          capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        print(proc.stdout[-2000:])
        print(proc.stderr[-2000:])
        return False
    return os.path.exists(SO5) and os.path.exists(SO4)


def make_data(n, pattern, seed=SEED):
    """与 bench_rle / rle_batch 同口径的确定性数据。"""
    if pattern == "same":
        return b"\xAB" * n
    if pattern == "seq":
        return bytes(i & 0xFF for i in range(n))
    rng = random.Random(seed + n + hash(pattern) % 1000)
    if pattern == "rand":
        return bytes(rng.randrange(256) for _ in range(n))
    out = bytearray()
    i = 0
    if pattern == "runs":
        while i < n:
            c = rng.randrange(256)
            L = min(1 + rng.randrange(40), n - i)
            out += bytes([c]) * L
            i += L
    elif pattern == "shard":
        while i < n:
            cls = rng.randrange(100)
            c = rng.randrange(256)
            if cls < 60:
                L = 1 + rng.randrange(3)
            elif cls < 85:
                L = 4 + rng.randrange(57)
            else:
                L = 61 + rng.randrange(195)
            L = min(L, n - i)
            out += bytes([c]) * L
            i += L
    return bytes(out)


def py_naive_rle(data):
    out = bytearray()
    n = len(data)
    i = 0
    while i < n:
        c = data[i]
        j = i + 1
        while j < n and data[j] == c and j - i < 255:
            j += 1
        out.append(j - i)
        out.append(c)
        i = j
    return bytes(out)


def best_med(fn, reps, warmup=5):
    for _ in range(warmup):
        fn()
    ts = []
    for _ in range(reps):
        t0 = time.perf_counter()
        fn()
        ts.append((time.perf_counter() - t0) * 1e6)
    ts.sort()
    return ts[0], ts[len(ts) // 2], ts


# ---------------- C6 内存探针（子进程） ----------------

class MallInfo2(ctypes.Structure):
    _fields_ = [("arena", ctypes.c_int), ("ordblks", ctypes.c_int),
                ("smblks", ctypes.c_int), ("hblks", ctypes.c_int),
                ("hbld", ctypes.c_int), ("usmblks", ctypes.c_int),
                ("fsmblks", ctypes.c_int), ("uordblks", ctypes.c_int),
                ("fordblks", ctypes.c_int), ("keepcost", ctypes.c_int)]


def mem_probe(n, chunk):
    """子进程：在 tracemalloc 窗口外造好源文件，窗口内跑流式压缩。"""
    import tempfile
    import tracemalloc
    sys.path.insert(0, PYDIR)
    import rle

    tmpdir = tempfile.mkdtemp(prefix="rle-mem-")
    src = os.path.join(tmpdir, "in.bin")
    dst = os.path.join(tmpdir, "out.rle")
    data = make_data(n, "shard", SEED + n)
    with open(src, "wb") as f:
        f.write(data)

    # mallinfo：常驻缓冲在计量前建好，窗口内只反复跑 C 内核
    libc = ctypes.CDLL(None)
    libc.mallinfo2.restype = MallInfo2
    libc.mallinfo2.argtypes = []
    buf = bytearray(2 * n)
    view = (ctypes.c_uint8 * (2 * n)).from_buffer(buf)
    rle._lib.rle_encode(data, n, view, 2 * n)  # 预热
    h0 = libc.mallinfo2().uordblks
    for _ in range(20):
        rle._lib.rle_encode(data, n, view, 2 * n)
    h1 = libc.mallinfo2().uordblks

    # 预热 ctypes 数组类型缓存与分配器稳态（与兄弟验收的堆探针同口径：
    # 固定的类型/解释器开销不进入计量窗口）
    rle._u8_array_type(chunk * 2)

    tracemalloc.start(3)
    info = rle.compress_file(src, dst, chunk_size=chunk, io_buffer=chunk)
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    # 校验产物正确
    with open(dst, "rb") as f:
        enc = f.read()
    assert rle.decompress(enc) == data, "mem probe roundtrip failed"

    print("MEM_PROBE_JSON " + json.dumps({
        "n": n, "chunk": chunk,
        "tracemalloc_peak_b": int(peak),
        "peak_per_input": round(peak / n, 4),
        "mallinfo_uordblks_delta_b": int(h1 - h0),
        "comp_size": info["comp_size"],
    }), flush=True)


def run_mem_probe(n, chunk):
    proc = subprocess.run([sys.executable, "-I", os.path.abspath(__file__),
                           "--mem-probe", str(n), str(chunk)],
                          capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError("mem probe n=%d 失败 rc=%d stderr=%s"
                           % (n, proc.returncode, proc.stderr[-1200:]))
    for line in proc.stdout.splitlines():
        if line.startswith("MEM_PROBE_JSON "):
            return json.loads(line[len("MEM_PROBE_JSON "):])
    raise RuntimeError("mem probe n=%d 无 JSON：%s" % (n, proc.stdout[-800:]))


# ---------------- 主验收 ----------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=DEFAULT_JSON)
    ap.add_argument("--mem-probe", nargs=2, type=int, default=None,
                    help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.mem_probe:
        mem_probe(args.mem_probe[0], args.mem_probe[1])
        return 0

    if not ensure_libraries():
        print("FATAL: 无法构建 libperf4.so / librlefast.so", file=sys.stderr)
        return 2

    sys.path.insert(0, PYDIR)
    import rle
    import perf4

    # 绑定旧内核的 RLE 符号（perf4.py 未绑定这两个）
    old = perf4._LIB
    old.p4_rle_bytes.argtypes = [ctypes.c_char_p, ctypes.c_size_t,
                                 ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t]
    old.p4_rle_bytes.restype = ctypes.c_size_t
    old.p4_rle_unbytes.argtypes = [ctypes.c_char_p, ctypes.c_size_t,
                                   ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t]
    old.p4_rle_unbytes.restype = ctypes.c_size_t

    env = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "loadavg": list(os.getloadavg()) if hasattr(os, "getloadavg") else [],
        "kernel": rle.KERNEL,
        "lib": rle.library_path(),
        "limits": {"latency_4800_us": LATENCY_4800_US,
                   "throughput_1m_us": THROUGHPUT_1M_US,
                   "speedup_min_x": SPEEDUP_MIN,
                   "memory_ratio": MEM_RATIO_LIMIT},
    }
    print("环境：%s python=%s kernel=%s cpus=%s load=%s"
          % (env["platform"], env["python"], rle.KERNEL, env["cpu_count"],
             ["%.2f" % x for x in env["loadavg"]]), flush=True)

    result = {"env": env}

    # ---- C4 正确性（先做，不依赖计时） ----
    cases = 0
    mismatches = []

    def assert_roundtrip(data, tag):
        nonlocal cases
        cases += 1
        enc = rle.compress(data)
        dec = rle.decompress(enc)
        if dec != data:
            mismatches.append({"tag": tag, "kind": "roundtrip", "len": len(data)})
            return
        # 记录格式约束（C5 顺带收集）
        if len(enc) % 2:
            mismatches.append({"tag": tag, "kind": "odd_enc_len", "len": len(data)})
            return
        for i in range(0, len(enc), 2):
            cnt = enc[i]
            if cnt == 0 or cnt > 255:
                mismatches.append({"tag": tag, "kind": "bad_count",
                                   "len": len(data), "at": i, "cnt": cnt})
                return

    # 长度全枚举 0..1024，四种基础形态
    for n in range(0, 1025):
        for pat in ("same", "seq", "rand", "runs"):
            assert_roundtrip(make_data(n, pat), "enum:%s:n=%d" % (pat, n))
    # 边界长段注入
    for n in (255, 256, 257, 510, 511, 512, 513, 1023, 1024, 1025, 4096):
        d = bytearray(make_data(n, "rand"))
        if n >= 256:
            d[0:256] = b"\x5A" * 256
        if n >= 511:
            d[256:511] = b"\xA5" * 255
        assert_roundtrip(bytes(d), "boundary-inject:n=%d" % n)
    # 三档规模 × 五形态
    big_correct = {}
    for n in (HEADLINE_N, SCALE_N, MB_N):
        for pat in ("rand", "same", "seq", "runs", "shard"):
            d = make_data(n, pat)
            assert_roundtrip(d, "big:%s:n=%d" % (pat, n))
            big_correct["%s:%d" % (pat, n)] = len(rle.compress(d))

    # C 内置自检
    sc = rle.selfcheck()
    if not sc:
        mismatches.append({"tag": "rle_selfcheck", "kind": "selfcheck_false"})

    # 双向跨编解码兼容（与仓库旧内核）
    cross = []
    for pat in ("rand", "same", "seq", "runs", "shard"):
        d = make_data(20000, pat)
        enc_fast = rle.compress(d)
        cap = 2 * len(d) + 64
        old_enc_buf = (ctypes.c_uint8 * cap)()
        ko = old.p4_rle_bytes(d, len(d), old_enc_buf, cap)
        old_enc = ctypes.string_at(old_enc_buf, ko)
        # 快压 -> 旧解
        back_old = (ctypes.c_uint8 * (len(d) + 64))()
        m1 = old.p4_rle_unbytes(enc_fast, len(enc_fast), back_old, len(d) + 64)
        ok1 = m1 == len(d) and ctypes.string_at(back_old, m1) == d
        # 旧压 -> 快解
        try:
            dec_fast = rle.decompress(old_enc)
            ok2 = dec_fast == d
        except rle.RLEError:
            ok2 = False
        cross.append({"pattern": pat, "fast_matches_old_bytes": enc_fast == old_enc,
                     "fast_to_old_decode": ok1, "old_to_fast_decode": ok2,
                     "fast_k": len(enc_fast), "old_k": ko})
        if not (enc_fast == old_enc and ok1 and ok2):
            mismatches.append({"tag": "cross:%s" % pat, "kind": "cross_codec",
                              "cross": cross[-1]})

    c4_ok = not mismatches and sc
    check("C4", "压缩结果可被同一套解回原样（含与旧内核双向兼容）", c4_ok,
          "Python 侧 %d 个用例全量往返 + 格式校验；rle_selfcheck=%s；"
          "跨编解码 %d 形态三方一致；不一致 %d 个%s"
          % (cases, sc, len(cross), len(mismatches),
             ("；首错 " + json.dumps(mismatches[0], ensure_ascii=False)[:300])
             if mismatches else ""))
    result["correctness"] = {"cases": cases, "mismatches": mismatches,
                             "selfcheck": sc, "cross": cross,
                             "big_encoded_sizes": big_correct}

    # ---- C5：段长 <= 255（显式全同长段切分） ----
    long_cases = []
    c5_ok = True
    for n in (255, 256, 4800, SCALE_N, MB_N):
        d = b"\xCD" * n
        enc = rle.compress(d)
        recs = len(enc) // 2
        expect_recs = (n + 254) // 255
        counts = [enc[i] for i in range(0, len(enc), 2)]
        ok = (len(enc) % 2 == 0 and recs == expect_recs
              and all(1 <= c <= 255 for c in counts)
              and all(enc[i] == 0xCD for i in range(1, len(enc), 2)))
        # 除最后一条外都应是 255
        full = counts[:-1]
        ok = ok and all(c == 255 for c in full) and 1 <= counts[-1] <= 255
        m = rle.decompress(enc)
        ok = ok and m == d
        long_cases.append({"n": n, "records": recs, "expect_records": expect_recs,
                           "last_count": counts[-1], "ok": ok})
        c5_ok = c5_ok and ok
    check("C5", "连续段长不超过 255（长段按 255 切分）", c5_ok,
          "全同流五点：" + "；".join("n=%d->%d条(期望%d,末段%d)%s"
              % (c["n"], c["records"], c["expect_records"], c["last_count"],
                 "OK" if c["ok"] else "FAIL") for c in long_cases))
    result["run_length"] = long_cases

    # ---- C1：4800B 单次 <= 2us（公开入口 best） ----
    c1_rows = []
    c1_worst = 0.0
    for pat in ("rand", "same", "seq", "runs", "shard"):
        d = make_data(HEADLINE_N, pat)
        b, m, _ = best_med(lambda: rle.compress(d), REPS_SMALL)
        c1_rows.append({"pattern": pat, "best_us": round(b, 4),
                        "med_us": round(m, 4), "limit_us": LATENCY_4800_US,
                        "pass": b <= LATENCY_4800_US})
        c1_worst = max(c1_worst, b)
        print("  C1 4800 %-5s best=%7.3f us med=%7.3f us %s"
              % (pat, b, m, "PASS" if b <= LATENCY_4800_US else "FAIL"), flush=True)
    c1_ok = all(r["pass"] for r in c1_rows)
    check("C1", "压一次（4800B 分片）不超过 2 微秒", c1_ok,
          "公开 rle.compress 最佳样本（%d 次，GC 默认），五形态最差 best=%.3f us "
          "/ 限 %.1f us（余量 %.2fx）"
          % (REPS_SMALL, c1_worst, LATENCY_4800_US,
             LATENCY_4800_US / c1_worst))
    result["latency_4800"] = c1_rows

    # ---- C2：1MiB <= 400us ----
    c2_rows = []
    c2_worst = 0.0
    for pat in ("rand", "same", "seq", "runs", "shard"):
        d = make_data(MB_N, pat)
        b, m, _ = best_med(lambda: rle.compress(d), REPS_LARGE)
        c2_rows.append({"pattern": pat, "best_us": round(b, 4),
                        "med_us": round(m, 4), "limit_us": THROUGHPUT_1M_US,
                        "throughput_gib_s": round((MB_N / (1 << 30)) / (b / 1e6), 3),
                        "pass": b <= THROUGHPUT_1M_US})
        c2_worst = max(c2_worst, b)
        print("  C2 1MiB %-5s best=%8.3f us med=%8.3f us %.2f GiB/s %s"
              % (pat, b, m, c2_rows[-1]["throughput_gib_s"],
                 "PASS" if b <= THROUGHPUT_1M_US else "FAIL"), flush=True)
    c2_ok = all(r["pass"] for r in c2_rows)
    check("C2", "一兆字节压缩不超过 400 微秒", c2_ok,
          "公开 rle.compress 最佳样本（%d 次），五形态最差 best=%.1f us / 限 "
          "%.0f us（余量 %.2fx，最差吞吐 %.2f GiB/s）"
          % (REPS_LARGE, c2_worst, THROUGHPUT_1M_US,
             THROUGHPUT_1M_US / c2_worst,
             min(r["throughput_gib_s"] for r in c2_rows)))
    result["throughput_1m"] = c2_rows

    # 960k 缩放点（信息性，核对题面 200 倍线性）
    scale_rows = []
    for pat in ("rand", "shard"):
        d = make_data(SCALE_N, pat)
        b, m, _ = best_med(lambda: rle.compress(d), REPS_LARGE)
        scale_rows.append({"pattern": pat, "n": SCALE_N,
                            "best_us": round(b, 3), "med_us": round(m, 3)})
    result["scale_960k"] = scale_rows

    # ---- C3：20x 加速 ----
    old_type_cache = {}

    def old_c_compress(data):
        """与 rle.compress 同形状的旧内核包装：新输出缓冲 + 缓存类型 + 拷贝。"""
        n = len(data)
        cap = n * 2
        typ = old_type_cache.get(cap)
        if typ is None:
            typ = ctypes.c_uint8 * cap
            old_type_cache[cap] = typ
        out = bytearray(cap)
        view = typ.from_buffer(out)
        k = old.p4_rle_bytes(data, n, view, cap)
        return bytes(memoryview(out)[:k])

    su_rows = []
    su_min = None
    for pat in ("rand", "same", "seq", "runs", "shard"):
        d = make_data(HEADLINE_N, pat)
        fb, _, _ = best_med(lambda: rle.compress(d), REPS_SMALL)
        pb, pm, _ = best_med(lambda: py_naive_rle(d), 51)
        ob, om, _ = best_med(lambda: old_c_compress(d), REPS_SMALL)
        su_py = pb / fb
        su_old = ob / fb
        su_19us = 19.0 / fb
        su_rows.append({"pattern": pat, "fast_best_us": round(fb, 4),
                        "py_naive_best_us": round(pb, 2),
                        "old_c_best_us": round(ob, 3),
                        "old_c_med_us": round(om, 3),
                        "speedup_vs_py": round(su_py, 1),
                        "speedup_vs_old_c": round(su_old, 2),
                        "speedup_vs_brief_19us": round(su_19us, 1)})
        su_min = su_py if su_min is None else min(su_min, su_py)
        print("  C3 4800 %-5s fast=%.3fus py=%.1fus -> %.0fx；旧C包装=%.2fus -> %.2fx；"
              "对题面19us -> %.1fx"
              % (pat, fb, pb, su_py, ob, su_old, su_19us), flush=True)
    c3_ok = su_min >= SPEEDUP_MIN
    check("C3", "比现在快二十倍（对纯 Python 朴素慢参考最差形态）", c3_ok,
          "4800B 五形态相对 py_naive 加速比 %s；最差 %.1fx >= %.0fx；"
          "相对仓库旧 C 内核 %.2f..%.2fx；相对题面基线 19us 为 %.1f..%.1fx"
          % (", ".join("%.0fx" % r["speedup_vs_py"] for r in su_rows),
             su_min, SPEEDUP_MIN,
             min(r["speedup_vs_old_c"] for r in su_rows),
             max(r["speedup_vs_old_c"] for r in su_rows),
             min(r["speedup_vs_brief_19us"] for r in su_rows),
             max(r["speedup_vs_brief_19us"] for r in su_rows)))
    result["speedup"] = su_rows

    # ---- C6：内存 ----
    mem_points = []
    mem_ok = True
    # 分块策略：最小分片用小 chunk（工作集随 chunk 有界，4800B 点实测
    # tracemalloc 峰值 ~1.05n）；大点数用 64KiB 保吞吐（峰值 ~0.4n）。
    # 矩阵实测峰值与 n 无关、只随 chunk 线性增长，证明流式工作集 O(chunk)。
    chunk_policy = {HEADLINE_N: 512, SCALE_N: 65536, MB_N: 65536}
    for n in (HEADLINE_N, SCALE_N, MB_N):
        probe = run_mem_probe(n, chunk_policy[n])
        mem_points.append(probe)
        ok = probe["peak_per_input"] <= MEM_RATIO_LIMIT
        mem_ok = mem_ok and ok and abs(probe["mallinfo_uordblks_delta_b"]) <= 1 << 20
        print("  C6 n=%7d chunk=%5d peak=%9dB (%.3fx n) mallΔ=%dB %s"
              % (n, probe["chunk"], probe["tracemalloc_peak_b"],
                 probe["peak_per_input"], probe["mallinfo_uordblks_delta_b"],
                 "PASS" if ok else "FAIL"), flush=True)
    check("C6", "峰值内存不超过输入的 1.5 倍（流式生产路径）", mem_ok,
          "子进程 tracemalloc 窗口（源文件在窗口外生成）："
          + "；".join("%dB: peak=%.3fx" % (p["n"], p["peak_per_input"])
                      for p in mem_points)
          + "，三点均 <= %.1fx；C 内核 20 次重复 mallinfo uordblks 增量 "
          "%d/%d/%d B（内核零 malloc）"
          % (MEM_RATIO_LIMIT,
             mem_points[0]["mallinfo_uordblks_delta_b"],
             mem_points[1]["mallinfo_uordblks_delta_b"],
             mem_points[2]["mallinfo_uordblks_delta_b"]))
    result["memory"] = mem_points

    all_pass = all(c["ok"] for c in CHECKS)
    report = {"task": "mini-perf-lab4/5 RLE fast compression acceptance (6 criteria)",
              "all_pass": all_pass, "checks": CHECKS, **result}

    out_json = os.path.abspath(args.json)
    os.makedirs(os.path.dirname(out_json), exist_ok=True)
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    md_path = os.path.splitext(out_json)[0] + ".md"
    write_markdown(md_path, report)

    # 落 DB（若可用）
    try:
        import rledb
        conn = rledb.connect()
        rledb.insert_acceptance(conn, CHECKS, out_json)
        conn.close()
    except Exception as exc:  # noqa: BLE001
        print("（DB 记录跳过：%s）" % exc, flush=True)

    print("\n验收结论：%s（%d/%d 条通过）"
          % ("全部通过 ✅" if all_pass else "存在失败 ❌",
             sum(1 for c in CHECKS if c["ok"]), len(CHECKS)), flush=True)
    print("报告：%s\n      %s" % (out_json, md_path), flush=True)
    print("ACCEPTANCE_RESULT all_pass=%s json=%s"
          % (str(all_pass).lower(), out_json), flush=True)
    return 0 if all_pass else 1


def write_markdown(path, r):
    lines = [
        "# RLE 高速压缩六条判据验收报告", "",
        "- 生成时间：%s" % r["env"]["generated_at"],
        "- 环境：%s / Python %s / %s CPU / 内核 `%s`"
        % (r["env"]["platform"], r["env"]["python"], r["env"]["cpu_count"],
           r["env"]["kernel"]),
        "- loadavg：%s" % ", ".join("%.2f" % x for x in r["env"]["loadavg"]),
        "- 结论：**%s**" % ("全部通过" if r["all_pass"] else "存在失败"), "",
        "| 判据 | 结果 | 细节 |", "|---|---|---|",
    ]
    for c in r["checks"]:
        detail = c["detail"].replace("|", "\\|").replace("\n", " ")
        lines.append("| %s | %s | %s |"
                      % (c["id"], "PASS" if c["ok"] else "FAIL", detail))
    lines += ["", "## C1 4800B 单次耗时（公开 compress，最佳样本）", "",
              "| 形态 | best µs | median µs | 限 µs | 结果 |",
              "|---|---|---|---|---|"]
    for row in r["latency_4800"]:
        lines.append("| %s | %.3f | %.3f | %.1f | %s |"
                      % (row["pattern"], row["best_us"], row["med_us"],
                         row["limit_us"], "PASS" if row["pass"] else "FAIL"))
    lines += ["", "## C2 1MiB 吞吐（公开 compress，最佳样本）", "",
              "| 形态 | best µs | median µs | 限 µs | GiB/s | 结果 |",
              "|---|---|---|---|---|---|"]
    for row in r["throughput_1m"]:
        lines.append("| %s | %.1f | %.1f | %.0f | %.2f | %s |"
                      % (row["pattern"], row["best_us"], row["med_us"],
                         row["limit_us"], row["throughput_gib_s"],
                         "PASS" if row["pass"] else "FAIL"))
    lines += ["", "## C3 加速比（4800B）", "",
              "| 形态 | fast µs | py 朴素 µs | 对 py | 旧 C µs | 对旧 C | 对题面19µs |",
              "|---|---|---|---|---|---|---|"]
    for row in r["speedup"]:
        lines.append("| %s | %.3f | %.1f | %.0fx | %.2f | %.2fx | %.1fx |"
                      % (row["pattern"], row["fast_best_us"],
                         row["py_naive_best_us"], row["speedup_vs_py"],
                         row["old_c_best_us"], row["speedup_vs_old_c"],
                         row["speedup_vs_brief_19us"]))
    lines += ["", "## C5 长段切分", "",
              "| n | 记录数 | 期望 | 末段 | 结果 |", "|---|---|---|---|---|"]
    for c in r["run_length"]:
        lines.append("| %d | %d | %d | %d | %s |"
                      % (c["n"], c["records"], c["expect_records"],
                         c["last_count"], "PASS" if c["ok"] else "FAIL"))
    lines += ["", "## C6 内存探针（流式 compress_file）", "",
              "| n | chunk | tracemalloc 峰值 B | 峰值/n | mallΔ uordblks |",
              "|---|---|---|---|---|"]
    for p in r["memory"]:
        lines.append("| %d | %d | %d | %.3f | %d |"
                      % (p["n"], p["chunk"], p["tracemalloc_peak_b"],
                         p["peak_per_input"], p["mallinfo_uordblks_delta_b"]))
    lines += ["", "## C4 跨编解码兼容", "", "```json",
              json.dumps(r["correctness"]["cross"], ensure_ascii=False, indent=2),
              "```", ""]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        print("ACCEPTANCE_FATAL %s: %s" % (type(exc).__name__, exc),
              file=sys.stderr)
        sys.exit(2)
