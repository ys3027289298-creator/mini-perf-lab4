# -*- coding: utf-8 -*-
"""p4_short_hash32 的 Python 独立 oracle 对拍与批量契约测试。

以 `python3 -I tests/test_hash_batch_py.py` 运行；全部断言通过退出 0。
不依赖 numpy；中等语料 5 万条全量逐串对账（完整一亿档在 bench/accept_hash.py）。
"""
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))
import perf4  # noqa: E402

MASK = 0xFFFFFFFF
SEED = perf4.HASH_SEED
BAND = perf4.HASH_BAND
checks = 0
failures = 0


def check(cond, msg):
    global checks, failures
    checks += 1
    if not cond:
        failures += 1
        print("  [FAIL] %s" % msg)


def fmix32(h):
    h &= MASK
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & MASK
    h ^= h >> 13
    h = (h * 0xC2B2AE35) & MASK
    h ^= h >> 16
    return h & MASK


def oracle(b, seed=SEED):
    """C p4_short_hash32 规格的逐行 Python 参考（uint32 回绕）。"""
    code = 0
    for c in b:
        if 48 <= c <= 57:
            d = c - 48
        elif 65 <= c <= 90:
            d = c - 65 + 10
        elif 97 <= c <= 122:
            d = c - 97 + 36
        else:
            d = c
        code = (code * 62 + d) & MASK
    key = (code + (len(b) & MASK) * BAND) & MASK
    return fmix32(key ^ (seed & MASK))


def main():
    print("== test_hash_batch_py ==")
    print("lib =", perf4._LIB_PATH)
    print("default workers =", perf4.hash_default_workers())

    # 1) 固定向量（与 C 测试一致）
    vectors = {
        b"": 0x93ED0281,
        b"0": 0x7B9F0FC1,
        b"a": 0xDEBB84E8,
        b"z": 0xFE6669D3,
        b"A": 0xC542FAE2,
        b"hello": 0xFC18F993,
        b"abcdefghij": 0xED42D43F,
    }
    for s, want in vectors.items():
        got = perf4.short_hash32(s)
        check(got == want, "向量 %r: got 0x%08X want 0x%08X" % (s, got, want))
        check(got == oracle(s), "oracle 一致 %r" % s)

    # 2) 边界与全字节/长度扫描
    edge = [b"", b"\x00", b"\x00\x00", b"\xff", b"\xfe", b" ", b"\n",
            b"0", b"9", b"A", b"Z", b"a", b"z", b"1234567890",
            bytes(range(256)), "中文短串".encode("utf-8"),
            "中文短串中文短串".encode("utf-8")]
    for L in range(0, 201):
        edge.append(b"k" * L)
        edge.append((b"Ab3_" * ((L // 4) + 1))[:L])
    rng = random.Random(20261212)
    for _ in range(3000):
        L = rng.randrange(0, 120)
        edge.append(bytes(rng.randrange(256) for _ in range(L)))
    for s in edge:
        got = perf4.short_hash32(s)
        want = oracle(s)
        check(got == want, "ctypes==oracle len=%d head=%r" % (len(s), s[:8]))

    # 3) 题面判据 3/4：空串有非零值，62 个单字符都与空串不同且彼此不同
    h0 = perf4.short_hash32(b"")
    check(h0 != 0, "空串哈希非零: 0x%08X" % h0)
    one = [perf4.short_hash32(bytes([ch])) for ch in
           b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"]
    check(len(set(one)) == 62, "62 个单字符串哈希两两不同")
    check(all(h != h0 for h in one), "所有长度 1 串 != 空串")
    check(perf4.short_hash32(b"a") != h0, "h(\"a\") != h(\"\")")
    check(perf4.short_hash32(b"a") == perf4.short_hash32(b"a"), "同串两次相同")

    # 4) 中等语料端到端：构造 -> 批量标量/MT -> 全量 oracle 对账 -> 唯一性
    n = 50_000
    data, off, total = perf4.hash_corpus_build(n)
    check(total == perf4.hash_corpus_size(n), "corpus size 自洽")
    check(off[0] == 0 and off[1] == 0 and off[n] == total, "off 边界（含空串）")
    check(bytes(data[off[37]:off[38]]) == b"a", "语料[37] == a")
    check(bytes(data[off[1]:off[2]]) == b"0", "语料[1] == 0")
    last_j = n - 2
    last = bytes(data[off[n - 1]:off[n]])
    check(oracle(last) == oracle(int_to_b62(last_j).encode()), "末条是 j=n-2 的 base62")

    out1 = perf4.hash_batch(data, off, n, seed=SEED, workers=1)
    out4 = perf4.hash_batch(data, off, n, seed=SEED, workers=4)
    check(perf4.u32_array_equal(out1, out4, n), "MT(4) 与标量结果一致")

    bad = 0
    for i in range(n):
        s = bytes(data[off[i]:off[i + 1]])
        if out1[i] != oracle(s):
            bad += 1
            if bad <= 3:
                print("    mismatch i=%d s=%r c=0x%08x py=0x%08x"
                      % (i, s[:12], out1[i], oracle(s)))
    check(bad == 0, "50000 条批量结果与 Python oracle 全量一致（bad=%d）" % bad)

    rc, distinct, dup = perf4.hash_unique_scan(out1, n)
    check(rc == 0 and distinct == n, "50000 条全唯一（distinct=%d dup=0x%08X rc=%d）"
          % (distinct, dup, rc))

    out2 = perf4.hash_batch(data, off, n, seed=SEED, workers=0)
    check(perf4.u32_array_equal(out1, out2, n), "整批重复计算逐元素相同")

    # 5) 既有通用哈希对照：空串不是"常数坍塌"，长度 0/1/100 可区分
    check(perf4.fnv1a(b"") == 2166136261, "FNV-1a 空串=偏移基值")
    check(perf4.fnv1a(b"") != perf4.fnv1a(b"a"), "FNV 空/一不同")
    m0 = perf4.murmur3_32(b"", 0)
    m1 = perf4.murmur3_32(b"a", 0)
    m100 = perf4.murmur3_32(b"k" * 100, 0)
    check(m0 != m1 and m1 != m100 and m0 != m100,
          "Murmur3 长度 0/1/100 互不相同（%08x %08x %08x）" % (m0, m1, m100))
    check(perf4.djb2(b"") == 5381 and perf4.djb2(b"a") != 5381, "djb2 基值与单字符")

    print("Python 哈希测试：%d 项断言，%d 项失败" % (checks, failures))
    if failures:
        sys.exit(1)
    print("ALL PYTHON HASH TESTS PASS")


def int_to_b62(j):
    a = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    if j == 0:
        return "0"
    out = []
    while j:
        out.append(a[j % 62])
        j //= 62
    return "".join(reversed(out))


if __name__ == "__main__":
    main()
