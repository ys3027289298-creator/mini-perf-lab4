# -*- coding: utf-8 -*-
"""验收测试（python -I tests/test_varint_batch.py）。

覆盖七条验收：
  1. 一百万整数整批往返只过两次封送
  2. 一百万整数批量编码不超过 20ms
  3. 解回来与原始值完全一致
  4. 每个整数编出的字节不超过 10 个
  5. 编出的字节流能被同一套接口重复解回
  6. 0 与 UINT64_MAX 两个边界都对
  7. 一万 / 十万 / 一百万 / 一千万四个点全部达标
"""
import os
import sys
import time
import unittest
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4

UINT64_MAX = (1 << 64) - 1
SIZES = (10_000, 100_000, 1_000_000, 10_000_000)
ENCODE_BUDGET_MS = 20.0          # 一百万个整数编码预算
BATCH_ROUNDTRIP_MARSHALS = 2     # 编码一次 + 解码一次
TIMING_RUNS = 5                  # 计时取多次最佳，滤掉调度噪声


def make_values(n):
    """确定性数据：覆盖各数量级，并强制塞入两个边界值。"""
    a = array('Q', [0]) * n
    state = 0x123456789ABCDEF0
    for i in range(n):
        state = (state * 6364136223846793005 + 1442695040888963407) & UINT64_MAX
        a[i] = state
    a[0] = 0
    a[1] = UINT64_MAX
    a[n // 2] = 0
    a[n - 1] = UINT64_MAX
    return a


def _elapsed_ms(fn):
    t0 = time.perf_counter()
    fn()
    return (time.perf_counter() - t0) * 1e3


def best_ms(fn, runs=TIMING_RUNS):
    """多次执行取最佳：首次 malloc/缺页与调度抖动不应算进稳态性能。"""
    return min(_elapsed_ms(fn) for _ in range(runs))


def py_ref_decode(data):
    """独立的纯 Python 参考解码器，不依赖 C 实现。"""
    out = []
    v = 0
    shift = 0
    for b in data:
        v |= (b & 0x7F) << shift
        if not (b & 0x80):
            out.append(v)
            v = 0
            shift = 0
        else:
            shift += 7
    if shift:
        raise ValueError("截断流")
    return out


def same_u64(decoded, vals):
    """逐元素一致：解码默认零拷贝返回 ctypes 数组，其 == 是身份比较，按字节比对。"""
    return bytes(decoded) == vals.tobytes()


class VarintBatchTests(unittest.TestCase):

    def test_boundaries_zero_and_max(self):
        """验收 6：0 与最大 64 位整数两个边界都对。"""
        vals = array('Q', [0, UINT64_MAX])
        stream = perf4.varint_encode_batch(vals)
        # 0 -> 1 字节，UINT64_MAX -> 10 字节，共 11 字节
        self.assertEqual(len(stream), 11)
        self.assertEqual(stream[0], 0)
        back = perf4.varint_decode_batch(stream, n=2)
        self.assertTrue(same_u64(back, vals))
        # as_array 标准数组路径
        self.assertEqual(perf4.varint_decode_batch(stream, n=2, as_array=True), vals)
        # 单值接口同样核对
        self.assertEqual(perf4.varint_decode_one(perf4.varint_encode_one(0)), 0)
        self.assertEqual(perf4.varint_decode_one(perf4.varint_encode_one(UINT64_MAX)),
                         UINT64_MAX)

    def test_max_ten_bytes_each(self):
        """验收 4：每个整数编出的字节不超过 10 个（用终止字节切流逐值核对）。"""
        vals = make_values(100_000)
        stream = perf4.varint_encode_batch(vals)
        start = 0
        count = 0
        for i, b in enumerate(stream):
            if not (b & 0x80):
                self.assertLessEqual(i - start + 1, 10, "存在超过 10 字节的 varint")
                start = i + 1
                count += 1
        self.assertEqual(count, len(vals))

    def test_roundtrip_and_repeatable(self):
        """验收 3 + 5：往返完全一致，且同一字节流可被同一套接口重复解回。"""
        vals = make_values(50_000)
        stream = perf4.varint_encode_batch(vals)
        back1 = perf4.varint_decode_batch(stream)
        back2 = perf4.varint_decode_batch(stream)   # 同一字节流再解一次
        self.assertTrue(same_u64(back1, vals))
        self.assertTrue(same_u64(back2, vals))
        # 与独立参考实现对照
        self.assertEqual(array('Q', py_ref_decode(stream)), vals)
        self.assertEqual(perf4.varint_count(stream), len(vals))

    def test_corrupt_and_truncated_rejected(self):
        good = perf4.varint_encode_batch(array('Q', [1, 2, 300]))
        with self.assertRaises(ValueError):
            perf4.varint_decode_batch(good + b'\x80')      # 结尾截断
        with self.assertRaises(ValueError):
            perf4.varint_decode_batch(
                bytes([0x80] * 9 + [0x02]))               # 第 10 字节超 1 位

    def test_marshal_count_two_for_full_batch(self):
        """验收 1：一百万个整数整批只过两次封送。"""
        vals = make_values(1_000_000)
        perf4.reset_marshals()
        stream = perf4.varint_encode_batch(vals)
        back = perf4.varint_decode_batch(stream, n=len(vals))
        self.assertEqual(perf4.marshals, BATCH_ROUNDTRIP_MARSHALS)
        self.assertTrue(same_u64(back, vals))

    def test_all_four_sizes(self):
        """验收 7 + 2：四个规模点全部达标，1e6 编码 <= 20ms。"""
        for n in SIZES:
            with self.subTest(n=n):
                vals = make_values(n)

                # 预热：触发首次 malloc 与缺页，不计入稳态计时
                warm_stream = perf4.varint_encode_batch(vals)
                perf4.varint_decode_batch(warm_stream, n=n)

                # 稳态计时取多次最佳
                enc_ms = best_ms(lambda: perf4.varint_encode_batch(vals))
                stream = perf4.varint_encode_batch(vals)
                dec_ms = best_ms(lambda: perf4.varint_decode_batch(stream, n=n))

                # 一次干净往返做正确性与封送验收（先快照，下面 varint_count 也会计数）
                perf4.reset_marshals()
                stream = perf4.varint_encode_batch(vals)
                back = perf4.varint_decode_batch(stream, n=n)
                m = perf4.marshals
                self.assertEqual(m, BATCH_ROUNDTRIP_MARSHALS)
                self.assertTrue(same_u64(back, vals))
                self.assertLessEqual(len(stream), n * 10)
                self.assertEqual(perf4.varint_count(stream), n)

                print(f"\n  n={n:>9,}  编码 {enc_ms:8.2f} ms  "
                      f"解码 {dec_ms:8.2f} ms  字节 {len(stream):,} "
                      f"({len(stream)/n:.2f} B/值)  封送 {m}")
                if n == 1_000_000:
                    self.assertLessEqual(
                        enc_ms, ENCODE_BUDGET_MS,
                        f"1e6 编码 {enc_ms:.2f}ms 超过 {ENCODE_BUDGET_MS}ms 预算")

    def test_slow_path_is_one_marshal_per_int(self):
        """对照：逐条单值接口，N 个整数就是 N 次封送（慢路径复现）。"""
        n = 10_000
        vals = make_values(n)
        perf4.reset_marshals()
        for v in vals:
            b = perf4.varint_encode_one(v)
            perf4.varint_decode_one(b)
        self.assertEqual(perf4.marshals, 2 * n)


if __name__ == "__main__":
    unittest.main(verbosity=2)
