# -*- coding: utf-8 -*-
"""next_pow2 五项契约的 Python/ctypes 测试。以 python3 -I 运行。

题目五样，缺一不可：
  1. 结果是“不小于给定值的最小二次幂”（65 -> 128；采样到的
     64/65/127 都给 64 是向下取整的错误）；
  2. 给定一得到一；
  3. 给定二的幂时得到它本身（64 -> 64）；
  4. 给定零得到一；
  5. 性能预算由 bench/bench_next_pow2.py 与 C 基准单独闸门
     （单次 <= 1 ns，一千万次 <= 10 ms），本文件只做行为契约。
另加全量/随机对拍、超大整数兜底、类型校验与批量对拍。
"""
import os
import random
import sys
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4  # noqa: E402


def ceil_ref(x):
    """独立参考：Python 位长口径（与 C 的 clz 实现不同源）。"""
    if x < 0:
        raise ValueError("ref only for nonnegative")
    if x == 0:
        return 1
    return 1 << (x - 1).bit_length()


def main():
    # 题目点名的采样回归：错误实现把 64/65/127 都给成 64。
    assert perf4.next_pow2(64) == 64, perf4.next_pow2(64)
    assert perf4.next_pow2(65) == 128, perf4.next_pow2(65)
    assert perf4.next_pow2(127) == 128, perf4.next_pow2(127)
    assert perf4.next_pow2(100) == 128
    print("ok  reported cases       64->%d 65->%d 127->%d 100->%d"
          % (perf4.next_pow2(64), perf4.next_pow2(65),
             perf4.next_pow2(127), perf4.next_pow2(100)))

    # 契约 4/2：零与一（ceil 口径下零 -> 1，与 floor 变体的零->0 不同）。
    assert perf4.next_pow2(0) == 1
    assert perf4.next_pow2(1) == 1
    print("ok  zero -> 1, one -> 1")

    # 契约 3：2^0 .. 2^62 每个二次幂返回自身（走 C int64 入口）。
    for b in range(63):
        x = 1 << b
        got = perf4.next_pow2(x)
        assert got == x, "pow2 identity failed at 2^%d: got %d" % (b, got)
    # u32 域顶端 2^31 与完整 u32 域的溢出档（经 i64 宽入口得到 2^32）。
    assert perf4.next_pow2(1 << 31) == 1 << 31
    assert perf4.next_pow2(0xFFFFFFFF) == 1 << 32
    print("ok  every power of two 2^0 .. 2^62 returns itself; 2^31/2^32 edge ok")

    # 契约 1：0..200000 全量 + 确定性随机 + 边界，等于独立参考且满足最小性。
    for x in range(0, 200001):
        got = perf4.next_pow2(x)
        want = ceil_ref(x)
        assert got == want, "next_pow2(%d)=%d want %d" % (x, got, want)
        assert got is not None and (got == 1 or (got & (got - 1)) == 0)
        if x >= 2:
            assert got >= x and (got >> 1) < x, "not minimal at x=%d got=%d" % (x, got)
    rng = random.Random(20261212)
    edge = [0, 1, 2, 3, 63, 64, 65, 127, 128, 129, 1000,
            0x7FFFFFFF, 0x80000000, 0x80000001, 0xFFFFFFFF,
            2**63 - 1, 2**63, 2**100, 10**18, 10**30]
    vals = edge + [rng.randrange(0, 1 << 64) for _ in range(200000)]
    vals += [rng.randrange(0, 1 << 200) for _ in range(2000)]  # 超 int64 走 Python 兜底
    for x in vals:
        got = perf4.next_pow2(x)
        want = ceil_ref(x)
        assert got == want, "x=%d got=%d want=%d" % (x, got, want)
    print("ok  ceil + reference     200000 sweep + %d random/edge values" % len(vals))

    # 类型校验：浮点/字符串/None 不是合法整数输入。
    for bad in (65.0, 65.5, "65", None, [65]):
        try:
            perf4.next_pow2(bad)
        except TypeError:
            pass
        else:
            raise AssertionError("非 int 输入 %r 应当抛 TypeError" % type(bad).__name__)
    # 负数不在题目域内：包装层直接拒绝（避免无符号 ABI 回绕）。
    for x in (-1, -65, -127, -(2**63), -10**30):
        try:
            perf4.next_pow2(x)
        except ValueError:
            pass
        else:
            raise AssertionError("负数 %r 应当抛 ValueError" % x)
    print("ok  type validation + negative rejection")

    # 裸 u32 标量绑定：题目签名 p4_next_pow2(unsigned) 的直接 ABI 口径。
    assert perf4.next_pow2_u32(0) == 1
    assert perf4.next_pow2_u32(1) == 1
    assert perf4.next_pow2_u32(64) == 64
    assert perf4.next_pow2_u32(65) == 128
    assert perf4.next_pow2_u32(127) == 128
    assert perf4.next_pow2_u32(0x80000000) == 0x80000000
    for bad in (-1, 0x100000000):
        try:
            perf4.next_pow2_u32(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("next_pow2_u32(%r) 应当拒绝" % bad)
    print("ok  next_pow2_u32 binding + range guard")

    # 批量：array('I') 与逐元素参考一致，边界齐全（u32 可表示域）。
    batch_in = array("I", [0, 1, 2, 3, 63, 64, 65, 127, 128, 129,
                           0x7FFFFFFF, 0x80000000])
    batch_in += array("I", (1 << b for b in range(32)))
    batch_in += array("I", (rng.randrange(0, 0x80000001) for _ in range(50000)))
    out = perf4.next_pow2_batch(batch_in)
    assert len(out) == len(batch_in)
    for i, (x, got) in enumerate(zip(batch_in, out)):
        assert got == ceil_ref(x), "batch[%d] x=%d got=%d want=%d" % (i, x, got, ceil_ref(x))
    print("ok  next_pow2_batch      n=%d matches scalar reference" % len(batch_in))

    # 预分配输出缓冲复用 + 返回同一对象。
    a1 = array("I", (rng.randrange(0, 1 << 24) for _ in range(4096)))
    a2 = array("I", (rng.randrange(0, 1 << 24) for _ in range(4096)))
    buf = array("I", [0]) * 4096
    r1 = perf4.next_pow2_batch(a1, buf)
    assert r1 is buf and all(o == ceil_ref(x) for o, x in zip(r1, a1))
    r2 = perf4.next_pow2_batch(a2, buf)
    assert r2 is buf and all(o == ceil_ref(x) for o, x in zip(r2, a2))
    print("ok  output-buffer reuse n=4096 x2")

    # 空数组与长度/类型校验。
    assert len(perf4.next_pow2_batch(array("I"))) == 0
    try:
        perf4.next_pow2_batch([1, 2, 3])
        raise AssertionError("非 array('I') 必须被拒绝")
    except TypeError:
        pass
    try:
        perf4.next_pow2_batch(array("I", [1, 2]), array("I", [0]))
        raise AssertionError("输出长度不符必须报错")
    except ValueError:
        pass
    print("ok  empty batch + validation")

    print("\n全部 Python 契约测试通过（库：%s）" % perf4._LIB_PATH)


if __name__ == "__main__":
    main()
