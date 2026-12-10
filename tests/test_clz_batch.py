# -*- coding: utf-8 -*-
"""clz_batch 正确性：对拍逐位参考实现。以 python3 -I 运行。"""
import os
import random
import sys
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4


def clz_ref(x):
    """逐位判断的参考实现：从最高位往下找第一个 1；0 返回 32。"""
    if x == 0:
        return 32
    c = 0
    for i in range(31, -1, -1):
        if x & (1 << i):
            break
        c += 1
    return c


def check(a, label):
    out = perf4.clz_batch(a)
    assert len(out) == len(a), "长度不一致: %s" % label
    for i, (x, got) in enumerate(zip(a, out)):
        want = clz_ref(x)
        assert got == want, "%s[%d] x=%#010x got=%d want=%d" % (label, i, x, got, want)
    print("ok  %-22s n=%d" % (label, len(a)))


def main():
    # 1) 边界：0、1、最高位为单一 1、全 1
    boundary = array("I", [0, 1, 0x80000000, 0xFFFFFFFF])
    check(boundary, "boundary")
    assert perf4.clz_batch(array("I", [0]))[0] == 32
    assert perf4.clz_batch(array("I", [1]))[0] == 31
    assert perf4.clz_batch(array("I", [0x80000000]))[0] == 0

    # 2) 每一个单 1 位：期望 31-b
    single_bits = array("I", (1 << b for b in range(32)))
    check(single_bits, "single-bit positions")

    # 3) 确定性随机大样本（含零、含各种位宽）
    rng = random.Random(20261211)
    vals = [0] * 256
    vals += [rng.randrange(0, 1 << 32) for _ in range(200_000)]
    vals += [1 << rng.randrange(0, 32) for _ in range(1024)]
    check(array("I", vals), "deterministic random")

    # 4) 预分配输出缓冲复用：连续两批结果都必须正确
    a1 = array("I", (rng.randrange(0, 1 << 32) for _ in range(4096)))
    a2 = array("I", (rng.randrange(0, 1 << 32) for _ in range(4096)))
    out = array("I", [0]) * 4096
    r1 = perf4.clz_batch(a1, out)
    assert r1 is out and all(o == clz_ref(x) for o, x in zip(r1, a1))
    r2 = perf4.clz_batch(a2, out)
    assert r2 is out and all(o == clz_ref(x) for o, x in zip(r2, a2))
    print("ok  output-buffer reuse     n=4096 x2")

    # 5) 空数组不调用 C、不报错
    assert len(perf4.clz_batch(array("I"))) == 0
    print("ok  empty array             n=0")

    # 6) 入参类型与长度校验
    for bad in ([1, 2, 3], array("i", [1, 2])):
        try:
            perf4.clz_batch(bad)
            raise AssertionError("非法入参应当被拒绝: %r" % type(bad))
        except TypeError:
            pass
    try:
        perf4.clz_batch(array("I", [1, 2]), array("I", [0]))
        raise AssertionError("长度不符应当报错")
    except ValueError:
        pass
    print("ok  input validation")

    print("\n全部 Python 测试通过（库：%s）" % perf4._LIB_PATH)


if __name__ == "__main__":
    main()
