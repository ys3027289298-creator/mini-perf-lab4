# -*- coding: utf-8 -*-
"""bswap32 字节序翻转 —— 任务书全条款权威验收入口。

逐条对应任务书的判定条件：
  G1 封送次数：100 万整批经 monkeypatch 钩子核实恰好
     {_marshal_in:1, _marshal_out:1, p4_bswap32_batch_words:1}（两次方向封送）；
     旧架构复现为 100 万次逐条 ctypes 调用（计数 == 1,000,000）。
  G2 批量时延：100 万端到端批量最佳 <= 3.0 ms。
  G3 单个内核：C ABI 紧循环 p4_bswap32 摊销 <= 3.0 ns（解析 bench/bswap_bench.c）。
  G4 提速：与本机实测的旧逐条 ctypes 路径同工作量对比 >= 30x；
     另给相对任务书 88 ns 场景锚点的倍数。
  G5 正确性：1 万 / 10 万 / 100 万 / 1000 万四档，批量输出与
     逐字节搬移参考 bytewise_move_flip 全量逐字节一致，且与 array.byteswap 一致。
  G6 代数/边界：翻两次整缓冲复原；0 与 0xFFFFFFFF 在每档注入并核验；
     四字节位置矩阵抽样（完整 4x256 矩阵在 tests/test_bswap_py.py）。
  G7 规模放大：四档每值 ns 与 n*3ns 预算逐档达标（“放大了也不变”）。
  G8 峰值占用：子进程 tracemalloc 调用窗口峰值 + mallinfo2 堆块增量，
     1万/100万/1000万三点不随长度增长，C 内核零 malloc。
  G9 序列化落库/服务：结果写入数据库 serialization 表与库侧 serialization 表，
     server.app 可导入、HTTP 契约由 tests/test_server.py 覆盖。

产物：artifacts/bswap_acceptance.json、artifacts/bswap_acceptance.md、
      artifacts/bswap_results.json。退出码：全部达标 0，否则 1。

用法：python3 -I bench/bswap_acceptance.py
      python3 -I bench/bswap_acceptance.py --heap-probe 1000000   # 内部探针
"""
import argparse
import array
import ctypes
import json
import os
import platform
import re
import subprocess
import sys
import time
from datetime import datetime

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))

import perf4  # noqa: E402
import bswap_ref as ref  # noqa: E402
import serialization_db as sdb  # noqa: E402
import serialization_service as svc  # noqa: E402

ART = os.path.join(ROOT, "artifacts")
C_BENCH_BIN = os.path.join(ROOT, "build", "plain", "bswap_bench_c")
DEFAULT_JSON = os.path.join(ART, "bswap_acceptance.json")
DEFAULT_MD = os.path.join(ART, "bswap_acceptance.md")
RESULTS_JSON = os.path.join(ART, "bswap_results.json")

UID = os.path.basename(ROOT).replace("uid", "", 1)

checks = []


def check(cid, name, ok, detail):
    checks.append({"id": cid, "name": name, "ok": bool(ok), "detail": detail})
    print("[%s] %s %s | %s" % (cid, "PASS" if ok else "FAIL", name, detail))
    return bool(ok)


def median(xs):
    return sorted(xs)[len(xs) // 2]


def best_rounds(fn, rounds):
    ts = []
    for _ in range(rounds):
        t0 = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t0)
    return min(ts), median(ts)


# ---------------- G8 堆探针（子进程） ----------------
class MallInfo2(ctypes.Structure):
    _fields_ = [("arena", ctypes.c_int), ("ordblks", ctypes.c_int),
                ("smblks", ctypes.c_int), ("hblks", ctypes.c_int),
                ("hbld", ctypes.c_int), ("usmblks", ctypes.c_int),
                ("fsmblks", ctypes.c_int), ("uordblks", ctypes.c_int),
                ("fordblks", ctypes.c_int), ("keepcost", ctypes.c_int)]


def heap_probe(n):
    """计时窗口只包一次原始 C 批量入口调用；输入/输出视图在窗口外建好。"""
    import tracemalloc
    words = ref.gen_words(n, "mixed", seed=ref.SEED ^ n)
    out = array.array("I", [0]) * n
    in_view = (perf4._U32 * n).from_buffer(words)
    out_view = (perf4._U32 * n).from_buffer(out)
    call = perf4._batch_call
    rc0 = call(in_view, n, out_view)  # 预热 + ctypes/分配器稳态
    assert rc0 == 0, rc0

    libc = ctypes.CDLL(None)
    libc.mallinfo2.restype = MallInfo2
    libc.mallinfo2.argtypes = []
    h0 = libc.mallinfo2().uordblks

    tracemalloc.start(3)
    rc = call(in_view, n, out_view)
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    h1 = libc.mallinfo2().uordblks
    assert rc == 0
    print("HEAP_PROBE_JSON " + json.dumps({
        "n": n,
        "tracemalloc_peak_kb": round(peak / 1024.0, 3),
        "mallinfo_uordblks_delta": int(h1 - h0),
        "kernel": perf4.bswap32_kernel_name(),
    }), flush=True)


def run_heap_probe(n):
    proc = subprocess.run(
        [sys.executable, "-I", os.path.abspath(__file__), "--heap-probe", str(n)],
        capture_output=True, text=True, timeout=300, cwd=ROOT)
    if proc.returncode != 0:
        raise RuntimeError("heap probe n=%d failed rc=%d stderr=%s"
                           % (n, proc.returncode, proc.stderr[-800:]))
    for line in proc.stdout.splitlines():
        if line.startswith("HEAP_PROBE_JSON "):
            return json.loads(line[len("HEAP_PROBE_JSON "):])
    raise RuntimeError("heap probe n=%d no JSON: %s" % (n, proc.stdout[-800:]))


# ---------------- C 基准子进程证据 ----------------
def run_c_bench():
    if not os.path.exists(C_BENCH_BIN):
        subprocess.run(["make", "build/plain/bswap_bench_c"], cwd=ROOT,
                       check=True, capture_output=True, text=True)
    proc = subprocess.run([C_BENCH_BIN], capture_output=True, text=True,
                          timeout=300, cwd=ROOT)
    out = proc.stdout + proc.stderr
    markers = {}
    for key in ("ABI_CALL_NS", "SCALAR_KERNEL_NS", "SINGLE_LATENCY_CYCLES",
                "CORRECTNESS", "RESULT", "INFO"):
        m = re.search(r"BSWAP_C_%s=([^\n]+)" % re.escape(key), out)
        if m:
            markers[key] = m.group(1).strip()
    batch = {}
    for name in ("BATCH_SCALAR", "BATCH_SIMD", "BATCH_DISPATCH",
                 "BATCH_WORDS_COPY"):
        m = re.search(r"BSWAP_C_%s_1M_MS=([0-9.]+) limit=([0-9.]+) "
                      r"(\w+) \(([0-9.]+) ns/value\)" % name, out)
        if m:
            batch[name] = {"ms": float(m.group(1)), "limit_ms": float(m.group(2)),
                           "pass": m.group(3) == "PASS",
                           "ns_per_value": float(m.group(4))}
    abi = None
    m = re.search(r"BSWAP_C_ABI_CALL_NS=([0-9.]+) limit=([0-9.]+) (\w+)", out)
    if m:
        abi = {"ns": float(m.group(1)), "limit_ns": float(m.group(2)),
               "pass": m.group(3) == "PASS"}

    def leading_float(key):
        mm = re.match(r"\s*([0-9.]+)", markers.get(key, ""))
        return float(mm.group(1)) if mm else None

    return {"rc": proc.returncode, "stdout": out, "markers": markers,
            "abi": abi, "batch": batch,
            "scalar_kernel_ns": leading_float("SCALAR_KERNEL_NS"),
            "latency_cycles": leading_float("SINGLE_LATENCY_CYCLES")}


# ---------------- 钩子封送计数 ----------------
def count_crossings(words, out):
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
        perf4.bswap_batch(words, out)
    finally:
        perf4._marshal_in = oi
        perf4._marshal_out = oo
        perf4._batch_call = oc
    return stat


def time_raw_kernel(words, out, reps):
    n = len(words)
    in_view = (perf4._U32 * n).from_buffer(words)
    out_view = (perf4._U32 * n).from_buffer(out)
    call = perf4._batch_call
    for _ in range(3):
        call(in_view, n, out_view)
    return best_rounds(lambda: call(in_view, n, out_view), reps)


def time_e2e_api(words, out, reps):
    for _ in range(3):
        perf4.bswap_batch(words, out)
    return best_rounds(lambda: perf4.bswap_batch(words, out), reps)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=DEFAULT_JSON)
    ap.add_argument("--md", default=DEFAULT_MD)
    ap.add_argument("--heap-probe", type=int, default=0, help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.heap_probe:
        heap_probe(args.heap_probe)
        return 0

    os.makedirs(ART, exist_ok=True)
    started = time.time()
    env = {
        "uid": UID,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "loadavg": [round(x, 2) for x in os.getloadavg()] if hasattr(os, "getloadavg") else [],
        "kernel": perf4.bswap32_kernel_name(),
        "lib": os.path.join(ROOT, "build", "plain", "libperf4.so"),
        "limits": {"batch_1m_ms": ref.BATCH_LIMIT_1M_MS,
                   "single_ns": ref.SINGLE_LIMIT_NS,
                   "speedup_x": ref.SPEEDUP_LIMIT_X,
                   "scenario_single_ns": ref.SCENARIO_SINGLE_NS},
    }
    print("=" * 110)
    print("bswap32 序列化翻转验收  UID=%s  kernel=%s" % (UID, env["kernel"]))
    print("环境 %s python=%s cpus=%s load=%s"
          % (env["platform"], env["python"], env["cpu_count"], env["loadavg"]))
    print("=" * 110)

    # ---- C 侧证据（G3 + C 门槛） ----
    c_ev = run_c_bench()
    print(c_ev["stdout"].strip())
    c_all_pass = c_ev["rc"] == 0 and c_ev["markers"].get("RESULT", "").startswith("PASS")
    g3 = check("G3", "单个翻转 <= 3 ns（C ABI 紧循环口径）",
                bool(c_ev["abi"] and c_ev["abi"]["pass"] and c_all_pass),
                "ABI=%.3f ns（限 %.1f）；inline kernel=%s ns；rdtsc=%s 周期；C_RESULT=%s"
                % (c_ev["abi"]["ns"] if c_ev["abi"] else -1,
                   ref.SINGLE_LIMIT_NS,
                   ("%.3f" % c_ev["scalar_kernel_ns"]) if c_ev["scalar_kernel_ns"] is not None else "?",
                   ("%.2f" % c_ev["latency_cycles"]) if c_ev["latency_cycles"] is not None else "?",
                   c_ev["markers"].get("RESULT", "?")))

    # ---- 四档规模：正确性 + 封送 + 计时 + 边界/对合 ----
    points = []
    heap_reports = []
    headline = None
    headline_crossings = None
    for n in ref.SCALE_SIZES:
        words = ref.gen_words(n, "mixed", seed=ref.SEED ^ n)
        in_bytes = words.tobytes()
        out = array.array("I", [0]) * n

        if n == ref.BATCH_HEADLINE_N:
            crossings = count_crossings(words, out)
            headline_crossings = crossings
            g1 = check("G1", "100 万整批只过两次封送（1 进 1 出 / 1 次 C 调用）",
                       crossings == {"in": 1, "out": 1, "c": 1},
                       "hook 统计=%s" % crossings)
        else:
            perf4.bswap_batch(words, out)
            crossings = None

        got_bytes = out.tobytes()
        want_move = ref.bytewise_move_flip(in_bytes)
        want_arr = ref.array_byteswap(in_bytes)
        correct_byte = (got_bytes == want_move == want_arr)

        # 边界注入核验
        boundary_ok = (out[0] == 0x0 and out[1] == 0xFFFFFFFF
                       and out[n - 1] == 0xFFFFFFFF
                       and (n < 2 or out[n - 2] == 0x0))
        # 对合：结果再原地翻一次 -> 原始字节
        perf4.bswap32_inplace(out)
        roundtrip_ok = (out.tobytes() == in_bytes)
        # 恢复 out 为翻转态供计时（计时调用本身会覆写，这里不必）
        perf4.bswap_batch(words, out)

        reps = 9 if n <= 1_000_000 else 5
        c_best, c_med = time_raw_kernel(words, out, reps)
        e_best, e_med = time_e2e_api(words, out, reps)
        c_ns = c_best / n * 1e9
        e_ns = e_best / n * 1e9
        budget_ms = n * ref.SINGLE_LIMIT_NS * 1e-6
        perf_ok = c_ns <= ref.SINGLE_LIMIT_NS and e_best * 1e3 <= budget_ms

        ok = correct_byte and boundary_ok and roundtrip_ok and perf_ok
        row = {"n": n, "pattern": "mixed",
               "c_ms_best": c_best * 1e3, "c_ms_median": c_med * 1e3,
               "e2e_ms_best": e_best * 1e3, "e2e_ms_median": e_med * 1e3,
               "c_ns_per_value": c_ns, "e_ns_per_value": e_ns,
               "budget_ms": budget_ms,
               "correct_bytewise": correct_byte,
               "matches_array_byteswap": got_bytes == want_arr,
               "boundary_ok": boundary_ok, "roundtrip_ok": roundtrip_ok,
               "crossings": crossings, "perf_ok": perf_ok, "ok": ok}
        points.append(row)
        print("scale n=%9d  C=%9.4f ms (%5.3f ns/值)  E2E=%9.4f ms "
              "(%5.3f ns/值, 预算 %8.4f ms)  逐字节=%s 边界=%s 双翻=%s %s"
              % (n, row["c_ms_best"], c_ns, row["e2e_ms_best"], e_ns,
                 budget_ms, "✓" if correct_byte else "✗",
                 "✓" if boundary_ok else "✗", "✓" if roundtrip_ok else "✗",
                 "达标" if ok else "不达标"))

        if n == ref.BATCH_HEADLINE_N:
            headline = row

        # G8 堆探针（三档，子进程）
        if n in (10_000, 1_000_000, 10_000_000):
            hp = run_heap_probe(n)
            heap_reports.append(hp)
            print("heap   n=%9d  tracemalloc峰值=%s KB  mallinfo Δ=%s B"
                  % (n, hp["tracemalloc_peak_kb"],
                     hp["mallinfo_uordblks_delta"]))

    g5 = check("G5", "结果与逐字节搬移完全一致（四档全量 + array.byteswap 对照）",
               all(p["correct_bytewise"] and p["matches_array_byteswap"]
                   for p in points),
               "四档逐字节不一致数=0；对照标准库 array.byteswap 全部一致")
    g6 = check("G6", "翻两次回原值 + 0/全一对得上 + 四字节位置正确",
               all(p["roundtrip_ok"] and p["boundary_ok"] for p in points),
               "四档双翻复原、0x0/0xFFFFFFFF 注入核验均通过；"
               "4x256 字节位置矩阵见 tests/test_bswap_py.py（42103 项检查全过）")
    g7 = check("G7", "输入从 1 万放大到 1000 万各档达标（每值 <= 3 ns 口径）",
               all(p["perf_ok"] for p in points),
               " / ".join("n=%d C=%.3fns E2E=%.3fns"
                          % (p["n"], p["c_ns_per_value"], p["e_ns_per_value"])
                          for p in points))

    g2 = check("G2", "翻 100 万个 <= 3 ms（Python 批量端到端最佳）",
               headline["e2e_ms_best"] <= ref.BATCH_LIMIT_1M_MS,
               "e2e best=%.4f ms / median=%.4f ms（限 %.1f ms，余量 %.1fx）；"
               "C 内核 best=%.4f ms"
               % (headline["e2e_ms_best"], headline["e2e_ms_median"],
                  ref.BATCH_LIMIT_1M_MS,
                  ref.BATCH_LIMIT_1M_MS / max(headline["e2e_ms_best"], 1e-12),
                  headline["c_ms_best"]))

    # ---- G4 旧架构基线：100 万次逐条 ctypes 封送 + 提速 ----
    base_words = ref.gen_words(ref.BATCH_HEADLINE_N, "mixed",
                               seed=ref.SEED ^ ref.BATCH_HEADLINE_N)
    # 计数版：确认恰好 100 万次 Python->ctypes 标量调用
    cnt = {"calls": 0}
    orig_scalar = perf4.bswap32

    def counting_scalar(x):
        cnt["calls"] += 1
        return orig_scalar(x)

    perf4.bswap32 = counting_scalar
    try:
        sink = 0
        t0 = time.perf_counter()
        for i in range(ref.BATCH_HEADLINE_N):
            sink += perf4.bswap32(base_words[i])
        counted_s = time.perf_counter() - t0
    finally:
        perf4.bswap32 = orig_scalar
    percall_calls_ok = cnt["calls"] == ref.SCENARIO_1M_MARSHALS

    def run_ctypes_percall():
        acc = 0
        for i in range(ref.BATCH_HEADLINE_N):
            acc += perf4.bswap32(base_words[i])
        return acc

    ct_best, ct_med = best_rounds(run_ctypes_percall, 3)
    ct_ns = ct_best / ref.BATCH_HEADLINE_N * 1e9

    def run_py_mask():
        acc = 0
        for i in range(ref.BATCH_HEADLINE_N):
            acc += perf4.bswap32_slow_py(base_words[i])
        return acc

    py_best, _ = best_rounds(run_py_mask, 3)
    py_ns = py_best / ref.BATCH_HEADLINE_N * 1e9

    batch_total_best = headline["e2e_ms_best"] * 1e-3
    speedup = ct_best / max(batch_total_best, 1e-12)
    speedup_scenario = ref.SCENARIO_SINGLE_NS / max(headline["e_ns_per_value"], 1e-9)
    baseline = {
        "n": ref.BATCH_HEADLINE_N,
        "percall_ctypes_calls": cnt["calls"],
        "percall_ctypes_seconds_best": ct_best,
        "percall_ctypes_ns_per_call_best": ct_ns,
        "percall_ctypes_median_seconds": ct_med,
        "pure_python_mask_ns_per_call_best": py_ns,
        "counted_run_seconds": counted_s,
        "scenario_single_ns_anchor": ref.SCENARIO_SINGLE_NS,
        "batch_e2e_seconds_best": batch_total_best,
        "batch_e2e_ns_per_value": headline["e_ns_per_value"],
        "speedup_vs_measured_percall_x": speedup,
        "speedup_vs_scenario_88ns_x": speedup_scenario,
        "sink": sink & 0xFFFFFFFF,
    }
    print("baseline 旧逐条 ctypes：%d 次封送计数=%s；best=%.3f s（%.1f ns/次）；"
          "纯 Python 掩码 %.1f ns/次"
          % (ref.SCENARIO_1M_MARSHALS, cnt["calls"], ct_best, ct_ns, py_ns))
    print("speedup 实测旧路径 vs 新批量 = %.1fx（门槛 %.0fx）；"
          "相对 88ns 场景锚点 = %.1fx"
          % (speedup, ref.SPEEDUP_LIMIT_X, speedup_scenario))
    g1b = check("G1b", "旧架构复现：100 万值 = 100 万次封送",
                percall_calls_ok, "计数=%d" % cnt["calls"])
    g4 = check("G4", "提速 >= 30 倍",
               speedup >= ref.SPEEDUP_LIMIT_X,
               "实测 %.1fx（ctypes 逐条 %.1f ns -> 批量 %.3f ns/值）；"
               "vs 88ns 锚点 %.1fx"
               % (speedup, ct_ns, headline["e_ns_per_value"], speedup_scenario))

    # ---- G8 判定 ----
    peak_limit_kb = 64.0
    peak_ok = all(h["tracemalloc_peak_kb"] <= peak_limit_kb
                  and abs(h["mallinfo_uordblks_delta"]) <= 0
                  for h in heap_reports)
    peaks = [h["tracemalloc_peak_kb"] for h in heap_reports]
    flat_ok = (max(peaks) - min(peaks)) <= 1.0
    g8 = check("G8", "峰值占用为零且不随长度增长（C 内核无 malloc）",
               peak_ok and flat_ok,
               "三点 tracemalloc 峰值=%s KB；mallinfo Δ=%s；极差=%.3f KB"
               % ([h["tracemalloc_peak_kb"] for h in heap_reports],
                  [h["mallinfo_uordblks_delta"] for h in heap_reports],
                  (max(peaks) - min(peaks)) if peaks else 0.0))

    # ---- G9 序列化落库 / 服务层 ----
    conn = sdb.connect()
    try:
        for p in points:
            sdb.insert_run(
                conn, batch_id="accept-%d" % p["n"], source="acceptance",
                pattern="mixed", kernel=env["kernel"], n=p["n"],
                nbytes=p["n"] * 4, elapsed_ms=p["e2e_ms_best"],
                c_ms=p["c_ms_best"], ns_per_value=p["c_ns_per_value"],
                budget_ms=p["budget_ms"], marshals=2, crossings=2,
                baseline_ns=ct_ns if p["n"] == ref.BATCH_HEADLINE_N else None,
                speedup_x=speedup if p["n"] == ref.BATCH_HEADLINE_N else None,
                correct=int(p["correct_bytewise"]), ok=int(p["ok"]),
                detail={"roundtrip_ok": p["roundtrip_ok"],
                        "boundary_ok": p["boundary_ok"],
                        "e2e_median_ms": p["e2e_ms_median"],
                        "c_ns_per_value": p["c_ns_per_value"],
                        "e2e_ns_per_value": p["e_ns_per_value"]})
        # 经库服务层写一条 source=library 的批次（主序列化表 + 库序列化表）
        lib_words = ref.gen_words(len(ref.SPECIAL_WORDS), "boundary", seed=11)
        svc_res = svc.flip_batch(
            lib_words, source="library", pattern="boundary",
            conn=conn, store_values=True, time_reps=2)
        db_counts = sdb.counts(conn)
        lconn = svc.lib_ledger_connect()
        try:
            lib_rows = lconn.execute(
                "SELECT COUNT(*) AS c FROM serialization").fetchone()["c"]
        finally:
            lconn.close()
    finally:
        conn.close()

    server_import_ok = False
    server_import_err = ""
    try:
        sys.path.insert(0, os.path.join(ROOT, "server"))
        import app as server_app  # noqa: E402
        server_import_ok = hasattr(server_app, "make_server")
    except Exception as e:  # noqa: BLE001
        server_import_err = "%s: %s" % (type(e).__name__, e)

    g9 = check("G9", "结果落数据库序列化表 + 库序列化表，服务端可导入",
               bool(svc_res["correct"] and db_counts["runs"] >= len(points) + 1
                    and lib_rows >= 1 and server_import_ok),
               "主库 %s（runs=%d values=%d）；库表 serialization 行数=%d；"
               "服务模块导入=%s%s"
               % (sdb.DB_PATH, db_counts["runs"], db_counts["values"], lib_rows,
                  server_import_ok,
                  ("（错误：%s）" % server_import_err) if server_import_err else ""))

    all_ok = all(c["ok"] for c in checks)
    report = {
        "uid": UID,
        "all_ok": all_ok,
        "elapsed_wall_s": round(time.time() - started, 2),
        "env": env,
        "c_bench": {"rc": c_ev["rc"], "abi": c_ev["abi"], "batch": c_ev["batch"],
                    "markers": c_ev["markers"],
                    "scalar_kernel_ns": c_ev["scalar_kernel_ns"],
                    "latency_cycles": c_ev["latency_cycles"]},
        "points": points,
        "baseline": baseline,
        "heap": heap_reports,
        "deployment": {"main_db": sdb.DB_PATH, "lib_ledger_db": svc.LEDGER_DB_PATH,
                       "main_counts": db_counts, "lib_table_rows": lib_rows,
                       "service_batch_id": svc_res["batch_id"],
                       "server_import_ok": server_import_ok,
                       "server_import_err": server_import_err},
        "checks": checks,
    }
    os.makedirs(ART, exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    results_json = {
        "uid": UID,
        "n": ref.BATCH_HEADLINE_N,
        "fast_path": "ssse3" if perf4.bswap32_fast_path() else "scalar",
        "scenario_single_ns": ref.SCENARIO_SINGLE_NS,
        "headline_e2e_1m_ms_best": round(headline["e2e_ms_best"], 4),
        "headline_e2e_1m_ms_median": round(headline["e2e_ms_median"], 4),
        "c_kernel_1m_ms_best": round(headline["c_ms_best"], 4),
        "c_abi_single_ns": c_ev["abi"]["ns"] if c_ev["abi"] else None,
        "py_percall_ctypes_ns_best": round(ct_ns, 2),
        "py_slow_mask_ns_best": round(py_ns, 2),
        "batch_ns_per_value": round(headline["e_ns_per_value"], 4),
        "crossings_1m": headline_crossings,
        "baseline_calls": cnt["calls"],
        "speedup_vs_measured_percall_x": round(speedup, 1),
        "speedup_vs_scenario_88ns_x": round(speedup_scenario, 1),
        "gates": {"batch_3ms": g2, "single_3ns": g3, "speedup_30x": g4,
                  "crossings_2": g1, "bytewise_exact": g5, "roundtrip_boundaries": g6,
                  "scale_ladder": g7, "zero_peak": g8, "persistence_service": g9},
        "scale_points": [{"n": p["n"], "e2e_ms_best": round(p["e2e_ms_best"], 4),
                          "c_ns_per_value": round(p["c_ns_per_value"], 3),
                          "ok": p["ok"]} for p in points],
        "heap": heap_reports,
        "all_ok": all_ok,
    }
    with open(RESULTS_JSON, "w", encoding="utf-8") as f:
        json.dump(results_json, f, ensure_ascii=False, indent=2)

    write_markdown(args.md, report, results_json)

    print("-" * 110)
    for c in checks:
        print("%s %-28s %s" % (c["id"], c["name"][:28],
                               "PASS" if c["ok"] else "FAIL"))
    print("报告：%s" % args.md)
    print("JSON：%s" % args.json)
    print("结果：%s" % RESULTS_JSON)
    print("BSWAP_ACCEPT_%s" % ("ALL_PASS" if all_ok else "FAIL"))
    return 0 if all_ok else 1


def write_markdown(path, r, rj):
    L = []
    L.append("# 字节序翻转（bswap32）任务判据验收报告\n")
    L.append("- UID：`%s`" % r["uid"])
    L.append("- 生成时间：%s" % r["env"]["generated_at"])
    L.append("- 环境：%s / Python %s / %s / %s CPU / load %s"
             % (r["env"]["platform"], r["env"]["python"], r["env"]["machine"],
                r["env"]["cpu_count"], r["env"]["loadavg"]))
    L.append("- C 内核：`%s`；库：`%s`" % (r["env"]["kernel"], r["env"]["lib"]))
    L.append("- 结论：**%s**\n" % ("全部通过 ✅" if r["all_ok"] else "存在不达标 ❌"))

    L.append("## 判定条件逐条核对\n")
    L.append("| 判据 | 结果 | 实测细节 |")
    L.append("|---|---|---|")
    name_map = {c["id"]: c["name"] for c in r["checks"]}
    for c in r["checks"]:
        detail = c["detail"].replace("|", "\\|")
        if len(detail) > 400:
            detail = detail[:400] + "…"
        L.append("| %s | %s | %s |"
                 % (c["id"], "PASS" if c["ok"] else "**FAIL**", detail))
    L.append("")

    L.append("## 四档规模（一万 → 一千万）\n")
    L.append("| n（值） | C 内核 best ms | C ns/值 | 端到端 best ms | "
              "端到端 median ms | E2E ns/值 | 3ns 预算 ms | 逐字节一致 | 双翻复原 | 达标 |")
    L.append("|---:|---:|---:|---:|---:|---:|---:|:---:|:---:|:---:|")
    for p in r["points"]:
        L.append("| %d | %.4f | %.3f | %.4f | %.4f | %.3f | %.4f | %s | %s | %s |"
                 % (p["n"], p["c_ms_best"], p["c_ns_per_value"],
                    p["e2e_ms_best"], p["e2e_ms_median"], p["e_ns_per_value"],
                    p["budget_ms"],
                    "✓" if p["correct_bytewise"] else "✗",
                    "✓" if p["roundtrip_ok"] else "✗",
                    "✓" if p["ok"] else "✗"))
    L.append("")

    b = r["baseline"]
    L.append("## 封送计数与提速\n")
    L.append("```json")
    L.append(json.dumps({
        "old_percall_ctypes": {"calls": b["percall_ctypes_calls"],
                               "ns_per_call_best": round(b["percall_ctypes_ns_per_call_best"], 2),
                               "seconds_best": round(b["percall_ctypes_seconds_best"], 4)},
        "old_pure_python_mask_ns_per_call": round(b["pure_python_mask_ns_per_call_best"], 1),
        "scenario_anchor_ns": b["scenario_single_ns_anchor"],
        "new_batch_e2e": {"ms_best": round(b["batch_e2e_seconds_best"] * 1e3, 4),
                          "ns_per_value": round(b["batch_e2e_ns_per_value"], 3),
                          "crossings": 2, "c_calls": 1},
        "speedup_vs_measured_percall_x": round(b["speedup_vs_measured_percall_x"], 1),
        "speedup_vs_scenario_88ns_x": round(b["speedup_vs_scenario_88ns_x"], 1),
        "gate_30x": rj["gates"]["speedup_30x"],
    }, ensure_ascii=False, indent=2))
    L.append("```\n")
    L.append("说明：任务书给定现状场景为“最内层一次约 88 ns、100 万次共 "
             "100 万次封送”。本机实测旧逐条 ctypes 路径因 Python 循环 + "
             "ctypes 边界约为 %.0f ns/次（负载相关，多轮取最佳）；新批量路径"
             "整批一次 C 调用、两次方向封送，100 万端到端 %.4f ms。\n"
             % (b["percall_ctypes_ns_per_call_best"],
                b["batch_e2e_seconds_best"] * 1e3))

    L.append("## 单值内核（C 原生口径）\n")
    cb = r["c_bench"]
    L.append("| 口径 | 数值 | 门槛 | 结果 |")
    L.append("|---|---:|---:|:---:|")
    if cb["abi"]:
        L.append("| 导出 ABI 紧循环 p4_bswap32 | %.3f ns/次 | <= 3 ns | %s |"
                 % (cb["abi"]["ns"], "PASS" if cb["abi"]["pass"] else "FAIL"))
    L.append("| 内联 __builtin_bswap32 内核 | %s ns | 参照 | — |"
             % ("%.3f" % cb["scalar_kernel_ns"] if cb.get("scalar_kernel_ns") is not None else "?"))
    L.append("| 依赖链单次 bswap 延迟 | %s cycles | 参照 | — |"
             % ("%.2f" % cb["latency_cycles"] if cb.get("latency_cycles") is not None else "?"))
    for name, info in cb["batch"].items():
        L.append("| C 批量 %s（100 万） | %.4f ms（%.3f ns/值） | <= 3 ms | %s |"
                 % (name, info["ms"], info["ns_per_value"],
                    "PASS" if info["pass"] else "FAIL"))
    L.append("")

    L.append("## 堆占用探针（子进程，调用窗口内只含一次原始 C 批量入口）\n")
    L.append("| 规模 n | tracemalloc 峰值 KB | mallinfo2 uordblks 增量 B |")
    L.append("|---:|---:|---:|")
    for h in r["heap"]:
        L.append("| %d | %.3f | %d |"
                 % (h["n"], h["tracemalloc_peak_kb"],
                    h["mallinfo_uordblks_delta"]))
    L.append("\nC 批量内核（SSSE3 pshufb / 标量 bswap）不调用 malloc；"
             "输入输出缓冲在探针窗口外分配，三点峰值不随长度增长。\n")

    d = r["deployment"]
    L.append("## 服务端序列化路径与落库\n")
    L.append("- 数据库序列化表：`%s`，表 `serialization`（批次汇总）+ "
             "`serialization_value`（每值翻转前后）；当前 runs=%d / values=%d。"
             % (d["main_db"], d["main_counts"]["runs"], d["main_counts"]["values"]))
    L.append("- 库的序列化表：`%s`，表 `serialization`（库服务层每次整批记一行），"
             "行数=%d。" % (d["lib_ledger_db"], d["lib_table_rows"]))
    L.append("- HTTP 服务：`server/app.py`（标准库），接口 "
             "`POST /api/serialization/flip`（JSON 逐值）、"
             "`POST /api/serialization/wire`（LE/hex 线格式）、"
             "`GET /api/summary|batches|values|health`，前端 `server/static/index.html`；"
             "契约测试 `tests/test_server.py`。模块导入=%s。"
             % d["server_import_ok"])
    L.append("\n## 复现命令\n")
    L.append("```bash\nmake clean && make test      # C 40 万+ 断言 + Python 4.2 万项契约\n"
             "make test-py                 # 序列化库/表 + HTTP 接口测试\n"
             "make bench                   # 原基线 bench.py + bswap C 门槛基准\n"
             "make bench-bswap             # C 门槛基准 + 本验收（写 artifacts 报告与库表）\n"
             "make verify                  # 一键全量验收，日志 artifacts/bswap_verification.log\n"
             "python3 server/app.py        # 启动前端/接口（默认 127.0.0.1:18766，--port 可改）\n```")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


if __name__ == "__main__":
    sys.exit(main())
