# -*- coding: utf-8 -*-
"""Hex 整批编码的单元/契约测试（python3 tests/test_hex_batch.py 或 make test-py）。

覆盖：
  1. 结果与 bytes.hex() / 独立逐字节转换在 0..512 全枚举 + 边界 + 随机上完全一致
  2. 输出长度恒为输入两倍、纯小写
  3. 编出来的串反复解回原样（标准库 + C 快解码两条路径）
  4. 一整份只过一次 C 调用：C 边界统计 calls==1、服务账本 crossings==2
  5. decode 大小写/非法/奇数长度口径
  6. buffer / into 两种零拷贝形态与主入口一致
  7. 宽松性能冒烟（严格硬指标在 bench/hex_acceptance.py）
"""
import ctypes
import os
import random
import sys
import time
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "python"))

import perf4  # noqa: E402
import hex_service as hs  # noqa: E402


def pattern(n, name, rng=None):
    if name == "zero":
        return b"\x00" * n
    if name == "ff":
        return b"\xff" * n
    if name == "seq":
        return bytes((i * 37) % 256 for i in range(n))
    if name == "allvals":
        return bytes(i % 256 for i in range(n))
    return bytes(rng.randrange(256) for _ in range(n))


def best_us(fn, runs):
    best = float("inf")
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        dt = (time.perf_counter() - t0) * 1e6
        if dt < best:
            best = dt
    return best


class HexCorrectnessTests(unittest.TestCase):
    def test_fixed_vectors(self):
        self.assertEqual(perf4.hex_encode(b"abc"), b"616263")
        self.assertEqual(perf4.hex_encode(b""), b"")
        self.assertEqual(perf4.hex_encode(b"\x00"), b"00")
        self.assertEqual(perf4.hex_encode(b"\xff"), b"ff")
        self.assertEqual(perf4.hex_encode(bytes(range(16))),
                         b"000102030405060708090a0b0c0d0e0f")

    def test_matches_bytewise_and_builtin_all_lengths(self):
        rng = random.Random(4800)
        checked = 0
        for n in range(0, 513):
            for name in ("zero", "ff", "seq", "allvals", "rand"):
                data = pattern(n, name, rng)
                out = perf4.hex_encode(data)
                self.assertEqual(len(out), 2 * n, (n, name))
                self.assertEqual(out, data.hex().encode("ascii"), (n, name))
                self.assertEqual(out, hs.bytewise_hex_bytes(data), (n, name))
                self.assertTrue(all(48 <= c <= 57 or 97 <= c <= 102 for c in out),
                                "必须是小写 hex")
                checked += 1
        for n in (511, 512, 513, 1023, 1024, 1025, 4095, 4096, 4097,
                  4799, 4800, 4801, 960000):
            data = pattern(n, "seq")
            self.assertEqual(perf4.hex_encode(data), data.hex().encode(), n)
            checked += 1
        for _ in range(120):
            n = rng.randrange(0, 20000)
            data = pattern(n, "rand", rng)
            self.assertEqual(perf4.hex_encode(data), data.hex().encode(), n)
            checked += 1
        # 513 长度 × 5 模式 = 2565；边界 13；随机 120
        self.assertEqual(checked, 2565 + 13 + 120)

    def test_roundtrip_always_restores(self):
        rng = random.Random(20261211)
        for n in list(range(0, 129)) + [4800, 960000]:
            for name in ("seq", "rand", "zero", "ff"):
                data = pattern(n, name, rng)
                encoded = perf4.hex_encode(data)
                # 标准库独立解码
                self.assertEqual(bytes.fromhex(encoded.decode("ascii")), data)
                # C 快解码绑定
                self.assertEqual(perf4.hex_decode(encoded), data)
                # 服务层往返判定
                self.assertTrue(hs.roundtrip_ok(encoded, data))
        # 反复编解 50 轮，内容不漂移
        data = pattern(4800, "rand", rng)
        cur = data
        for _ in range(50):
            cur = perf4.hex_decode(perf4.hex_encode(cur))
        self.assertEqual(cur, data)

    def test_decode_accepts_upper_and_rejects_bad(self):
        self.assertEqual(perf4.hex_decode(b"414243"), b"ABC")
        self.assertEqual(perf4.hex_decode("414243"), b"ABC")
        self.assertEqual(perf4.hex_decode(b"aAbB"), bytes([0xAA, 0xBB]))
        self.assertEqual(perf4.hex_decode(b""), b"")
        with self.assertRaises(ValueError):
            perf4.hex_decode(b"abc")          # 奇数长度
        with self.assertRaises(ValueError):
            perf4.hex_decode(b"zz")           # 非法字符
        with self.assertRaises(ValueError):
            perf4.hex_decode(b"4G")

    def test_buffer_and_into_equivalent(self):
        for n in (0, 1, 31, 32, 33, 4800):
            data = pattern(n, "rand", random.Random(n))
            ref = perf4.hex_encode(data)
            ba = perf4.hex_encode_buffer(data)
            self.assertIsInstance(ba, bytearray)
            self.assertEqual(bytes(ba), ref)
            out = bytearray(2 * n + 8)
            k = perf4.hex_encode_into(data, out)
            self.assertEqual(k, 2 * n)
            self.assertEqual(bytes(out[:2 * n]), ref)
        # 容量不足必须报错（用 4800 档）
        big = pattern(4800, "rand", random.Random(4800))
        with self.assertRaises(ValueError):
            perf4.hex_encode_into(big, bytearray(2 * 4800 - 1))
        # ctypes 数组输出形态
        carr = (ctypes.c_uint8 * 9600)()
        self.assertEqual(perf4.hex_encode_into(big, carr), 9600)
        self.assertEqual(bytes(carr[:9600]), perf4.hex_encode(big))


class HexMarshallingTests(unittest.TestCase):
    def test_one_batch_one_c_call_two_crossings(self):
        data = pattern(4800, "seq")
        perf4.hex_reset_stats()
        ledger = hs.HexMarshalLedger()
        result = hs.encode_batch(data, ledger=ledger, check_roundtrip=True)
        calls, inb, outb = perf4.hex_stats()
        self.assertEqual((calls, inb, outb), (1, 4800, 9600))
        self.assertEqual(result["marshal_crossings"], 2)
        self.assertTrue(result["roundtrip_ok"])
        rep = ledger.report()
        self.assertEqual(rep["whole_batch_calls"], 1)
        self.assertEqual(rep["marshal_crossings"], 2)
        self.assertEqual(rep["whole_bytes"], 4800)
        self.assertEqual(rep["output_bytes"], 9600)
        self.assertAlmostEqual(rep["output_expansion"], 2.0)
        # 再来一批：C 计数与账本都累计，仍然每批 1 次调用
        hs.encode_batch(data, ledger=ledger)
        calls, inb, outb = perf4.hex_stats()
        self.assertEqual((calls, inb, outb), (2, 9600, 19200))
        self.assertEqual(ledger.report()["marshal_crossings"], 4)

    def test_kernel_dispatch(self):
        kind = perf4.hex_kernel_kind()
        self.assertIn(kind, (1, 2))  # 本机 CI/开发机应为 2（AVX2）


class HexPerfSmokeTests(unittest.TestCase):
    """宽松冒烟：只防灾难性退化；硬门槛由 hex_acceptance.py 多次最佳判定。"""

    def test_4800_smoke(self):
        data = pattern(4800, "seq")
        for _ in range(20):
            perf4.hex_encode(data)
        best = best_us(lambda: perf4.hex_encode(data), 31)
        self.assertLess(best, 5.0, "4800B 最佳 %.2f us 超过宽松冒烟线 5us" % best)

    def test_10m_smoke(self):
        data = pattern(10_000_000, "seq")
        perf4.hex_encode(data)
        best_ms = min(_elapsed_ms(lambda: perf4.hex_encode(data)) for _ in range(3))
        self.assertLess(best_ms, 10.0, "10MB 最佳 %.2f ms 超过宽松冒烟线 10ms" % best_ms)


def _elapsed_ms(fn):
    t0 = time.perf_counter()
    fn()
    return (time.perf_counter() - t0) * 1e3


if __name__ == "__main__":
    unittest.main(verbosity=2)
