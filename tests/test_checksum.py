# -*- coding: utf-8 -*-
"""CRC32 校验路径的 Python 契约测试（对应任务八条判据的可回归部分）。

运行：python3 tests/test_checksum.py  或  make test-py
大规模三档阈值与堆探针在 bench/checksum_acceptance.py。
"""
import ctypes
import os
import random
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PY = os.path.join(_HERE, "..", "python")
sys.path.insert(0, _PY)

import perf4  # noqa: E402
import checksum_service as cs  # noqa: E402


def bitwise(data):
    return cs.bitwise_crc32(data)


class TestCrcContract(unittest.TestCase):
    def test_standard_vectors_and_empty(self):
        self.assertEqual(perf4.crc32(b""), 0)          # C5
        self.assertEqual(perf4.crc32_slow(b""), 0)
        self.assertEqual(bitwise(b""), 0)
        self.assertEqual(perf4.crc32(b"123456789"), 0xCBF43926)
        self.assertEqual(perf4.crc32(b"hello world"), 0x0D4A1185)

    def test_fast_matches_bitwise_all_short_lengths(self):
        rng = random.Random(42)
        for n in range(0, 200):
            for name, mk in (
                ("zero", lambda n: b"\x00" * n),
                ("ff", lambda n: b"\xff" * n),
                ("seq", lambda n: bytes((i * 37) & 0xFF for i in range(n))),
                ("rand", lambda n: bytes(rng.randrange(256) for _ in range(n))),
            ):
                data = mk(n)
                self.assertEqual(perf4.crc32(data), perf4.crc32_slow(data),
                                 msg="C fast vs C slow n=%d %s" % (n, name))
                self.assertEqual(perf4.crc32(data), bitwise(data),
                                 msg="C fast vs Python bitwise n=%d %s" % (n, name))

    def test_length_seven_edge(self):  # C8
        vectors = [b"\x00" * 7, b"\xff" * 7, b"hello w", b"checks!",
                   b"CRC32!!", bytes(range(7)), b"\x01\x02\x03\x04\x05\x06\x07"]
        rng = random.Random(7)
        vectors += [bytes(rng.randrange(256) for _ in range(7)) for _ in range(64)]
        for v in vectors:
            self.assertEqual(len(v), 7)
            self.assertEqual(perf4.crc32(v), perf4.crc32_slow(v), msg=v.hex())
            self.assertEqual(perf4.crc32(v), bitwise(v), msg=v.hex())

    def test_long_boundaries(self):
        for n in (255, 256, 257, 4095, 4096, 4097, 65536, 65537):
            data = bytes((i * 37) & 0xFF for i in range(n))
            self.assertEqual(perf4.crc32(data), perf4.crc32_slow(data), n)
            self.assertEqual(perf4.crc32(data), bitwise(data), n)

    def test_blocks_match_per_block_bitwise(self):
        rng = random.Random(99)
        for bs in (1, 7, 8, 16, 64, 4096):
            for n in (0, 1, 6, 7, 8, 9, 15, 16, 17, 100, 4095, 4096, 4097, 12000):
                data = bytes(rng.randrange(256) for _ in range(n))
                vals = perf4.crc32_blocks(data, bs)
                self.assertEqual(len(vals), (n + bs - 1) // bs if n else 0)
                for i, v in enumerate(vals):
                    seg = data[i * bs:(i + 1) * bs]
                    self.assertEqual(int(v), bitwise(seg),
                                     msg="bs=%d n=%d block=%d" % (bs, n, i))

    def test_single_batch_marshal_count_one(self):  # C1 标量
        data = bytes((i * 37) % 256 for i in range(1 << 20))
        perf4.crc32_reset_stats()
        ledger = cs.MarshalLedger()
        out = cs.checksum(data, ledger=ledger)
        batches, nbytes, bb, bv = perf4.crc32_stats()
        self.assertEqual((batches, nbytes), (1, len(data)))
        self.assertEqual(ledger.whole_calls, 1)
        self.assertEqual(out["marshal_crossings"], 2)
        self.assertEqual(out["value"], bitwise(data))

    def test_blocks_batch_marshal_count_one(self):  # C1 分块
        data = bytes((i * 37) % 256 for i in range(1 << 20))
        perf4.crc32_reset_stats()
        ledger = cs.MarshalLedger()
        out = cs.checksum_blocks(data, 4096, ledger=ledger)
        _b, _nb, block_calls, block_values = perf4.crc32_stats()
        self.assertEqual((block_calls, block_values), (1, 256))
        self.assertEqual(ledger.block_calls, 1)
        self.assertEqual(out["marshal_crossings"], 2)
        self.assertEqual(out["nblocks"], 256)

    def test_c_kernel_has_no_per_call_heap_growth(self):  # C6 进程内旁证
        class MI(ctypes.Structure):
            _fields_ = [("arena", ctypes.c_int), ("ordblks", ctypes.c_int),
                        ("smblks", ctypes.c_int), ("hblks", ctypes.c_int),
                        ("hbld", ctypes.c_int), ("usmblks", ctypes.c_int),
                        ("fsmblks", ctypes.c_int), ("uordblks", ctypes.c_int),
                        ("fordblks", ctypes.c_int), ("keepcost", ctypes.c_int)]
        libc = ctypes.CDLL(None)
        libc.mallinfo2.restype = MI
        data = b"\xab" * (1 << 20)
        perf4.crc32(data)  # 预热稳态
        h0 = libc.mallinfo2().uordblks
        for _ in range(5):
            perf4.crc32(data)
        h1 = libc.mallinfo2().uordblks
        self.assertLessEqual(abs(h1 - h0), 4096, "C 堆块用量随调用异常变化")


if __name__ == "__main__":
    unittest.main(verbosity=2)
