# -*- coding: utf-8 -*-
"""三亿档右转内核基准：驱动 build/.../bench_rotr（C 内核，含 inplace/copy/scalar），
解析输出并写 artifacts/rotr_results.json。性能硬门槛在 bench/accept_rotr.py。

以 python3 -I bench/bench_rotr.py 运行（先 make）。
"""
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ART = os.path.join(ROOT, "artifacts")

BIN_CANDIDATES = [
    os.path.join(ROOT, "build", "plain", "bench_rotr"),
    os.path.join(ROOT, "build", "asan", "bench_rotr"),
]


def parse_bench(text):
    out = {"lines": text.strip().splitlines()}
    m = re.search(r"n=(\d+)\s+([\d.]+) GB/buf\s+workers=(\d+)\s+dispatch=(\d+).*rounds=(\d+)", text)
    if m:
        out["n"] = int(m.group(1))
        out["gb_per_buf"] = float(m.group(2))
        out["workers"] = int(m.group(3))
        out["dispatch"] = int(m.group(4))
        out["rounds"] = int(m.group(5))
    for name in ("inplace", "copy", "scalar"):
        m = re.search(r"%s\s+best\s+([\d.]+) ms\s+mean\s+([\d.]+) ms\s+worst\s+([\d.]+) ms\s+([\d.]+) GB/s"
                      % name, text)
        if m:
            out[name] = {"best_ms": float(m.group(1)), "mean_ms": float(m.group(2)),
                         "worst_ms": float(m.group(3)), "gb_per_s": float(m.group(4))}
    m = re.search(r"correctness\(k=5 copy\) bad=(\d+)", text)
    out["correctness_bad"] = int(m.group(1)) if m else None
    return out


def main():
    binp = next((p for p in BIN_CANDIDATES if os.path.exists(p)), None)
    if binp is None:
        print("找不到 bench_rotr 二进制，先 make")
        return 2
    os.makedirs(ART, exist_ok=True)
    n = os.environ.get("P4_BENCH_N", "300000000")
    rounds = os.environ.get("P4_BENCH_ROUNDS", "5")
    print("运行 %s %s 0 %s" % (binp, n, rounds))
    t0 = time.perf_counter()
    p = subprocess.run([binp, n, "0", rounds], capture_output=True, text=True, timeout=600)
    wall = time.perf_counter() - t0
    print(p.stdout)
    if p.stderr.strip():
        print(p.stderr)
    result = parse_bench(p.stdout)
    result["wall_s"] = wall
    result["returncode"] = p.returncode
    result["binary"] = binp
    with open(os.path.join(ART, "rotr_results.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print("结果写 artifacts/rotr_results.json（wall %.1f s）" % wall)
    if p.returncode != 0 or result.get("correctness_bad"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
