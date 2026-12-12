# -*- coding: utf-8 -*-
"""批量循环左移正确性：对拍逐位参考实现。以 python3 -I 运行。

任务书的五条判据全部落在这里：
  1) 转完之后每一位都还在（按位多集合相等）；
  2) 转 0 位 == 原值；
  3) 转 32 位 == 原值；
  4) 转两次 5 位 == 转一次 10 位；
  5) 正确性全量对拍；性能门槛在 bench/bench_rotl.py。
"""
import os
import random
import sys
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4


def rotl_ref(x, k):
    """逐位参考：把第 i 位搬到 (i+k)&31。"""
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
    out = perf4.rotl_batch(a, k)
    assert len(out) == len(a), "长度不一致: %s" % label
    for i, (x, got) in enumerate(zip(a, out)):
        want = rotl_ref(x, k)
        assert got == want, "%s[%d] x=%#010x k=%d got=%#010x want=%#010x" % (
            label, i, x, k, got, want)
    return out


def bits_of(a):
    """值集合的 32 位位置按位统计：每一位上有多少个 1。"""
    counts = [0] * 32
    for x in a:
        for b in range(32):
            if x & (1 << b):
                counts[b] += 1
    return counts


def rotate_counts(counts, k):
    """整批旋转后每一位的 1 数应当整体环移。"""
    k &= 31
    return [counts[(b - k) & 31] for b in range(32)]


def main():
    # 1) 边界
    boundary = array("I", [0, 1, 0x80000000, 0xFFFFFFFF, 0x12345678, 0xDEADBEEF])
    for k in range(32):
        check(boundary, k, "boundary k=%d" % k)
    print("ok  boundary x32 k values")

    # 2) 单比特：每个位置单独转
    single = array("I", (1 << b for b in range(32)))
    for k in (0, 1, 4, 5, 15, 16, 31, 32):
        out = check(single, k, "single-bit k=%d" % k)
        for b in range(32):
            assert out[b] == 1 << ((b + k) & 31)
    print("ok  single-bit positions")

    # 3) 确定性随机大样本：所有 32 个 k
    rng = random.Random(20261212)
    vals = [0] * 64 + [0xFFFFFFFF] * 32
    vals += [rng.randrange(0, 1 << 32) for _ in range(20000)]
    a = array("I", vals)
    for k in range(32):
        check(a, k, "random k=%d" % k)
    print("ok  deterministic random x32 k values")

    # 4) 转 0 / 转 32 == 原值
    a = array("I", (rng.randrange(0, 1 << 32) for _ in range(4096)))
    z = perf4.rotl_batch(a, 0)
    t = perf4.rotl_batch(a, 32)
    assert list(z) == list(a) == list(t)
    perf4.rotl_inplace(a, 0)
    perf4.rotl_inplace(a, 32)
    assert list(a) == list(z)
    print("ok  rotate 0 / 32 == identity")

    # 5) 转两次 5 位 == 转一次 10 位
    a = array("I", (rng.randrange(0, 1 << 32) for _ in range(4096)))
    twice = perf4.rotl_batch(perf4.rotl_batch(a, 5), 5)
    once = perf4.rotl_batch(a, 10)
    assert list(twice) == list(once)
    # 组合律：任意 k1+k2 == 32 时复原
    for k1, k2 in ((5, 27), (1, 31), (17, 15), (10, 22)):
        assert list(perf4.rotl_batch(perf4.rotl_batch(a, k1), k2)) == list(a)
    print("ok  rot5 twice == rot10, and k + (32-k) == identity")

    # 6) 每一位都还在（整批按位统计整体环移，无丢失、无多出）
    a = array("I", (rng.randrange(0, 1 << 32) for _ in range(8192)))
    want_counts = bits_of(a)
    for k in (1, 5, 13, 31):
        out = perf4.rotl_batch(a, k)
        got_counts = bits_of(out)
        assert got_counts == rotate_counts(want_counts, k), "k=%d 位计数不守恒" % k
        # 也为每个值单独保证 popcount 不变（每一位都还在）
        for x, y in zip(a, out):
            assert bin(x).count("1") == bin(y).count("1")
    print("ok  every bit still present (bit-count conservation)")

    # 7) 原地路径与异址路径一致；复用输出缓冲
    a = array("I", (rng.randrange(0, 1 << 32) for _ in range(8192)))
    expect = perf4.rotl_batch(a, 7)
    ai = array("I", a)
    perf4.rotl_inplace(ai, 7)
    assert list(ai) == list(expect)
    out = array("I", [0]) * len(a)
    r = perf4.rotl_into(a, out, 7)
    assert r is out and list(out) == list(expect)
    # 复用再跑一次别的 k
    r2 = perf4.rotl_batch(a, 19, out)
    assert r2 is out and list(out) == list(perf4.rotl_batch(a, 19))
    print("ok  inplace / into / buffer reuse")

    # 8) bytearray / memoryview 原地路径（三亿场景常用可写大缓冲）
    raw = bytearray(len(a) * 4)
    mvv = memoryview(raw).cast("I")
    mvv[:] = a
    expect = perf4.rotl_batch(a, 11)
    perf4.rotl_inplace(raw, 11)
    assert list(memoryview(raw).cast("I")) == list(expect)
    mvv[:] = a
    perf4.rotl_inplace(memoryview(raw).cast("I"), 11)
    assert list(memoryview(raw).cast("I")) == list(expect)
    print("ok  bytearray / memoryview inplace")

    # 9) 负数按补码解释；list/tuple 输入
    assert perf4.rotl(-1, 5) == 0xFFFFFFFF
    assert perf4.rotl(-2, 1) == rotl_ref(0xFFFFFFFE, 1)
    assert list(perf4.rotl_batch([-1, -2], 1)) == [0xFFFFFFFF, rotl_ref(0xFFFFFFFE, 1)]
    assert list(perf4.rotl_batch((-1,), 0)) == [0xFFFFFFFF]
    print("ok  negative values / list / tuple")

    # 10) 空批与类型校验
    assert len(perf4.rotl_batch(array("I"), 5)) == 0
    assert len(perf4.rotl_batch([], 5)) == 0
    for bad in (b"abc", "abc", object()):
        try:
            perf4.rotl_batch(bad, 5)
            raise AssertionError("非法入参应当被拒绝: %r" % type(bad))
        except (TypeError, ValueError):
            pass
    try:
        perf4.rotl_batch(array("I", [1, 2]), 5, array("I", [0]))
        raise AssertionError("out 长度不符应当报错")
    except ValueError:
        pass
    try:
        perf4.rotl_inplace(b"abcd", 5)
        raise AssertionError("只读缓冲应当被拒绝")
    except TypeError:
        pass
    try:
        perf4.rotl_inplace(bytearray(3), 5)
        raise AssertionError("非 4 倍数长度应当报错")
    except ValueError:
        pass
    print("ok  empty / input validation")

    # 11) 单值绑定与参考一致
    for _ in range(1000):
        x = rng.randrange(0, 1 << 32)
        k = rng.randrange(-40, 72)
        assert perf4.rotl(x, k) == rotl_ref(x, k)
        assert perf4.rotl_slow_py(x, k) == rotl_ref(x, k)
    print("ok  scalar binding")

    print("\ndispatch=%s workers=%d lib=%s" % (perf4.rotl_dispatch(), perf4.rotl_workers(), perf4._LIB_PATH))
    print("全部 Python 测试通过")


if __name__ == "__main__":
    main()
