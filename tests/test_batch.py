# -*- coding: utf-8 -*-
"""perf5 批量 popcount 的 Python 侧契约与正确性测试。

运行：python3 tests/test_batch.py   （或 make test-py）
大规模四档（1万..1000万）的阈值验收在 bench/bench_popcount.py，
C 侧逐词比对在 tests/test_popcount_batch.c。
"""
import array
import json
import os
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PY = os.path.join(_HERE, "..", "python")
sys.path.insert(0, _PY)

import perf4  # noqa: E402
import benchdb  # noqa: E402

MASK = 0xFFFFFFFF


def bitwise_popcount(x):
    """任务书要求的逐位判断口径（32 位，负数先取补码表示）。"""
    x &= MASK
    c = 0
    for i in range(32):
        c += (x >> i) & 1
    return c


BOUNDARIES = [
    0, 1, 2, 3, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFE, 0xFFFFFFFF,
    0x55555555, 0xAAAAAAAA, 0x0F0F0F0F, 0xF0F0F0F0, 0x0000FFFF, 0xFFFF0000,
]
NEGATIVES = [-1, -2, -3, -4, -128, -255, -256, -65536,
             -1000000000, -2147483647, -2147483648]


class TestPopcountContract(unittest.TestCase):
    def test_kernel_name(self):
        self.assertIn(perf4.popcount_kernel(), ("popcnt", "swar"))
        # 本机（Ryzen + 新 gcc）应走到硬件指令
        self.assertEqual(perf4.popcount_kernel(), "popcnt")

    def test_single_fast_matches_bitwise(self):
        for x in BOUNDARIES + NEGATIVES:
            self.assertEqual(perf4.popcount_fast(x), bitwise_popcount(x),
                             msg="single fast mismatch for %r" % x)
        for b in range(32):
            self.assertEqual(perf4.popcount_fast(1 << b), 1)
            self.assertEqual(perf4.popcount_fast(~(1 << b)), 31)

    def test_boundaries_zero_and_all_ones(self):
        total, counts = perf4.popcount_batch([0, 0xFFFFFFFF])
        self.assertEqual(list(counts), [0, 32])
        self.assertEqual(total, 32)

    def test_negatives_use_32bit_twos_complement(self):
        total, counts = perf4.popcount_batch(NEGATIVES)
        expect = [bitwise_popcount(x) for x in NEGATIVES]
        self.assertEqual(list(counts), expect)
        self.assertEqual(total, sum(expect))
        # 关键补码形态
        self.assertEqual(counts[NEGATIVES.index(-1)], 32)
        self.assertEqual(counts[NEGATIVES.index(-2147483648)], 1)
        self.assertEqual(counts[NEGATIVES.index(-2)], 31)

    def test_batch_return_contract(self):
        data = [0, 1, 2, 3, 0xFFFFFFFF, 0x80000000]
        total, counts = perf4.popcount_batch(data)
        self.assertIsInstance(counts, bytearray)
        self.assertEqual(len(counts), len(data))
        self.assertTrue(all(0 <= c <= 32 for c in counts))
        self.assertEqual(total, sum(bitwise_popcount(x) for x in data))
        self.assertEqual(list(counts), [bitwise_popcount(x) for x in data])

    def test_array_buffer_zero_copy_path(self):
        words = array.array("I", [x & MASK for x in BOUNDARIES])
        out = bytearray(len(words))
        total, counts = perf4.popcount_batch(words, out)
        self.assertIs(counts, out)  # 复用调用方缓冲
        self.assertEqual(list(counts), [bitwise_popcount(x) for x in BOUNDARIES])
        self.assertEqual(total, sum(bitwise_popcount(x) for x in BOUNDARIES))

    def test_bytes_le32_wire_path(self):
        raw = b"".join(int(x & MASK).to_bytes(4, "little") for x in BOUNDARIES)
        total, counts = perf4.popcount_batch(raw)
        self.assertEqual(list(counts), [bitwise_popcount(x) for x in BOUNDARIES])
        self.assertEqual(total, sum(bitwise_popcount(x) for x in BOUNDARIES))

    def test_empty_batch(self):
        total, counts = perf4.popcount_batch([])
        self.assertEqual((total, len(counts)), (0, 0))
        total, counts = perf4.popcount_batch(array.array("I"))
        self.assertEqual((total, len(counts)), (0, 0))

    def test_determinism(self):
        import random
        rng = random.Random(42)
        data = [rng.getrandbits(32) for _ in range(5000)]
        _, c1 = perf4.popcount_batch(data)
        _, c2 = perf4.popcount_batch(data)
        self.assertEqual(bytes(c1), bytes(c2))

    def test_marshal_exactly_two_crossings_one_c_call(self):
        """整批：_marshal_in 一次、_marshal_out 一次、底层 C 入口一次。"""
        stat = {"in": 0, "out": 0, "c": 0}
        oi, oo, oc = perf4._marshal_in, perf4._marshal_out, perf4._batch_call

        def cin(v):
            stat["in"] += 1
            return oi(v)

        def cout(v):
            stat["out"] += 1
            return oo(v)

        def ccall(*a, **k):
            stat["c"] += 1
            return oc(*a, **k)

        perf4._marshal_in = cin
        perf4._marshal_out = cout
        perf4._batch_call = ccall
        try:
            perf4.popcount_batch([1, 2, 3, -1, 0xFFFFFFFF])
        finally:
            perf4._marshal_in = oi
            perf4._marshal_out = oo
            perf4._batch_call = oc
        self.assertEqual(stat, {"in": 1, "out": 1, "c": 1})

    def test_medium_scale_matches_oracles(self):
        """10 万混合词：全量对 int.bit_count，抽样对逐位循环。"""
        import random
        rng = random.Random(20261210)
        n = 100_000
        words = array.array("I", (rng.getrandbits(32) for _ in range(n)))
        for i, v in enumerate(BOUNDARIES):
            words[i] = v
        words[n - 1] = 0xFFFFFFFF
        _, counts = perf4.popcount_batch(words)
        for i, w in enumerate(words):
            self.assertEqual(counts[i], w.bit_count(), msg="bit_count mismatch at %d" % i)
        step = max(1, n // 5000)
        for i in range(0, n, step):
            self.assertEqual(counts[i], bitwise_popcount(words[i]),
                             msg="bitwise mismatch at %d" % i)

    def test_hex_codec_binding(self):
        raw = bytes([0x00, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0xFF, 0xFF])
        self.assertEqual(perf4.hex_decode(raw.hex()), raw)
        with self.assertRaises(ValueError):
            perf4.hex_decode("abc")  # 奇数长度


class TestBenchDB(unittest.TestCase):
    def test_insert_and_latest(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bench.db")
            conn = benchdb.connect(path)
            benchdb.insert_run(conn, algo="popcount", source="bench", pattern="mixed",
                               n=1000, total_bits=16000, correct=1, ok=1)
            benchdb.insert_run(conn, algo="popcount", source="bench", pattern="mixed",
                               n=1000, total_bits=16001, correct=1, ok=1)
            pts = benchdb.latest_bench_points(conn)
            self.assertEqual(len(pts), 1)
            self.assertEqual(pts[0]["total_bits"], 16001)
            self.assertEqual(len(benchdb.recent(conn, limit=10)), 2)
            # pattern=None 时不过滤 pattern，通用取数仍可用
            self.assertEqual(len(benchdb.latest_bench_points(conn, pattern=None)), 1)
            conn.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
