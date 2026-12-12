# -*- coding: utf-8 -*-
"""p4_bitmap_pext 验收：五条要求 + 随机对拍 + 性能。"""
import os
import random
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4


def ref_pext(data: bytes, mask: bytes, nbits: int):
    """朴素参照：逐位抽取，保持先后。"""
    picked = []
    for i in range(nbits):
        if mask[i >> 3] & (1 << (i & 7)):
            picked.append(1 if (data[i >> 3] & (1 << (i & 7))) else 0)
    out = bytearray(len(mask))
    for k, v in enumerate(picked):
        out[k >> 3] |= v << (k & 7)
    return bytes(out), len(picked)


def popcount_bytes(b):
    return sum(bin(x).count("1") for x in b)


def check(name, cond):
    print(("  PASS " if cond else "  FAIL ") + name)
    if not cond:
        check.failed += 1
check.failed = 0


def main():
    rng = random.Random(20261212)

    # ---------- 1. 顺序：单位、三位、随机对拍 ----------
    print("== 顺序 / 正确性 ==")
    # 单位为 1：掩码只有第 j 位
    single_ok = True
    for nbits in (1, 7, 8, 9, 31, 32, 33, 63, 64, 65, 100):
        for j in range(nbits):
            nbyte = (nbits + 7) // 8
            mask = bytearray(nbyte)
            mask[j >> 3] |= 1 << (j & 7)
            data = bytearray(mask)  # 数据位与掩码重合 -> 抽出 1
            out, ones = perf4.bitmap_pext(bytes(data), bytes(mask), nbits)
            if ones != 1 or out[0] != 1 or any(out[1:]):
                single_ok = False
    check("仅一位为 1 -> 压完只有 bit0 为 1", single_ok)

    # 三位为 1：数据位取不同 0/1 组合，检查顺序与取值都保留
    three_ok = True
    for nbits in (10, 33, 64, 65, 127, 128, 129):
        positions = [0, nbits // 2, nbits - 1]
        for pat in range(8):
            nbyte = (nbits + 7) // 8
            mask = bytearray(nbyte)
            data = bytearray(nbyte)
            for p in positions:
                mask[p >> 3] |= 1 << (p & 7)
            for t, p in enumerate(positions):
                if pat & (1 << t):
                    data[p >> 3] |= 1 << (p & 7)
            out, ones = perf4.bitmap_pext(bytes(data), bytes(mask), nbits)
            expect = bytes([pat & 0xFF]) + b"\x00" * (nbyte - 1)
            if ones != 3 or out != expect:
                three_ok = False
    check("三位为 1 -> 顺序与取值保持（含三 1/三 0 全组合）", three_ok)

    # 随机对拍：覆盖各种长度（含非 8/64 倍数）与密度
    diff_ok = True
    for trial in range(400):
        nbits = rng.randint(1, 2000)
        nbyte = (nbits + 7) // 8
        density = rng.choice((0.0, 0.05, 0.5, 0.95, 1.0))
        mask = bytearray(rng.randrange(256) for _ in range(nbyte))
        data = bytearray(rng.randrange(256) for _ in range(nbyte))
        if density == 0.0:
            mask = bytearray(nbyte)
        elif density == 1.0:
            mask = bytearray(b"\xff" * nbyte)
        if nbits & 7:  # 尾字节有效位之外必须为 0
            mask[-1] &= (1 << (nbits & 7)) - 1
            data[-1] &= (1 << (nbits & 7)) - 1
        out, ones = perf4.bitmap_pext(bytes(data), bytes(mask), nbits)
        exp_out, exp_ones = ref_pext(bytes(data), bytes(mask), nbits)
        if out != exp_out or ones != exp_ones:
            diff_ok = False
            print("   mismatch nbits=%d trial=%d" % (nbits, trial))
            break
    check("400 组随机输入与朴素参照完全一致", diff_ok)

    # ---------- 2. 个数守恒 ----------
    # 返回值/输出位数 == 掩码为 1 的个数；输出中实际为 1 的个数 == popcount(data & mask)
    print("== 个数守恒 ==")
    count_ok = True
    for _ in range(50):
        nbits = rng.randint(1, 3000)
        nbyte = (nbits + 7) // 8
        mask = bytearray(rng.randrange(256) for _ in range(nbyte))
        data = bytearray(rng.randrange(256) for _ in range(nbyte))
        if nbits & 7:
            mask[-1] &= (1 << (nbits & 7)) - 1
            data[-1] &= (1 << (nbits & 7)) - 1
        picked = bytes(d & m for d, m in zip(data, mask))
        out, ones = perf4.bitmap_pext(bytes(data), bytes(mask), nbits)
        mask_ones = popcount_bytes(mask)
        picked_ones = popcount_bytes(picked)
        if (ones != mask_ones
                or popcount_bytes(out) != picked_ones
                or len(out) != nbyte):
            count_ok = False
    check("压完位数 == 掩码为 1 的个数；输出 1 的个数 == popcount(data&mask)", count_ok)

    # ---------- 3. 全零 -> 空 ----------
    print("== 边界 ==")
    # 数据全零：掩码任意 -> 输出全零、ones 等于掩码 popcount
    zok = True
    for nbits in (1, 64, 1000):
        nbyte = (nbits + 7) // 8
        mask = bytearray([0xA5]) * nbyte
        if nbits & 7:
            mask[-1] &= (1 << (nbits & 7)) - 1
        out, ones = perf4.bitmap_pext(b"\x00" * nbyte, bytes(mask), nbits)
        if ones != popcount_bytes(mask) or out != b"\x00" * nbyte:
            zok = False
    check("数据全零（掩码非零）-> 压完为空、个数仍守恒", zok)
    # 一亿位全零
    nbyte = 100_000_000 // 8
    out, ones = perf4.bitmap_pext(b"\x00" * nbyte, b"\xff" * nbyte, 100_000_000)
    check("一亿位全零数据 -> 压完为空", ones == 100_000_000 and out == b"\x00" * nbyte)
    # 掩码全零（真正的“全为零”）
    out, ones = perf4.bitmap_pext(b"\xff" * 100, b"\x00" * 100, 800)
    check("掩码全零 -> 压完为空", ones == 0 and out == b"\x00" * 100)
    # nbits=0
    out, ones = perf4.bitmap_pext(b"", b"", 0)
    check("nbits=0 -> 空、返回 0", ones == 0 and out == b"")

    # ---------- 4. 全置一 -> 等于原来 ----------
    same_ok = True
    for nbits in (8, 33, 64, 65, 777, 4096):
        nbyte = (nbits + 7) // 8
        full = bytearray(b"\xff" * nbyte)
        if nbits & 7:
            full[-1] = (1 << (nbits & 7)) - 1
        data = bytearray(rng.randrange(256) for _ in range(nbyte))
        if nbits & 7:
            data[-1] &= full[-1]
        out, ones = perf4.bitmap_pext(bytes(data), bytes(full), nbits)
        if out != bytes(data) or ones != nbits:
            same_ok = False
    check("掩码全置一 -> 压完等于原来、个数==nbits", same_ok)

    # ---------- 5. in-place ----------
    import ctypes
    ip_ok = True
    for _ in range(100):
        nbits = rng.randint(1, 2000)
        nbyte = (nbits + 7) // 8
        mask = bytes(rng.randrange(256) for _ in range(nbyte))
        data = bytearray(rng.randrange(256) for _ in range(nbyte))
        exp_out, exp_ones = ref_pext(bytes(data), mask, nbits)
        carr = (ctypes.c_ubyte * nbyte).from_buffer(data)
        ones = perf4._LIB.p4_bitmap_pext(bytes(data), mask, carr, nbits)
        if bytes(data) != exp_out or ones != exp_ones:
            ip_ok = False
    check("in-place（out==data）结果一致", ip_ok)

    # ---------- 6. 性能 ----------
    import ctypes
    print("== 性能 ==")
    for nbits, limit_ms in ((100_000_000, 19.0), (200_000_000, 38.0)):
        nbyte = nbits // 8
        data = os.urandom(nbyte)
        mask = os.urandom(nbyte)
        out_buf = ctypes.create_string_buffer(nbyte)  # 预分配，计时不含分配
        fn = perf4._LIB.p4_bitmap_pext
        fn(data, mask, out_buf, nbits)               # 预热
        t0 = time.perf_counter()
        ones = fn(data, mask, out_buf, nbits)
        dt = (time.perf_counter() - t0) * 1e3
        out = out_buf.raw
        mask_pc = popcount_bytes(mask)
        picked_pc = popcount_bytes(bytes(d & m for d, m in zip(data, mask)))
        ok = ones == mask_pc and popcount_bytes(out) == picked_pc
        print("  %d 位: %.2f ms (上限 %g ms), ones=%d, 正确性=%s"
              % (nbits, dt, limit_ms, ones, ok))
        check("%d 位耗时 %.2f ms 在线内且结果正确 (上限 %g ms)" % (nbits, dt, limit_ms),
              dt <= limit_ms and ok)

    # 全零大位图也对（数据全零、掩码全 1）
    nbyte = 100_000_000 // 8
    out, ones = perf4.bitmap_pext(b"\x00" * nbyte, b"\xff" * nbyte, 100_000_000)
    check("一亿位全零 -> 压完为空", ones == 100_000_000 and out == b"\x00" * nbyte)

    print()
    if check.failed:
        print("有 %d 项失败" % check.failed)
        sys.exit(1)
    print("全部通过")


if __name__ == "__main__":
    main()
