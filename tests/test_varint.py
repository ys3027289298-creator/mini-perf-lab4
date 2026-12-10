# -*- coding: utf-8 -*-
"""批量 varint 管线的 Python 侧测试：两种编码路径、交叉解码、PV4A 归档。"""
import array
import json
import os
import random
import sys
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "python"))

import varint          # noqa: E402
import legacy_varint   # noqa: E402
import archive         # noqa: E402

EDGE_VALUES = [
    0, 1, 2, 127, 128, 129, 255, 256,
    16383, 16384, 16385,
    (1 << 21) - 1, 1 << 21,
    (1 << 28) - 1, 1 << 28,
    (1 << 35) - 1, 1 << 35,
    (1 << 42) - 1, 1 << 42,
    (1 << 49) - 1, 1 << 49,
    (1 << 56) - 1, 1 << 56,
    (1 << 63) - 1, 1 << 63,
    (1 << 64) - 1,
    0x0102030405060708,
]


class TestCodec(unittest.TestCase):
    def test_zero_is_one_byte(self):
        self.assertEqual(varint.encode([0]), b"\x00")
        self.assertEqual(varint.encode(array.array("Q", [0])), b"\x00")
        self.assertEqual(legacy_varint.encode_legacy([0]), b"\x00")

    def test_edge_roundtrip_list_extension(self):
        blob = varint.encode(EDGE_VALUES)  # list -> pvarint 扩展
        self.assertLessEqual(len(blob), 10 * len(EDGE_VALUES))
        back = varint.decode(blob)
        self.assertEqual(back.tolist(), EDGE_VALUES)
        # 扩展自带的 list 解码与纯 Python 参考解码三方一致
        self.assertEqual(varint.decode_list(blob), EDGE_VALUES)
        self.assertEqual(legacy_varint.decode_legacy(blob), EDGE_VALUES)
        self.assertEqual(varint.py_decode_all(blob), EDGE_VALUES)

    def test_edge_roundtrip_array_ctypes(self):
        arr = array.array("Q", EDGE_VALUES)
        blob = varint.encode(arr)  # array -> ctypes 零拷贝
        back = varint.decode(blob)
        self.assertEqual(back, arr)

    def test_max_ten_bytes(self):
        blob = varint.encode([(1 << 64) - 1])
        self.assertEqual(blob, bytes([0xFF] * 9 + [0x01]))
        self.assertLessEqual(len(blob), 10)
        # 一千万个最大值也严格 10 字节/值
        n = 100000
        blob = varint.encode([(1 << 64) - 1] * n)
        self.assertEqual(len(blob), 10 * n)
        self.assertEqual(varint.decode(blob)[0], (1 << 64) - 1)

    def test_random_fuzz(self):
        rnd = random.Random(20261211)
        for n in (1, 2, 100, 5000):
            vals = [rnd.getrandbits(64) for _ in range(n)]
            blob = varint.encode(vals)
            self.assertLessEqual(len(blob), 10 * n)
            self.assertEqual(varint.decode(blob).tolist(), vals)
            self.assertEqual(legacy_varint.decode_legacy(blob), vals)

    def test_small_flow_distribution(self):
        # 流水表常见分布：自增 ID + 时间戳 + 金额
        n = 20000
        vals = []
        for i in range(n):
            k = i % 4
            if k == 0:
                vals.append(i + 1)
            elif k == 1:
                vals.append(1_700_000_000 + i)
            elif k == 2:
                vals.append((i * 2654435761) % 100_000_000)
            else:
                vals.append((i * 6364136223846793005) % (1 << 48))
        blob = varint.encode(vals)
        self.assertEqual(varint.decode(blob).tolist(), vals)
        # 平均字节应在 1..10 之间且对该分布明显小于 8
        self.assertLess(len(blob) / n, 6.0)

    def test_signed_zigzag(self):
        vals = [0, 1, -1, 2, -2, 127, -128, 128, -129,
                (1 << 63) - 1, -(1 << 63), -1234567890123]
        blob = varint.encode(vals, signed=True)
        self.assertLessEqual(len(blob), 10 * len(vals))
        back = varint.decode(blob, signed=True)
        self.assertEqual(back.tolist(), vals)
        self.assertEqual(varint.decode_list(blob, signed=True), vals)
        # 0 的 zigzag 仍是单字节 0x00
        self.assertEqual(varint.encode([0], signed=True), b"\x00")

    def test_corrupt_stream_rejected(self):
        with self.assertRaises(ValueError):
            varint.decode(b"\x80")          # 截断
        with self.assertRaises(ValueError):
            varint.decode(b"\x80" * 11)       # 超长
        with self.assertRaises(ValueError):
            varint.decode(bytes([0x80] * 9 + [0x02]))  # 第 10 字节溢出


class TestArchive(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.path = os.path.join(self.dir, "flow.pv4a")

    def tearDown(self):
        self.tmp.cleanup()

    def test_archive_roundtrip_and_range(self):
        n = 25000
        values = archive.make_flow_values(n, seed=42)
        reader = archive.write_archive(self.path, values, block_size=5000)
        try:
            self.assertEqual(reader.total_count, n)
            self.assertEqual(reader.block_count, 5)
            stats = reader.stats()
            self.assertEqual(stats["values"], n)
            self.assertGreater(stats["compression_ratio_vs_u64"], 1.3)
            self.assertLessEqual(stats["avg_bytes_per_int"], 10)

            # 逐块 + CRC
            for i in range(reader.block_count):
                block = reader.read_block(i, verify_crc=True)
                lo = i * reader.block_values
                hi = min(lo + len(block), n)
                self.assertEqual(block, values[lo:hi])

            # 按需区间读取：覆盖块边界
            part = reader.read_range(4999, 3, verify_crc=True)
            self.assertEqual(part.tolist(), values[4999:5002].tolist())
            part2 = reader.read_range(0, 1)
            self.assertEqual(part2, values[:1])
            part3 = reader.read_range(n - 7, 7)
            self.assertEqual(part3, values[n - 7:])

            # 迭代器
            self.assertEqual(array.array("Q", reader.iter_values()).tolist(),
                             values.tolist())
        finally:
            reader.close()

        # CLI report / verify / JSON
        rc = archive.main(["verify", self.path])
        self.assertEqual(rc, 0)
        json_path = os.path.join(self.dir, "report.json")
        rc = archive.main(["report", self.path, "--json", json_path])
        self.assertEqual(rc, 0)
        with open(json_path, encoding="utf-8") as f:
            rep = json.load(f)
        self.assertEqual(rep["values"], n)
        self.assertIn("compression_ratio_vs_u64", rep)

    def test_signed_archive(self):
        n = 3000
        values = archive.make_flow_values(n, seed=7, signed=True)
        reader = archive.write_archive(self.path, values, block_size=1000,
                                       signed=True)
        try:
            self.assertTrue(reader.signed)
            self.assertEqual(reader.read_block(0, verify_crc=True),
                             values[:1000])
            self.assertEqual(reader.read_range(1500, 100).tolist(),
                             values[1500:1600].tolist())
        finally:
            reader.close()

    def test_bad_magic(self):
        with open(self.path, "wb") as f:
            f.write(b"XXXX" + b"\0" * 100)
        with self.assertRaises(archive.ArchiveError):
            archive.ArchiveReader(self.path)


if __name__ == "__main__":
    print("pvarint 扩展热路径:",
          "可用" if varint.extension_available() else "不可用（ctypes 回退）")
    unittest.main(verbosity=2)
