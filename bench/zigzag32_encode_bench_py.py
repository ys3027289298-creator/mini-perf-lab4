# -*- coding: utf-8 -*-
"""32 位 ZigZag 编码 Python 侧验收基准（经 ctypes 批量接口）。

门槛与 C 基准一致：编 1e8 <= 36 ms、2e8 <= 72 ms。
按多轮最小值判定（共享 VM 上代表内核可达耗时），median 也逐行打印；
每行另有 ``MEDIAN_GATE`` 显示典型轮是否也达标。Python 侧整批一次封送；
另给逐条封送的历史慢路径作对照，说明为什么百万级数据必须走批量接口。
以 python3 -I 运行。
"""
import os
import sys
import time
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4

N_100M = 100_000_000
N_200M = 200_000_000
LIMIT_100M_MS = 36.0
LIMIT_200M_MS = 72.0
ROUNDS = 25
WARMUP = 2


def now_ms():
    return time.perf_counter() * 1000.0


def build_input(n):
    """构造确定性 int32 输入：一块 64K 的混合正负样本，然后按 C 速度平铺。

    样本里有零、一、最小/最大 int32 和大量递推值，平铺后仍然覆盖
    正负与各位宽；平铺用 array 切片赋值，由 CPython 在 C 层完成。
    """
    block_len = 1 << 16
    block = array("I", [(k * 2654435761) & 0xFFFFFFFF for k in range(block_len)])
    block[0] = 0
    block[1] = 1
    block[2] = 0xFFFFFFFF        # -1
    block[3] = 0x80000000        # INT32_MIN
    block[4] = 0x7FFFFFFF        # INT32_MAX
    # 让奇数槽位取负：最高位翻转，按 int32 读就是负值
    for i in range(5, block_len, 2):
        block[i] ^= 0x80000000
    u = array("I", [0]) * n
    filled = 0
    while filled + block_len <= n:
        u[filled:filled + block_len] = block
        filled += block_len
    if filled < n:
        u[filled:n] = block[: n - filled]
    return array("i", u.tobytes())


def time_min_median(fn, warmup=WARMUP, rounds=ROUNDS):
    for _ in range(warmup):
        fn()
    ts = []
    for _ in range(rounds):
        t0 = now_ms()
        fn()
        ts.append(now_ms() - t0)
    ts.sort()
    return ts[0], ts[len(ts) // 2], sum(ts) / len(ts)


def gate(n, limit_ms, src, out, tag):
    mn, med, mean = time_min_median(lambda: perf4.zz32_encode_batch(src, out))
    gate_ok = mn <= limit_ms
    print("ZZ32ENC_PY_%s n=%d min_ms=%.3f median_ms=%.3f mean_ms=%.3f "
          "ns_per_value=%.4f limit_ms=%.1f gate_stat=min GATE=%s"
          % (tag, n, mn, med, mean, med * 1e6 / n, limit_ms,
             "PASS" if gate_ok else "FAIL"))
    print("ZZ32ENC_PY_%s MEDIAN_GATE=%s median_ms=%.3f"
          % (tag, "PASS" if med <= limit_ms else "FAIL", med))
    return gate_ok


def check_roundtrip(n, src, out):
    perf4.zz32_encode_batch(src, out)
    back = perf4.zz32_decode_batch(out)
    if back.tobytes() != src.tobytes():
        print("ZZ32ENC_PY_ROUNDTRIP=FAIL n=%d" % n)
        return False
    for i in (0, 1, 2, 3, 4, n // 2, n - 1):
        if perf4.zz32_decode(perf4.zz32_encode(src[i])) != src[i]:
            print("ZZ32ENC_PY_ROUNDTRIP=FAIL sample i=%d" % i)
            return False
    print("ZZ32ENC_PY_ROUNDTRIP=PASS n=%d" % n)
    return True


def main():
    print("ZZ32ENC_PY_INFO fast_path=%s level=%d"
          % (perf4.zz32_fast_path_name(), perf4.zz32_fast_path()))
    anchors = [(0, 0), (-1, 1), (1, 2), (-2, 3), (2, 4),
               (2**31 - 1, 0xFFFFFFFE), (-2**31, 0xFFFFFFFF)]
    for v, want in anchors:
        if perf4.zz32_encode(v) != want:
            print("ZZ32ENC_PY_ANCHOR_FAIL v=%d got=%d want=%d"
                  % (v, perf4.zz32_encode(v), want))
            print("ZZ32ENC_PY_RESULT=FAIL")
            return 1
    print("ZZ32ENC_PY_ANCHORS=PASS count=%d" % len(anchors))

    ok = True
    for n, limit, tag in ((N_100M, LIMIT_100M_MS, "ENCODE_100M"),
                          (N_200M, LIMIT_200M_MS, "ENCODE_200M")):
        src = build_input(n)
        out = array("I", [0]) * n
        ok &= gate(n, limit, src, out, tag)
        if tag == "ENCODE_200M":
            ok &= check_roundtrip(n, src, out)
        del src, out

    # 逐条封送的历史慢路径对照：一万次单值调用
    t0 = now_ms()
    for i in range(10000):
        perf4.zz32_encode((i * 2654435761) & 0xFFFFFFFF)
    print("ZZ32ENC_PY_PER_CALL_US=%.3f (10000 次单值封送)"
          % ((now_ms() - t0) / 10000 * 1000))

    print("ZZ32ENC_PY_RESULT=%s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
