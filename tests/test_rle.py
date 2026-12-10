# -*- coding: utf-8 -*-
"""rlefast 的 Python 侧契约、正确性、双向兼容与文件管线测试。

运行：python3 tests/test_rle.py   （或 make test-py）
严格性能阈值（2us / 400us / 20x / 1.5x 内存）在 bench/rle_acceptance.py
按验收口径执行；这里只保留宽松的性能冒烟防回归。
"""
import ctypes
import os
import random
import sys
import tempfile
import time
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PY = os.path.join(_HERE, "..", "python")
_ROOT = os.path.dirname(_PY)
sys.path.insert(0, os.path.abspath(_PY))

import rle  # noqa: E402
import rle_batch  # noqa: E402
import perf4  # noqa: E402

# 绑定仓库旧 RLE 内核做双向兼容对照
_old = perf4._LIB
_old.p4_rle_bytes.argtypes = [ctypes.c_char_p, ctypes.c_size_t,
                              ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t]
_old.p4_rle_bytes.restype = ctypes.c_size_t
_old.p4_rle_unbytes.argtypes = [ctypes.c_char_p, ctypes.c_size_t,
                                ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t]
_old.p4_rle_unbytes.restype = ctypes.c_size_t


def py_ref_decode(enc):
    """独立 Python 参考解码（与 p4_rle_unbytes 同口径）。"""
    out = bytearray()
    for i in range(0, len(enc) - 1, 2):
        out += bytes([enc[i + 1]]) * enc[i]
    return bytes(out)


def py_ref_encode(data):
    """独立 Python 朴素编码。"""
    out = bytearray()
    n = len(data)
    i = 0
    while i < n:
        c = data[i]
        j = i + 1
        while j < n and data[j] == c and j - i < 255:
            j += 1
        out.append(j - i)
        out.append(c)
        i = j
    return bytes(out)


def make(n, pat, seed=1234):
    return rle_batch.generate(n, pat, seed)


class TestKernel(unittest.TestCase):
    def test_kernel_dispatched(self):
        self.assertIn(rle.kernel(), ("avx2", "sse2", "scalar"))
        self.assertTrue(rle.selfcheck(), "C 内置自检失败")
        self.assertTrue(os.path.exists(rle.library_path()))

    def test_kernel_name_matches_runtime(self):
        # avx2 机器上应走到 avx2（本任务环境为 Ryzen + 新 gcc）
        if os.uname().machine == "x86_64":
            self.assertEqual(rle.kernel(), "avx2")


class TestFixedFormat(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(rle.compress(b""), b"")
        self.assertEqual(rle.decompress(b""), b"")

    def test_single(self):
        self.assertEqual(rle.compress(b"Z"), b"\x01Z")

    def test_run_255_one_record(self):
        enc = rle.compress(b"\x7B" * 255)
        self.assertEqual(enc, bytes([255, 0x7B]))
        self.assertEqual(rle.decompress(enc), b"\x7B" * 255)

    def test_run_256_split(self):
        enc = rle.compress(b"\x11" * 256)
        self.assertEqual(enc, bytes([255, 0x11, 1, 0x11]))

    def test_all_distinct_expands_2x(self):
        d = bytes((i * 131 + 17) & 0xFF for i in range(300))
        enc = rle.compress(d)
        self.assertEqual(len(enc), 600)
        self.assertTrue(all(enc[2 * i] == 1 for i in range(300)))
        self.assertEqual(rle.decompress(enc), d)

    def test_all_same_4800_records(self):
        d = b"\xAB" * 4800
        enc = rle.compress(d)
        counts = enc[0::2]
        self.assertEqual(len(counts), 19)
        self.assertEqual(counts[:-1], bytes([255] * 18))
        self.assertEqual(counts[-1], 210)
        self.assertEqual(rle.decompress(enc), d)


class TestRoundTrip(unittest.TestCase):
    def test_exhaustive_lengths(self):
        for n in range(0, 400):
            for pat in ("same", "seq", "rand", "runs", "shard"):
                d = make(n, pat, seed=n + 1)
                enc = rle.compress(d)
                self.assertEqual(rle.decompress(enc), d,
                                 "roundtrip fail n=%d pat=%s" % (n, pat))
                self.assertEqual(py_ref_decode(enc), d,
                                 "py-ref decode fail n=%d pat=%s" % (n, pat))

    def test_large_patterns(self):
        for n in (4800, 960000, 1 << 20):
            for pat in ("rand", "same", "seq", "runs", "shard"):
                d = make(n, pat, seed=777 + n)
                enc = rle.compress(d)
                self.assertEqual(rle.decompress(enc), d,
                                 "large roundtrip n=%d pat=%s" % (n, pat))
                # 格式约束
                self.assertEqual(len(enc) % 2, 0)
                counts = enc[0::2]
                self.assertTrue(all(1 <= c <= 255 for c in counts))

    def test_random_fuzz(self):
        rng = random.Random(20261210)
        for _ in range(200):
            n = rng.randrange(0, 2000)
            d = bytearray(bytes(rng.randrange(256) for _ in range(n)))
            # 随机注入 1..300 字节的同值段（覆盖 255 切分边界）
            if n > 0:
                run_len = rng.randrange(1, 301)
                a = rng.randrange(0, n)
                end = min(n, a + run_len)
                d[a:end] = bytes([rng.randrange(256)]) * (end - a)
            d = bytes(d)
            enc = rle.compress(d)
            self.assertEqual(rle.decompress(enc), d)


class TestCrossCodec(unittest.TestCase):
    def test_fast_matches_old_encoder(self):
        for pat in ("rand", "same", "seq", "runs", "shard"):
            d = make(20000, pat, seed=42)
            enc_fast = rle.compress(d)
            cap = 2 * len(d) + 64
            buf = (ctypes.c_uint8 * cap)()
            ko = _old.p4_rle_bytes(d, len(d), buf, cap)
            enc_old = ctypes.string_at(buf, ko)
            self.assertEqual(enc_fast, enc_old,
                             "fast vs p4_rle_bytes differ: %s" % pat)

    def test_fast_output_decoded_by_old_decoder(self):
        for pat in ("rand", "shard", "same"):
            d = make(5000, pat, seed=5)
            enc = rle.compress(d)
            out = (ctypes.c_uint8 * (len(d) + 64))()
            m = _old.p4_rle_unbytes(enc, len(enc), out, len(d) + 64)
            self.assertEqual(m, len(d))
            self.assertEqual(ctypes.string_at(out, m), d)

    def test_old_output_decoded_by_fast(self):
        for pat in ("rand", "runs", "seq"):
            d = make(8000, pat, seed=9)
            enc = py_ref_encode(d)  # 与 p4_rle_bytes 同口径
            self.assertEqual(rle.decompress(enc), d)


class TestBufferContracts(unittest.TestCase):
    def test_compress_into_reuses_buffer(self):
        d = make(4800, "shard")
        out = bytearray(2 * len(d))
        k1 = rle.compress_into(d, out)
        k2 = rle.compress_into(d, out)
        self.assertEqual(k1, k2)
        self.assertEqual(bytes(out[:k1]), rle.compress(d))

    def test_decompress_into(self):
        d = make(10000, "rand")
        enc = rle.compress(d)
        dec_len = rle.decoded_length(enc)
        out = bytearray(dec_len)
        m = rle.decompress_into(enc, out)
        self.assertEqual(m, len(d))
        self.assertEqual(bytes(out), d)

    def test_decoded_length_matches(self):
        for pat in ("rand", "same", "runs"):
            d = make(3000, pat)
            enc = rle.compress(d)
            self.assertEqual(rle.decoded_length(enc), len(d))

    def test_malformed_rejected(self):
        with self.assertRaises(rle.RLEError):
            rle.decompress(b"\x00\x41")          # count=0
        with self.assertRaises(rle.RLEError):
            rle.decompress(b"\x05")                # 截断
        with self.assertRaises(rle.RLEError):
            rle.decompress(b"\x01\x41\x02")      # 奇数长度/残记录


class TestFilePipeline(unittest.TestCase):
    def test_compress_decompress_file_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            for name, d in (("rand.bin", make(20000, "rand")),
                            ("same.bin", b"\x77" * 100000),
                            ("shard.bin", make(50000, "shard"))):
                src = os.path.join(td, name)
                dst = os.path.join(td, name + ".rle")
                back = os.path.join(td, name + ".back")
                with open(src, "wb") as f:
                    f.write(d)
                info = rle.compress_file(src, dst, chunk_size=4096)
                self.assertTrue(os.path.exists(dst))
                self.assertEqual(info["orig_size"], len(d))
                self.assertEqual(info["comp_size"], os.path.getsize(dst))
                self.assertGreaterEqual(info["chunks"], 1)
                n = rle.decompress_file(dst, back)
                self.assertEqual(n, len(d))
                with open(back, "rb") as f:
                    self.assertEqual(f.read(), d)

    def test_chunked_stream_matches_oneshot_semantics(self):
        # 分块边界拆段不影响还原；且产物可被同一套解回
        d = make(100000, "shard")
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "in.bin")
            dst = os.path.join(td, "in.rle")
            with open(src, "wb") as f:
                f.write(d)
            rle.compress_file(src, dst, chunk_size=1024)
            with open(dst, "rb") as f:
                enc = f.read()
            self.assertEqual(rle.decompress(enc), d)
            # 分块产物是合法记录流
            self.assertEqual(py_ref_decode(enc), d)


class TestPerfSmoke(unittest.TestCase):
    """宽松冒烟：防止内核/绑定回退到不可用量级；严格阈值见 acceptance。"""

    def best_us(self, fn, reps=21):
        fn()
        best = float("inf")
        for _ in range(reps):
            t0 = time.perf_counter()
            fn()
            best = min(best, (time.perf_counter() - t0) * 1e6)
        return best

    def test_4800_well_under_smoke_bound(self):
        d = make(4800, "shard")
        b = self.best_us(lambda: rle.compress(d))
        self.assertLess(b, 20.0, "4800B best=%.2fus 超过冒烟限 20us" % b)

    def test_1m_well_under_smoke_bound(self):
        d = make(1 << 20, "rand")
        b = self.best_us(lambda: rle.compress(d), reps=9)
        self.assertLess(b, 3000.0, "1MiB best=%.1fus 超过冒烟限 3000us" % b)


if __name__ == "__main__":
    unittest.main(verbosity=2)
