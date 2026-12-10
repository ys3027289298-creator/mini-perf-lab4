# -*- coding: utf-8 -*-
"""bswap32 Python 侧性能验收 + 文件流水线计时。

门槛（题目）：
  * 一百万个值批量转换 <= 3 ms；
  * 比“现在的逐条调用”快 >= 30 倍（旧路径按仓库现有 ctypes 逐条风格实测）；
  * 单值 <= 3 ns 由 C 基准 bench/bswap_bench.c 验收（Python 逐条封送本身
    就有百纳秒开销，不可能也不应该承担这个指标——百万值必须走批量调用）。

输出 key=value 行，末尾 BSWAP_PY_RESULT=PASS/FAIL；同时把机器可读结果写到
artifacts/bswap_results.json，供验收脚本/人工核对。
"""
import array
import json
import os
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "python"))
import perf4  # noqa: E402

N = 1_000_000
LIMIT_BATCH_MS = 3.0
LIMIT_SPEEDUP_X = 30.0
# 题目给出的现状场景数字（用于对照，不参与本机门槛判定）
SCENARIO_SINGLE_NS = 90.0
SCENARIO_BATCH_MS = 86.0

ARTIFACT_DIR = os.path.join(_ROOT, "artifacts")
BUILD_DIR = os.path.join(_ROOT, "build", "bswap_bench")


def best_of(fn, rounds):
    """返回 (最佳秒数, 各轮秒数)。多轮取最小以抗调度/抢占抖动。"""
    ts = []
    for _ in range(rounds):
        t0 = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t0)
    return min(ts), ts


def main():
    os.makedirs(ARTIFACT_DIR, exist_ok=True)
    os.makedirs(BUILD_DIR, exist_ok=True)
    result = {"n": N, "fast_path": "ssse3" if perf4.bswap32_fast_path() else "scalar",
              "scenario_single_ns": SCENARIO_SINGLE_NS,
              "scenario_batch_1m_ms": SCENARIO_BATCH_MS}
    failures = []

    words = array.array("I", ((i * 2654435761 + 17) & 0xFFFFFFFF for i in range(N)))
    base_bytes = words.tobytes()
    ref_swapped = array.array("I", words)
    ref_swapped.byteswap()
    ref_bytes = ref_swapped.tobytes()

    # ---------- 1) 旧架构：逐值 Python 纯函数（慢实现基线） ----------
    def run_py_slow():
        acc = 0
        for i in range(N):
            acc += perf4.bswap32_slow_py(i)
        return acc

    py_slow_best, py_slow_rounds = best_of(run_py_slow, 3)
    py_slow_ns = py_slow_best * 1e9 / N
    result["py_slow_per_call_ns_best"] = round(py_slow_ns, 2)
    print("BSWAP_PY_SLOW_PERCALL_NS=%.1f (pure-python mask, best of 3, %.1f ms/1M)"
          % (py_slow_ns, py_slow_best * 1e3))

    # ---------- 2) 旧架构：逐值 ctypes 调用（仓库绑定的现有用法，~90ns 量级） ----------
    def run_ctypes_scalar():
        acc = 0
        for i in range(N):
            acc += perf4.bswap32(i)
        return acc

    ct_best, ct_rounds = best_of(run_ctypes_scalar, 3)
    ct_ns = ct_best * 1e9 / N
    result["ctypes_per_call_ns_best"] = round(ct_ns, 2)
    result["ctypes_batch_1m_ms_best"] = round(ct_best * 1e3, 3)
    print("BSWAP_PY_CTYPES_PERCALL_NS=%.1f (one ctypes call per value, best of 3)"
          % ct_ns)
    print("BSWAP_PY_CTYPES_BATCH_1M_MS=%.2f  <-- 现状逐条架构（题目场景 ~86 ms）"
          % (ct_best * 1e3))

    # ---------- 3) 新架构：一次批量 C 调用，原地翻转 4 MB ----------
    buf = bytearray(base_bytes)

    def run_bulk_inplace():
        perf4.bswap32_inplace(buf)

    bulk_best, bulk_rounds = best_of(run_bulk_inplace, 9)
    bulk_ms = bulk_best * 1e3
    bulk_ns = bulk_best * 1e9 / N
    result["bulk_inplace_1m_ms_best"] = round(bulk_ms, 4)
    result["bulk_inplace_ns_per_value"] = round(bulk_ns, 3)
    print("BSWAP_PY_BULK_INPLACE_1M_MS=%.4f (best of 9)  %.3f ns/value"
          % (bulk_ms, bulk_ns))
    # 每轮之间数据被原地翻转，第一轮后已不是原始数据；计时只看 kernel，
    # 但正确性在下面用独立缓冲区校验。这里重新还原供后续阶段使用。
    buf[:] = base_bytes

    # 拷贝路径：复用预分配输出缓冲（真实流水线的 out 缓冲），测的是 C 融合
    # 拷贝翻转内核；便利函数 bswap32_bytes 的“分配+拷出”端到端开销由测试覆盖。
    dst = bytearray(len(base_bytes))

    def run_bulk_copy_into():
        perf4.bswap32_copy_into(base_bytes, dst)

    copy_best, _ = best_of(run_bulk_copy_into, 9)
    copy_ms = copy_best * 1e3
    copy_ok = bytes(dst) == ref_bytes
    result["bulk_copy_into_1m_ms_best"] = round(copy_ms, 4)
    result["bulk_copy_into_correct"] = copy_ok
    print("BSWAP_PY_BULK_COPY_INTO_1M_MS=%.4f (best of 9, reused dst) correctness=%s"
          % (copy_ms, "PASS" if copy_ok else "FAIL"))
    if not copy_ok:
        failures.append("copy-into output mismatch")

    # 标准库 array.byteswap 对照（同样是 C 级批量）
    def run_array_byteswap():
        a = array.array("I", words)
        a.byteswap()
        return a

    ab_best, _ = best_of(run_array_byteswap, 7)
    result["array_byteswap_1m_ms_best"] = round(ab_best * 1e3, 4)
    print("BSWAP_PY_ARRAY_BYTESWAP_1M_MS=%.4f (stdlib reference)" % (ab_best * 1e3))

    # ---------- 4) 批量结果正确性（与 array.byteswap 逐字节一致） ----------
    perf4.bswap32_inplace(buf)
    bulk_ok = bytes(buf) == ref_bytes
    result["bulk_matches_array_byteswap"] = bulk_ok
    print("BSWAP_PY_BULK_CORRECTNESS=%s" % ("PASS" if bulk_ok else "FAIL"))
    if not bulk_ok:
        failures.append("bulk output differs from array.byteswap")
    perf4.bswap32_inplace(buf)
    roundtrip_ok = bytes(buf) == base_bytes
    result["bulk_double_swap_restores"] = roundtrip_ok
    print("BSWAP_PY_BULK_DOUBLE_ROUNDTRIP=%s" % ("PASS" if roundtrip_ok else "FAIL"))
    if not roundtrip_ok:
        failures.append("double bulk swap did not restore input")

    # ---------- 5) 门槛判定 ----------
    batch_pass = bulk_ms <= LIMIT_BATCH_MS
    result["gate_batch_3ms"] = batch_pass
    print("BSWAP_PY_GATE_BATCH_1M_3MS=%s value=%.4f ms limit=%.1f"
          % ("PASS" if batch_pass else "FAIL", bulk_ms, LIMIT_BATCH_MS))
    if not batch_pass:
        failures.append("batch %.4f ms > %.1f ms" % (bulk_ms, LIMIT_BATCH_MS))

    speedup_vs_ct = ct_best / bulk_best
    speedup_vs_scenario = SCENARIO_SINGLE_NS / bulk_ns
    result["speedup_vs_ctypes_percall_x"] = round(speedup_vs_ct, 1)
    result["speedup_vs_scenario_90ns_x"] = round(speedup_vs_scenario, 1)
    print("BSWAP_PY_SPEEDUP_VS_OLD_PERCALL_X=%.1f (ctypes 逐条 %.1f ns -> 批量 %.3f ns)"
          % (speedup_vs_ct, ct_ns, bulk_ns))
    print("BSWAP_PY_SPEEDUP_VS_SCENARIO_90NS_X=%.1f (题目 90 ns -> 实测 %.3f ns)"
          % (speedup_vs_scenario, bulk_ns))
    speed_pass = speedup_vs_ct >= LIMIT_SPEEDUP_X
    result["gate_speedup_30x"] = speed_pass
    print("BSWAP_PY_GATE_SPEEDUP_30X=%s (measured %.1fx)"
          % ("PASS" if speed_pass else "FAIL", speedup_vs_ct))
    if not speed_pass:
        failures.append("speedup %.1fx < 30x" % speedup_vs_ct)

    # ---------- 6) 端到端文件流水线阶段计时（读文件 -> 转换 -> 序列化/回执） ----------
    path = os.path.join(BUILD_DIR, "input_1m.bin")
    with open(path, "wb") as f:
        f.write(base_bytes)
    size = os.path.getsize(path)

    def stage_read():
        with open(path, "rb") as f:
            return f.read()
    read_best, _ = best_of(stage_read, 5)

    raw = stage_read()
    pbuf = bytearray(raw)

    def stage_convert():
        perf4.bswap32_inplace(pbuf)
    # 每轮都是一次完整的“绑定 + C 批量翻转”；bswap 对合，数据在正/反状态间
    # 交替不影响计时。5 轮（奇数）结束后 pbuf 恰好是翻转态，可直接核对线路字节。
    conv_best, _ = best_of(stage_convert, 5)

    # 转换后的缓冲区本身就是大端/网络序序列化字节，无需再逐值 pack；
    # 这里用 crc32 模拟“发服务端后回执入库”的校验开销。
    crc_best, _ = best_of(lambda: perf4.crc32(bytes(pbuf)), 5)

    stages = {
        "read_file_ms_best": round(read_best * 1e3, 4),
        "convert_bulk_ms_best": round(conv_best * 1e3, 4),
        "serialize_ms": 0.0,  # 零拷贝：bswap 输出即 wire bytes
        "receipt_crc32_ms_best": round(crc_best * 1e3, 4),
        "file_bytes": size,
    }
    result["pipeline_stages"] = stages
    print("BSWAP_PY_PIPELINE read_file=%.4f ms  convert=%.4f ms  "
          "serialize=0.0000 ms(zero-copy)  receipt_crc32=%.4f ms  (%d bytes)"
          % (stages["read_file_ms_best"], stages["convert_bulk_ms_best"],
             stages["receipt_crc32_ms_best"], size))
    pipe_ok = bytes(pbuf) == ref_bytes  # 最后一次 stage_convert 已翻转
    print("BSWAP_PY_PIPELINE_WIRE=%s" % ("PASS" if pipe_ok else "FAIL"))
    if not pipe_ok:
        failures.append("pipeline wire mismatch")

    with open(os.path.join(ARTIFACT_DIR, "bswap_results.json"), "w",
              encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("BSWAP_PY_RESULTS_JSON=artifacts/bswap_results.json")

    overall = not failures
    print("BSWAP_PY_RESULT=%s" % ("PASS" if overall else "FAIL"))
    for msg in failures:
        print("BSWAP_PY_FAILURE:", msg)
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(main())
