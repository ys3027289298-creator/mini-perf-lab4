# -*- coding: utf-8 -*-
"""floor_pow2 五项契约的 Python/ctypes 测试。以 python3 -I 运行。

五条缺一不可：
  1. 结果不大于给定值；
  2. 给定二的幂时得到它本身；
  3. 给定零得到零；
  4. 给定一得到一；
  5. 给定负数时返回失败（这里表现为 ValueError）。
另加 63->32 的回归、大整数兜底、批量对拍与入参校验。
"""
import os
import random
import sys
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4  # noqa: E402


def floor_ref(x):
    """独立参考：Python 位长口径（与 C 的 clz 实现不同源）。"""
    if x < 0:
        raise ValueError("ref only for nonnegative")
    if x == 0:
        return 0
    return 1 << (x.bit_length() - 1)


def must_fail_negative(x):
    try:
        perf4.floor_pow2(x)
    except ValueError:
        return True
    raise AssertionError("负数 %r 必须返回失败（ValueError），实际未抛错" % x)


def main():
    # 题目点名的采样回归：旧的向上取整路径给 64，正确答案是 32。
    assert perf4.floor_pow2(63) == 32, perf4.floor_pow2(63)
    assert perf4.floor_pow2(64) == 64
    print("ok  reported cases        63->%d 64->%d"
          % (perf4.floor_pow2(63), perf4.floor_pow2(64)))

    # 契约 3/4：零与一。
    assert perf4.floor_pow2(0) == 0
    assert perf4.floor_pow2(1) == 1
    print("ok  zero -> 0, one -> 1")

    # 契约 2：0..62 位的每个二次幂返回自身（含 int64 域顶端 2^62）。
    for b in range(63):
        x = 1 << b
        got = perf4.floor_pow2(x)
        assert got == x, "pow2 identity failed at 2^%d: got %d" % (b, got)
    print("ok  every power of two 2^0 .. 2^62 returns itself")

    # 契约 1：0..200000 全量 + 确定性随机 + 边界，结果必须 <= x 且等于参考。
    for x in range(0, 200001):
        got = perf4.floor_pow2(x)
        assert got <= x, "floor(%d)=%d exceeds input" % (x, got)
        assert got == floor_ref(x), "floor(%d)=%d want %d" % (x, got, floor_ref(x))
    rng = random.Random(20261212)
    edge = [0, 1, 2, 3, 63, 64, 65, 127, 128, 0x7FFFFFFF, 0x80000000,
            0xFFFFFFFF, 2**63 - 1, 2**63, 2**100, 10**18, 10**30]
    vals = edge + [rng.randrange(0, 1 << 64) for _ in range(200000)]
    vals += [rng.randrange(0, 1 << 200) for _ in range(2000)]  # 超 int64 走 Python 兜底
    for x in vals:
        got = perf4.floor_pow2(x)
        want = floor_ref(x)
        assert got == want and got <= x, "x=%d got=%d want=%d" % (x, got, want)
    print("ok  order/le + reference   200000 sweep + %d random/edge values" % len(vals))

    # 契约 5：负数各档（含题目说的“那几档”与 int64 最小值）一律失败，
    # 不允许像无符号 ABI 回绕那样产出与输入无关的 2^31。
    for x in (-1, -2, -3, -63, -64, -100, -2**31, -(2**63), -10**30):
        must_fail_negative(x)
    print("ok  negative inputs fail   -1 .. -2^63 .. -1e30 all raise ValueError")

    # 类型校验：浮点/字符串/None 不是合法的整数配置值。
    for bad in (63.0, 63.5, "63", None, [63]):
        try:
            perf4.floor_pow2(bad)
        except TypeError:
            pass
        else:
            raise AssertionError("非 int 输入 %r 应当抛 TypeError" % type(bad).__name__)
    print("ok  type validation")

    # 裸 u32 标量绑定与校验：非负 32 位域正确，负数/越界拒绝（防止 ABI 回绕复活）。
    assert perf4.bit_floor(63) == 32
    assert perf4.bit_floor(64) == 64
    assert perf4.bit_floor(0xFFFFFFFF) == 0x80000000
    for bad in (-1, 0x100000000):
        try:
            perf4.bit_floor(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("bit_floor(%r) 应当拒绝" % bad)
    print("ok  bit_floor u32 binding + range guard")

    # 批量：array('I') 与逐元素参考一致，边界齐全。
    batch_in = array("I", [0, 1, 2, 3, 63, 64, 65, 127, 128,
                           0x7FFFFFFF, 0x80000000, 0xFFFFFFFF])
    batch_in += array("I", (1 << b for b in range(32)))
    batch_in += array("I", (rng.randrange(0, 1 << 32) for _ in range(50000)))
    out = perf4.floor_pow2_batch(batch_in)
    assert len(out) == len(batch_in)
    for i, (x, got) in enumerate(zip(batch_in, out)):
        assert got == floor_ref(x), "batch[%d] x=%d got=%d want=%d" % (i, x, got, floor_ref(x))
    print("ok  floor_pow2_batch      n=%d matches scalar reference" % len(batch_in))

    # 预分配输出缓冲复用 + 返回同一对象。
    a1 = array("I", (rng.randrange(0, 1 << 32) for _ in range(4096)))
    a2 = array("I", (rng.randrange(0, 1 << 32) for _ in range(4096)))
    buf = array("I", [0]) * 4096
    r1 = perf4.floor_pow2_batch(a1, buf)
    assert r1 is buf and all(o == floor_ref(x) for o, x in zip(r1, a1))
    r2 = perf4.floor_pow2_batch(a2, buf)
    assert r2 is buf and all(o == floor_ref(x) for o, x in zip(r2, a2))
    print("ok  output-buffer reuse   n=4096 x2")

    # 空数组与长度/类型校验。
    assert len(perf4.floor_pow2_batch(array("I"))) == 0
    try:
        perf4.floor_pow2_batch([1, 2, 3])
        raise AssertionError("非 array('I') 必须被拒绝")
    except TypeError:
        pass
    try:
        perf4.floor_pow2_batch(array("I", [1, 2]), array("I", [0]))
        raise AssertionError("输出长度不符必须报错")
    except ValueError:
        pass
    print("ok  empty batch + validation")

    print("\n全部 Python 契约测试通过（库：%s）" % perf4._LIB_PATH)


if __name__ == "__main__":
    main()
