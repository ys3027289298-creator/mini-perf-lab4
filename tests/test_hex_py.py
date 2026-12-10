# -*- coding: utf-8 -*-
"""快速十六进制解码的 Python 侧测试：绑定、错误语义、封送次数、服务落库。"""
import gc
import os
import sys
import tempfile
import tracemalloc
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "python"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import perf4                                   # noqa: E402
import baseline                                # noqa: E402
from server.codec import HexCodecService       # noqa: E402


def hex_bytes(n, seed=1):
    raw = bytes((i * 31 + seed) & 0xFF for i in range(n))
    return raw, raw.hex().encode("ascii")


class TestFastDecode(unittest.TestCase):
    def test_roundtrip_lengths(self):
        # 覆盖 0、向量段边界（16/32 字符对应 8/16 字节）及非整除长度
        for n in [0, 1, 2, 7, 8, 15, 16, 17, 31, 32, 33, 64, 65, 1000, 4800]:
            raw, hx = hex_bytes(n, seed=n + 3)
            self.assertEqual(perf4.hex_decode_fast(hx), raw)

    def test_mixed_case(self):
        self.assertEqual(perf4.hex_decode_fast("AbCdEf"),
                         bytes([0xAB, 0xCD, 0xEF]))
        self.assertEqual(perf4.hex_decode_fast(b"0123456789abcdefABCDEF"),
                         bytes.fromhex("0123456789abcdefabcdef"))

    def test_odd_length_fails(self):
        self.assertIsNone(perf4.hex_decode_fast(b"abc"))
        self.assertIsNone(perf4.hex_decode_fast("a"))

    def test_non_hex_fails(self):
        for bad in [b"0g", b"zz", b"GG", b"12\x00", b"ab cd", b"!!", b""]:
            if bad:
                self.assertIsNone(perf4.hex_decode_fast(bad), bad)
        # 非 ASCII 的 str 也必须失败，而不是悄悄编码
        self.assertIsNone(perf4.hex_decode_fast("abéf"))

    def test_matches_slow_and_pure(self):
        raw, hx = hex_bytes(50_000)
        self.assertEqual(perf4.hex_decode_fast(hx), raw)
        self.assertEqual(perf4.hex_decode_slow(hx), raw)
        self.assertEqual(baseline.hex_decode_pure(hx), raw)

    def test_all_three_native_paths(self):
        # 通过强制入口把 scalar / ssse3 / avx2 三条 C 实现各跑一遍，
        # 结果必须与原始字节一致；不支持的路径返回 None（本机三条都支持）。
        raw, hx = hex_bytes(10_000)
        seen = []
        for path in ("scalar", "ssse3", "avx2"):
            with self.subTest(path=path):
                got = perf4.hex_decode_forced(hx, path)
                if got is None:
                    continue                       # 本机不支持该路径
                seen.append(path)
                self.assertEqual(got, raw)
                # 强制路径同样要挡住非法输入
                self.assertIsNone(perf4.hex_decode_forced(b"0gzz", path))
        self.assertIn("scalar", seen)
        self.assertIn(perf4.fast_path(), seen)

    def test_single_marshal_per_batch(self):
        # 包装底层 C 函数，确认一整批只触发一次 ctypes 外呼（<=2）
        _, hx = hex_bytes(100_000)
        calls = {"n": 0}
        real = perf4._LIB.p4_hex_decode_fast

        def counting(*a):
            calls["n"] += 1
            return real(*a)

        perf4._LIB.p4_hex_decode_fast = counting
        try:
            perf4.hex_decode_fast(hx)
        finally:
            perf4._LIB.p4_hex_decode_fast = real
        self.assertEqual(calls["n"], 1)

    def test_reuse_decoder_low_overhead(self):
        _, hx = hex_bytes(200_000)
        dec = perf4.ReuseDecoder(capacity=len(hx) // 2)
        gc.collect()
        tracemalloc.start()
        base, _ = tracemalloc.get_traced_memory()
        for _ in range(10):
            view, n = dec.decode(hx)
            self.assertEqual(n, len(hx) // 2)
        cur, _ = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        # 10 批解码新增的存活分配，相对单批输出应远小于 10%
        self.assertLess((cur - base) / n, 0.10)

    def test_hex_decode_into(self):
        raw, hx = hex_bytes(128)
        buf = bytearray(128)
        n = perf4.hex_decode_into(hx, buf)
        self.assertEqual(n, 128)
        self.assertEqual(bytes(buf), raw)
        # 容量不足
        small = bytearray(10)
        self.assertEqual(perf4.hex_decode_into(hx, small), -1)


class TestCodecService(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "t.db")
        self.svc = HexCodecService(self.db)

    def tearDown(self):
        self.svc.close()
        self.tmp.cleanup()

    def test_ok_batch_persisted(self):
        raw, hx = hex_bytes(500)
        res = self.svc.decode_batch(hx)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["n_bytes"], 500)
        self.assertEqual(res["n_chars"], 1000)
        self.assertGreaterEqual(res["elapsed_us"], 0.0)
        rows = self.svc.list_batches()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "ok")
        self.assertEqual(rows[0]["sha256"], res["sha256"])

    def test_invalid_batch_persisted(self):
        r1 = self.svc.decode_batch(b"abc")           # 奇数
        self.assertEqual(r1["status"], "invalid")
        self.assertEqual(r1["error"], "odd-length")
        r2 = self.svc.decode_batch(b"0g")            # 非十六进制
        self.assertEqual(r2["status"], "invalid")
        self.assertEqual(r2["error"], "non-hex-char")
        self.assertEqual(len(self.svc.list_batches()), 2)

    def test_stats_and_path(self):
        self.svc.decode_batch(hex_bytes(100)[1])
        self.svc.decode_batch(hex_bytes(200)[1])
        st = self.svc.stats()
        self.assertEqual(st["batches"], 2)
        self.assertEqual(st["total_bytes"], 300)
        self.assertIn(self.svc.path, ("avx2", "ssse3", "scalar"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
