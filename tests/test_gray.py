# -*- coding: utf-8 -*-
"""格雷码还原正确性：以 python3 -I 运行。

五项验收逐项对应：
  1) 还原结果与原码相等（八百万个逐个比对）
  2) 原码为零 -> 还原为零
  3) 原码为一 -> 还原为一
  4) 来回一趟结果不变（decode(encode(x)) == x，且 encode(decode(g)) == g）
  5) 八百万个不超过十九毫秒（见 bench/bench_gray.py）
"""
import os
import random
import sys
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4


def gray_ref_encode(x):
    return x ^ (x >> 1)


def gray_ref_decode(g):
    """逐位参考：第 i 位 = 格雷码第 i 位及以上的异或和（高位往下递推）。"""
    out = 0
    acc = 0
    for i in range(31, -1, -1):
        acc ^= (g >> i) & 1
        out |= acc << i
    return out


def main():
    # ---- 1) 采样记录中的具体病例：0..15 逐个核对 ----
    small = array("I", range(16))
    enc = perf4.gray_encode_batch(small)
    assert list(enc[:16]) == [gray_ref_encode(x) for x in range(16)]
    back = perf4.gray_decode_batch(enc)
    assert list(back) == list(range(16)), list(back[:16])
    # 旧实现在 x=8 处得到 15（差 7）；这里必须恰为 8
    assert back[8] == 8, back[8]
    print("ok  0..15: decode(encode(x)) == x  (x=8 -> %d)" % back[8])

    # ---- 2) 原码为零、3) 原码为一 ----
    for one, want in ((0, 0), (1, 1)):
        g = perf4.gray_encode(one)
        assert g == gray_ref_encode(one)
        assert perf4.gray_decode_batch(array("I", [g]))[0] == want
        assert perf4.gray_decode(g) == want
    assert perf4.gray_decode(0) == 0
    assert perf4.gray_decode(1) == 1
    print("ok  zero -> zero, one -> one")

    # ---- 4) 来回一趟结果不变 + 5) 八百万个逐个比对（等 bench 计时） ----
    N = 8_000_000
    orig = array("I", range(N))          # 原码 0..N-1，即“八百万个数”
    gray = perf4.gray_encode_batch(orig)
    back = perf4.gray_decode_batch(gray)
    assert len(back) == N
    if back != orig:
        for i, (a, b) in enumerate(zip(orig, back)):
            if a != b:
                raise AssertionError("mismatch at %d: orig=%d decoded=%d" % (i, a, b))
        raise AssertionError("length mismatch")
    print("ok  8,000,000 values decode back to original, exactly")

    # 反向：任意格雷码 encode(decode(g)) == g
    rng = random.Random(20261212)
    gs = array("I", [0, 1, 0xFFFFFFFF, 0x80000000, 0x7FFFFFFF])
    gs.extend(rng.randrange(0, 1 << 32) for _ in range(200_000))
    xs = perf4.gray_decode_batch(gs)
    gs2 = perf4.gray_encode_batch(xs)
    assert gs2 == gs, "encode(decode(g)) != g"
    # 与逐位参考对拍（抽样，参考实现纯 Python 较慢）
    for i in range(0, len(gs), 997):
        assert xs[i] == gray_ref_decode(gs[i]), (gs[i], xs[i], gray_ref_decode(gs[i]))
    print("ok  200,005 random codes: encode(decode(g)) == g and match bitwise ref")

    # 标量接口同样满足五条（0、1、8、全 1）
    for x in (0, 1, 7, 8, 9, 0xFFFFFFFF):
        assert perf4.gray_decode(perf4.gray_encode(x)) == x, x
    print("ok  scalar encode/decode roundtrip")

    # 预分配输出缓冲复用 + 原位往返 + 入参校验
    a = array("I", range(4096))
    out = array("I", [0]) * 4096
    r1 = perf4.gray_encode_batch(a, out)
    assert r1 is out
    r2 = perf4.gray_decode_batch(out, out)      # 原地
    assert r2 is out and r2 == a
    try:
        perf4.gray_decode_batch([1, 2, 3])
        raise AssertionError("list input should be rejected")
    except TypeError:
        pass
    try:
        perf4.gray_decode_batch(array("I", [1, 2]), array("I", [0]))
        raise AssertionError("length mismatch should raise")
    except ValueError:
        pass
    assert len(perf4.gray_decode_batch(array("I"))) == 0
    print("ok  buffer reuse / in-place / empty / input validation")

    print("\n全部 Python 测试通过（库：%s，内核：%s）"
          % (perf4._LIB_PATH, perf4.gray_kernel()))


if __name__ == "__main__":
    main()
