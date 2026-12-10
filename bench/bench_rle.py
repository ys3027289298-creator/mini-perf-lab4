# -*- coding: utf-8 -*-
"""RLE 压缩对比基准（perf lab 5）——性能与压缩比数据的权威采集入口。

三组实现同口径对比：
  fast_avx2  python/rle.py 的公开 compress()（rlefast SIMD 内核 + ctypes，
             含封送/结果拷贝，GC 默认开启，线程局部复用 scratch）；
  old_c_o2   仓库原有朴素内核 p4_rle_bytes（src/perf4.c，-O2 编入
             libperf4.so），用同样形状的 Python 包装调用——即“现在的 C 慢实现”；
  py_naive   纯 Python 逐字节 RLE（服务端 Python 路径的典型慢形态，
             题面 4800B≈十九微秒量级剖面的忠实参考；在本机约数百微秒）。

规模点对应题面：
  headline_4800  4800 B，单次预算 2 us；
  scale_960k     960000 B（=4800 的 200 倍，用于线性缩放核对）；
  mb_1m          1 MiB，预算 400 us。

结果写入 bench/rle_report.db 的 rle_bench 表与 artifacts/rle_bench.json，
bench/rle_report.py 与 server/app.py 从同一处取数。

用法：python3 bench/bench_rle.py [--reps-small N] [--reps-large N]
"""
import argparse
import ctypes
import json
import os
import statistics
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PYDIR = os.path.join(ROOT, "python")
sys.path.insert(0, PYDIR)

import rle  # noqa: E402
import rledb  # noqa: E402
from rle_batch import generate, PATTERNS  # noqa: E402

HEADLINE_N = 4800
SCALE_N = 960_000
MB_N = 1 << 20
LIMIT_4800_US = 2.0
LIMIT_1M_US = 400.0
SEED = 20261210

POINTS = [
    ("headline_4800", HEADLINE_N, LIMIT_4800_US),
    ("scale_960k", SCALE_N, None),
    ("mb_1m", MB_N, LIMIT_1M_US),
]


def load_old_c():
    """绑定仓库 libperf4.so 里的朴素 p4_rle_bytes / p4_rle_unbytes。"""
    so = os.path.join(ROOT, "build", "plain", "libperf4.so")
    lib = ctypes.CDLL(so)
    lib.p4_rle_bytes.argtypes = [ctypes.c_char_p, ctypes.c_size_t,
                                 ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t]
    lib.p4_rle_bytes.restype = ctypes.c_size_t
    return lib


_OLD_LIB = None
_OLD_TYPES = {}


def _old_array_type(cap):
    typ = _OLD_TYPES.get(cap)
    if typ is None:
        typ = ctypes.c_uint8 * cap
        _OLD_TYPES[cap] = typ
    return typ


def old_c_compress(data):
    """与 rle.compress 同形状的包装：新输出缓冲 + 缓存数组类型 + 一次 C 调用 + 拷贝。"""
    n = len(data)
    if n == 0:
        return b""
    cap = n * 2
    out = bytearray(cap)
    view = _old_array_type(cap).from_buffer(out)
    k = _OLD_LIB.p4_rle_bytes(data, n, view, cap)
    if k == 0 and n != 0:
        raise RuntimeError("p4_rle_bytes returned 0")
    return bytes(memoryview(out)[:k])


def py_naive_rle(data):
    """纯 Python 朴素 RLE（与 p4_rle_bytes 同口径，段长上限 255）。"""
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


def measure(fn, data, reps):
    """预热后计时 reps 次，返回 (best_us, med_us)。"""
    fn(data)
    samples = []
    for _ in range(reps):
        t0 = time.perf_counter()
        fn(data)
        samples.append((time.perf_counter() - t0) * 1e6)
    samples.sort()
    best = samples[0]
    med = statistics.median(samples)
    return best, med


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps-small", type=int, default=301)
    ap.add_argument("--reps-large", type=int, default=51)
    ap.add_argument("--no-db", action="store_true")
    args = ap.parse_args(argv)

    global _OLD_LIB
    _OLD_LIB = load_old_c()
    conn = None if args.no_db else rledb.connect()

    env = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "kernel": rle.KERNEL,
        "lib": rle.library_path(),
        "python": sys.version.split()[0],
        "cpu_count": os.cpu_count(),
    }
    print("环境：kernel=%s python=%s cpus=%s"
          % (env["kernel"], env["python"], env["cpu_count"]), flush=True)
    print("基准口径：公开 compress() 入口，GC 默认开启，best/median；"
          "4800 点 %d 次，大点 %d 次\n" % (args.reps_small, args.reps_large))

    records = []
    speedups = {}  # (point,pattern) -> fast vs py_naive at 4800

    for point, n, limit in POINTS:
        reps = args.reps_small if n <= HEADLINE_N else args.reps_large
        print("== 规模点 %s  n=%d  预算=%s us =="
              % (point, n, ("%.1f" % limit) if limit else "无硬限(缩放核对)"))
        for pat in PATTERNS:
            data = generate(n, pat, SEED + n)
            enc_fast = rle.compress(data)
            ratio = len(enc_fast) / n

            fb, fm = measure(rle.compress, data, reps)
            ob, om = measure(old_c_compress, data, reps)
            # 纯 Python 参考只在 4800 与 960k 采（1MiB 纯 Python 太慢且无必要）
            pb = pm = None
            if n <= SCALE_N:
                py_reps = 51 if n == HEADLINE_N else 7
                pb, pm = measure(py_naive_rle, data, py_reps)

            su_py = (pb / fb) if pb else None
            su_old = ob / fb if fb else None
            if su_py is not None:
                speedups[(point, pat)] = su_py

            gate = None
            if limit is not None:
                gate = fb <= limit
            print("  %-5s ratio=%6.3f | fast best=%8.3f med=%8.3f%s | "
                  "oldC best=%8.3f (%.2fx) | py best=%9.1f (%s)"
                  % (pat, ratio, fb, fm,
                     (" PASS" if gate else " FAIL") if gate is not None else "      ",
                     ob, su_old or 0.0,
                     pb if pb is not None else float("nan"),
                     ("%.1fx" % su_py) if su_py else "-"), flush=True)

            rows = [
                ("fast", fb, fm, limit, gate, ratio, reps,
                 {"speedup_vs_old_c": su_old}),
                ("old_c_o2", ob, om, None, None, ratio, reps, None),
            ]
            if pb is not None:
                rows.append(("py_naive", pb, pm, None, None,
                             len(py_naive_rle(data)) / n,
                             51 if n == HEADLINE_N else 7, None))
            for impl, best_us, med_us, lim, ok, rt, rp, detail in rows:
                rec = {"point": point, "pattern": pat, "n": n, "impl": impl,
                       "best_us": round(best_us, 4), "med_us": round(med_us, 4),
                       "limit_us": lim,
                       "pass": (1 if ok else 0) if ok is not None else None,
                       "speedup_vs_py": round(su_py, 2) if impl == "fast" and su_py else None,
                       "ratio": round(rt, 4), "kernel": rle.KERNEL, "reps": rp,
                       "detail": json.dumps(detail, ensure_ascii=False) if detail else None}
                records.append(rec)
                if conn is not None:
                    rledb.insert_bench(conn, **rec)
        print()

    # 汇总 20x 判据（4800 五形态相对纯 Python 慢参考的最佳样本加速比，取最差形态）
    su4800 = {pat: speedups[("headline_4800", pat)] for pat in PATTERNS}
    min_su = min(su4800.values())
    print("4800B 相对纯 Python 朴素实现的加速比（best/best）："
          + ", ".join("%s=%.1fx" % (p, su4800[p]) for p in PATTERNS))
    print("最差形态加速比 %.1fx（要求 >= 20x）：%s\n"
          % (min_su, "PASS" if min_su >= 20 else "FAIL"))

    out_json = os.path.join(ROOT, "artifacts", "rle_bench.json")
    os.makedirs(os.path.dirname(out_json), exist_ok=True)
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump({"env": env, "speedup_4800_vs_py": su4800,
                   "min_speedup_4800": min_su, "records": records},
                  f, ensure_ascii=False, indent=2)
    if conn is not None:
        conn.close()
    print("基准数据：%s" % os.path.relpath(out_json, ROOT))
    print("          bench/rle_report.db 表 rle_bench")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
