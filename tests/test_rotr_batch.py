# -*- coding: utf-8 -*-
"""批量循环右转（任务书口径）正确性：对拍逐位参考实现。以 python3 -I 运行。

任务书要求逐条落在这里：
  1) 转完之后每一位都还在（popcount 守恒 + 全局按位计数整体环移 + 逐值对参考）；
  2) 转 0 位 == 原值；
  3) 转 32 位 == 原值；
  4) 转两次 5 位 == 转一次 10 位；
  5) 转 1 位也对（单比特/边界/随机全 k 覆盖）。
性能门槛在 bench/accept_rotr.py（3 亿 <= 82 ms、6 亿 <= 164 ms）。
"""
import os
import random
import sys
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4


def rotr_ref(x, k):
    """任务书逐位参考：把第 i 位搬到 (i+k)&31；k=5 时最低 5 位接原最高 5 位。"""
    k &= 31
    x &= 0xFFFFFFFF
    if not k:
        return x
    r = 0
    for i in range(32):
        if x & (1 << i):
            r |= 1 << ((i + k) & 31)
    return r


def check(a, k, label):
    out = perf4.rotr_batch(a, k)
    assert len(out) == len(a), "长度不一致: %s" % label
    for i, (x, got) in enumerate(zip(a, out)):
        want = rotr_ref(x, k)
        assert got == want, "%s[%d] x=%#010x k=%d got=%#010x want=%#010x" % (
            label, i, x, k, got, want)
    return out


def bits_of(a):
    """32 个位置上各有多少个 1。"""
    counts = [0] * 32
    for x in a:
        for b in range(32):
            if x & (1 << b):
                counts[b] += 1
    return counts


def rotate_counts(counts, k):
    """任务口径下输出第 b 位的计数 = 输入第 (b-k)&31 位的计数。"""
    k &= 31
    return [counts[(b - k) & 31] for b in range(32)]


def main():
    # 0) 任务书头条接线（k=5）：任意 x，输出最低 5 位 == 原最高 5 位
    rng0 = random.Random(20261212)
    for _ in range(10000):
        x = rng0.getrandbits(32)
        y = perf4.rotr_task(x, 5)
        assert (y & 0x1F) == (x >> 27), "headline low5<-high5 failed x=%#x y=%#x" % (x, y)
        assert y == rotr_ref(x, 5)
    for x, k, want in ((0x80000000, 5, 0x10), (0xC8000000, 5, 0x19),
                       (0x0000001F, 5, 0x3E0), (0xFFFFFFFF, 5, 0xFFFFFFFF),
                       (0x00000001, 1, 0x00000002), (0x80000000, 1, 0x00000001)):
        assert perf4.rotr_task(x, k) == want, (hex(x), k, hex(perf4.rotr_task(x, k)), hex(want))
    print("ok  headline: rotr5 low5 == original high5; rotr1 wrap")

    # 1) 边界值 × 全部 32 个 k
    boundary = array("I", [0, 1, 0x80000000, 0xFFFFFFFF, 0x12345678, 0xDEADBEEF])
    for k in range(32):
        check(boundary, k, "boundary k=%d" % k)
    print("ok  boundary x32 k values")

    # 2) 单比特：每个位置单独转；k=1 时 bit31 -> bit0，bit0 -> bit1
    single = array("I", (1 << b for b in range(32)))
    for k in (0, 1, 4, 5, 15, 16, 31, 32):
        out = check(single, k, "single-bit k=%d" % k)
        for b in range(32):
            assert out[b] == 1 << ((b + k) & 31)
    assert perf4.rotr_task(0x80000000, 1) == 1
    assert perf4.rotr_task(1, 1) == 2
    print("ok  single-bit positions, k=1 wrap correct")

    # 3) 确定性随机大样本：所有 32 个 k
    rng = random.Random(20261212)
    vals = [0] * 64 + [0xFFFFFFFF] * 32
    vals += [rng.randrange(0, 1 << 32) for _ in range(20000)]
    a = array("I", vals)
    for k in range(32):
        check(a, k, "random k=%d" % k)
    print("ok  deterministic random x32 k values")

    # 4) 转 0 / 转 32 == 原值（批量异址 + 原地）
    a = array("I", (rng.randrange(0, 1 << 32) for _ in range(4096)))
    z = perf4.rotr_batch(a, 0)
    t = perf4.rotr_batch(a, 32)
    assert list(z) == list(a) == list(t)
    perf4.rotr_inplace(a, 0)
    perf4.rotr_inplace(a, 32)
    assert list(a) == list(z)
    print("ok  rotate 0 / 32 == identity")

    # 5) 转两次 5 == 转一次 10；组合律
    a = array("I", (rng.randrange(0, 1 << 32) for _ in range(4096)))
    twice = perf4.rotr_batch(perf4.rotr_batch(a, 5), 5)
    once = perf4.rotr_batch(a, 10)
    assert list(twice) == list(once)
    for k1, k2 in ((5, 27), (1, 31), (17, 15), (10, 22)):
        assert list(perf4.rotr_batch(perf4.rotr_batch(a, k1), k2)) == list(a)
    print("ok  rotr5 twice == rotr10, and k + (32-k) == identity")

    # 6) 每一位都还在：popcount 守恒 + 按位计数整体环移
    a = array("I", (rng.randrange(0, 1 << 32) for _ in range(8192)))
    want_counts = bits_of(a)
    for k in (1, 5, 13, 31):
        out = perf4.rotr_batch(a, k)
        got_counts = bits_of(out)
        assert got_counts == rotate_counts(want_counts, k), "k=%d 位计数不守恒" % k
        for x, y in zip(a, out):
            assert bin(x).count("1") == bin(y).count("1")
    print("ok  every bit still present (popcount + global bit-count rotation)")

    # 7) 原地路径与异址路径一致；复用输出缓冲
    a = array("I", (rng.randrange(0, 1 << 32) for _ in range(8192)))
    expect = perf4.rotr_batch(a, 7)
    ai = array("I", a)
    perf4.rotr_inplace(ai, 7)
    assert list(ai) == list(expect)
    out = array("I", [0]) * len(a)
    r = perf4.rotr_into(a, out, 7)
    assert r is out and list(out) == list(expect)
    r2 = perf4.rotr_batch(a, 19, out)
    assert r2 is out and list(out) == list(perf4.rotr_batch(a, 19))
    print("ok  inplace / into / buffer reuse")

    # 8) bytearray / memoryview / 切片 memoryview 原地路径
    raw = bytearray(len(a) * 4)
    mvv = memoryview(raw).cast("I")
    mvv[:] = a
    expect = perf4.rotr_batch(a, 11)
    perf4.rotr_inplace(raw, 11)
    assert list(memoryview(raw).cast("I")) == list(expect)
    mvv[:] = a
    perf4.rotr_inplace(memoryview(raw).cast("I"), 11)
    assert list(memoryview(raw).cast("I")) == list(expect)
    big = array("I", (rng.randrange(0, 1 << 32) for _ in range(10000)))
    tail_orig = array("I", big[7000:])
    view = memoryview(big)[:7000]
    expv = perf4.rotr_batch(array("I", big[:7000]), 5)
    perf4.rotr_inplace(view, 5)
    assert list(view) == list(expv)
    assert list(big[7000:]) == list(tail_orig)  # 切片外尾部未受影响
    print("ok  bytearray / memoryview / sliced contiguous view inplace")

    # 9) 负数按补码解释；list/tuple 输入
    assert perf4.rotr_task(-1, 5) == 0xFFFFFFFF
    assert perf4.rotr_task(-2, 1) == rotr_ref(0xFFFFFFFE, 1)
    assert list(perf4.rotr_batch([-1, -2], 1)) == [0xFFFFFFFF, rotr_ref(0xFFFFFFFE, 1)]
    assert list(perf4.rotr_batch((-1,), 0)) == [0xFFFFFFFF]
    print("ok  negative values / list / tuple")

    # 10) 空批与类型校验
    assert len(perf4.rotr_batch(array("I"), 5)) == 0
    assert len(perf4.rotr_batch([], 5)) == 0
    for bad in (b"abc", "abc", object()):
        try:
            perf4.rotr_batch(bad, 5)
            raise AssertionError("非法入参应当被拒绝: %r" % type(bad))
        except (TypeError, ValueError):
            pass
    try:
        perf4.rotr_batch(array("I", [1, 2]), 5, array("I", [0]))
        raise AssertionError("out 长度不符应当报错")
    except ValueError:
        pass
    try:
        perf4.rotr_inplace(b"abcd", 5)
        raise AssertionError("只读缓冲应当被拒绝")
    except TypeError:
        pass
    try:
        perf4.rotr_inplace(bytearray(3), 5)
        raise AssertionError("非 4 倍数长度应当报错")
    except ValueError:
        pass
    print("ok  empty / input validation")

    # 11) 单值绑定与纯 Python 参考一致（含任意 k）
    for _ in range(1000):
        x = rng.randrange(0, 1 << 32)
        k = rng.randrange(-40, 72)
        assert perf4.rotr_task(x, k) == rotr_ref(x, k)
        assert perf4.rotr_slow_py(x, k) == rotr_ref(x, k)
    print("ok  scalar binding")

    print("\ndispatch=%s workers=%d lib=%s" % (perf4.rotr_dispatch(), perf4.rotr_workers(), perf4._LIB_PATH))
    print("全部 Python 测试通过")


if __name__ == "__main__":
    main()
