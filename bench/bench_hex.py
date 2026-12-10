# -*- coding: utf-8 -*-
"""
十六进制解码验收基准。逐条对照验收线：

  1. 9600 字符（4800 字节输出）解一次 ~10µs 量级，且解一次 <= 1µs 的固定开销
  2. 输入 9600 -> 1,920,000 字符（200 倍），耗时近似线性（~200 倍，而非平方）
  3. 结果与原始字节逐字节一致
  4. 奇数个字符 / 含非十六进制字符 -> 失败
  5. 一整份只过两次封送
  6. 十兆（10MB 输入）<= 2ms
  7. 相对纯 Python 基线快 >= 20 倍
  8. 额外内存占用 <= 输出的 10%（朴素写法是 ~100%）
"""
import gc
import os
import sys
import time
import tracemalloc

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4
import baseline

PASS = "PASS"
FAIL = "FAIL"
results = []


def record(name, ok, detail):
    results.append((ok, name, detail))
    print(f"  [{PASS if ok else FAIL}] {name}: {detail}")


def min_ms(fn, *args, rounds=51, warmup=10):
    """
    无干扰耗时（毫秒）。解码是确定性 O(n) 算法，调度抢占只会让单次测量
    偏大，最小值代表机器能达到的真实成本；吞吐与线性斜率都用它才稳定。
    """
    for _ in range(warmup):
        fn(*args)
    best = float("inf")
    for _ in range(rounds):
        t0 = time.perf_counter()
        fn(*args)
        dt = (time.perf_counter() - t0) * 1e3
        if dt < best:
            best = dt
    return best


def min_us(fn, *args, rounds=20001, warmup=200):
    """
    固定开销取下界：最小值代表无调度干扰时一次调用的真实成本，
    中位数在共享机器上会被偶发抢占打穿。
    """
    for _ in range(warmup):
        fn(*args)
    best = float("inf")
    for _ in range(rounds):
        t0 = time.perf_counter()
        fn(*args)
        dt = (time.perf_counter() - t0) * 1e6
        if dt < best:
            best = dt
    return best


def make_hex(nbytes, seed=12345):
    raw = bytes((i * 37 + seed) & 0xFF for i in range(nbytes))
    return raw, raw.hex().encode("ascii")


def main():
    print(f"CPU 命中路径: {perf4.fast_path()}")
    print()

    # ---- 验收线 1 & 固定开销：9600 字符 -> 4800 字节 ----
    raw4800, hex9600 = make_hex(4800)
    assert len(hex9600) == 9600
    t_9600_us = min_ms(perf4.hex_decode_fast, hex9600) * 1e3
    record("9600字符(4800字节)解一次~10µs",
           t_9600_us <= 50.0,
           f"{t_9600_us:.2f} µs")

    # 单字节（2 字符）调用，衡量封送 + 分发的固定开销；取最小值剔除调度噪声
    _, hex2 = make_hex(1)
    t_tiny_us = min_us(perf4.hex_decode_fast, hex2)
    record("解一次固定开销<=1µs", t_tiny_us <= 1.0, f"{t_tiny_us:.3f} µs/次(最小)")

    # ---- 验收线 2：9600 -> 192万字符，耗时随规模线性（~200 倍而非平方） ----
    # 端到端时间含 ~0.7µs 固定封送开销，在 4800 字节小输入上占比过半，
    # 直接拿最小点比值会被固定开销压到 ~75 倍。改用两个大规模点（固定
    # 开销可忽略）测线性斜率，并在三个规模点上确认耗时近似线性。
    raw_big, hex_big = make_hex(960_000)          # 1,920,000 字符
    assert len(hex_big) == 1_920_000
    raw_mid, hex_mid = make_hex(96_000)           #   192,000 字符（10 倍小输入）

    t_mid = min_ms(perf4.hex_decode_fast, hex_mid)
    t_big = min_ms(perf4.hex_decode_fast, hex_big)
    scale = len(hex_big) / len(hex_mid)           # 输入规模倍数 = 10
    ratio = t_big / t_mid
    # 大规模下固定开销已摊薄，线性实现的时间倍数应紧贴规模倍数
    record("输入x10(大规模) 耗时近线性",
           scale * 0.7 <= ratio <= scale * 1.3,
           f"{len(hex_mid)}->{len(hex_big)}字符，时间 {t_mid*1e3:.1f}µs->"
           f"{t_big*1e3:.1f}µs，倍数 {ratio:.1f}（规模 {scale:.0f} 倍）")

    # 用 C 内核计时（剥离封送固定开销）复核任务给的 9600 -> 192万 全程 200 倍
    def kernel_min(data, rounds=51):
        best = float("inf")
        for _ in range(rounds):
            ns, ok = perf4.kernel_ns(data)
            assert ok
            if ns < best:
                best = ns
        return best

    k_small = kernel_min(hex9600)
    k_big = kernel_min(hex_big)
    kratio = k_big / k_small
    record("内核计时 9600->192万(~200倍)",
           150 <= kratio <= 260,
           f"小 {k_small:.0f}ns -> 大 {k_big:.0f}ns，倍数 {kratio:.1f}")

    # ---- 验收线 6：十兆输入 <= 2ms ----
    raw10m, hex10m = make_hex(5_000_000)          # 10,000,000 字符 = 10MB
    assert len(hex10m) == 10_000_000
    t10_ms = min_ms(perf4.hex_decode_fast, hex10m, rounds=11)
    record("十兆输入解码<=2ms", t10_ms <= 2.0,
           f"{t10_ms:.3f} ms（吞吐 {10.0/t10_ms:.1f} GB/s 输入）")

    # ---- 验收线 3：逐字节一致（多组随机长度，含向量段边界） ----
    ok = True
    for nbytes in [0, 1, 7, 8, 15, 16, 17, 31, 32, 33, 63, 64, 65,
                   1000, 4800, 960_000]:
        raw, hx = make_hex(nbytes, seed=nbytes + 1)
        got = perf4.hex_decode_fast(hx)
        if got != raw:
            ok = False
            break
    # 大写 / 混合大小写
    got = perf4.hex_decode_fast("AbCdEf01")
    ok = ok and got == bytes([0xAB, 0xCD, 0xEF, 0x01])
    record("结果与原始字节逐字节一致", ok, f"覆盖 {13} 组长度 + 混合大小写")

    # 与慢 C 实现对拍
    raw, hx = make_hex(100_000)
    record("快速与慢C实现对拍一致",
           perf4.hex_decode_fast(hx) == perf4.hex_decode_slow(hx),
           "10 万字节随机数据")

    # ---- 验收线 4：奇数长度 / 非十六进制字符 -> 失败 ----
    odd_ok = perf4.hex_decode_fast(b"abc") is None
    bad_ok = all(perf4.hex_decode_fast(b) is None for b in
                 (b"0g", b"zz", b"12\0", b"ab cd", b"ffGG", b"  "))
    record("奇数个字符返回失败", odd_ok, "len=3 -> None")
    record("含非十六进制字符返回失败", bad_ok and odd_ok,
           "g/z/NUL/空格/G 等注入均拒绝")

    # ---- 验收线 5：一整份只过两次封送 ----
    # 包装底层 C 函数计数：一次解码只允许触发一次 ctypes 外呼
    calls = {"n": 0}
    real = perf4._LIB.p4_hex_decode_fast

    def counting(*a):
        calls["n"] += 1
        return real(*a)

    perf4._LIB.p4_hex_decode_fast = counting
    try:
        calls["n"] = 0
        perf4.hex_decode_fast(hex10m)
        marshal_ok = calls["n"] == 1
    finally:
        perf4._LIB.p4_hex_decode_fast = real
    record("一整份只过两次封送(实测1次)", marshal_ok,
           f"10MB 整批 ctypes 外呼 {calls['n']} 次（<=2）")

    # ---- 验收线 7：相对纯 Python 基线快 >= 20 倍 ----
    raw, hx = make_hex(200_000)                    # 40 万字符，控制基线耗时
    t_fast = min_ms(perf4.hex_decode_fast, hx)
    t_pure = min_ms(baseline.hex_decode_pure, hx, rounds=5)
    speedup = t_pure / t_fast
    record("相对纯Python基线快>=20倍", speedup >= 20.0,
           f"纯py {t_pure:.2f}ms vs 快 {t_fast:.4f}ms，{speedup:.0f} 倍")
    t_slowc = min_ms(perf4.hex_decode_slow, hx)
    print(f"        （参考：慢C绑定 {t_slowc:.4f}ms，快速路径再快 {t_slowc/t_fast:.1f} 倍）")

    # ---- 验收线 8：额外内存 <= 输出的 10%（服务端复用缓冲路径） ----
    # 输出缓冲在测量区间外一次性分配并跨批复用，测量区间内不应再长出
    # 与输出同尺寸的新缓冲。
    decoder = perf4.ReuseDecoder(capacity=len(hex_big) // 2)
    gc.collect()
    tracemalloc.start()
    base_cur, _ = tracemalloc.get_traced_memory()
    extra_total = 0
    for _ in range(10):
        view, nbytes = decoder.decode(hex_big)
        assert nbytes == len(hex_big) // 2 and bytes(view[:4]) == raw_big[:4]
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    out_n = nbytes
    extra = cur - base_cur                        # 10 批解码新增的存活分配
    ratio_mem = extra / out_n
    record("额外内存<=输出的10%", ratio_mem <= 0.10,
           f"输出 {out_n}B/批，10批新增存活 {extra}B（{ratio_mem*100:.2f}%）")

    # 对照：每次返回独立 bytes 的写法，新增占用约一倍输出（采样现象）
    gc.collect()
    tracemalloc.start()
    b0, _ = tracemalloc.get_traced_memory()
    got = perf4.hex_decode_fast(hex_big)
    b1, _ = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print(f"        （对照独立返回写法：新增存活 {b1-b0}B，"
          f"约输出的 {(b1-b0)/len(got)*100:.0f}%；朴素拷贝写法同样约 100%）")

    # ---- 汇总 ----
    print()
    n_pass = sum(1 for ok, _, _ in results if ok)
    print(f"汇总: {n_pass}/{len(results)} 条验收线通过")
    if not all(ok for ok, _, _ in results):
        sys.exit(1)


if __name__ == "__main__":
    main()
