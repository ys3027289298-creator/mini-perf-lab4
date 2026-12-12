# -*- coding: utf-8 -*-
"""32 位 ZigZag 编码使用的 Python 绑定验收测试。以 python3 -I 运行。

覆盖题面的三样数值要求 + 绑定契约：
  G1 负数编完变成正数（编码值按无符号仍是正区间）
  G2 零编完是零
  G3 一编完是二
  G4 解码之后回到原值（批量往返）
  G5 批量接口：一次调用、缓冲复用、输入类型、不可变输入、空数组
"""
import os
import sys
import unittest
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4


class TestZz32Vectors(unittest.TestCase):
    def test_anchor_vectors(self):
        cases = [
            (0, 0x00000000),
            (-1, 0x00000001),
            (1, 0x00000002),
            (-2, 0x00000003),
            (2, 0x00000004),
            (7, 0x0000000E),
            (-7, 0x0000000D),
            (2**31 - 1, 0xFFFFFFFE),
            (-2**31, 0xFFFFFFFF),
        ]
        for v, want in cases:
            self.assertEqual(perf4.zz32_encode(v), want, "E(%d)" % v)
            self.assertEqual(perf4.zz32_decode(want), v, "D(0x%08x)" % want)

    def test_g2_zero_is_zero(self):
        self.assertEqual(perf4.zz32_encode(0), 0)
        self.assertEqual(perf4.zz32_decode(0), 0)
        out = perf4.zz32_encode_batch(array("i", [0, 0, 0]))
        self.assertEqual(out.tolist(), [0, 0, 0])

    def test_g3_one_is_two(self):
        self.assertEqual(perf4.zz32_encode(1), 2)
        self.assertEqual(perf4.zz32_encode_batch(array("i", [1, 1])).tolist(), [2, 2])

    def test_g1_negatives_become_positive(self):
        # 规范公式：v<0 时 E(v) = -2v-1，全部落在 [1, 2^31-1]
        for v in range(-1, -100001, -1):
            e = perf4.zz32_encode(v)
            self.assertEqual(e, -2 * v - 1, "E(%d)" % v)
            self.assertNotEqual(e, v & 0xFFFFFFFF)
        self.assertEqual(perf4.zz32_encode(-100), 199)

    def test_slow_py_matches_c(self):
        for v in [0, 1, -1, 2**31 - 1, -2**31, 123456789, -123456789]:
            self.assertEqual(perf4.zz32_encode(v), perf4.zz32_slow_py_encode(v))
            u = v & 0xFFFFFFFF
            self.assertEqual(perf4.zz32_decode(u), perf4.zz32_slow_py_decode(u))


class TestZz32Buffers(unittest.TestCase):
    def test_g4_batch_roundtrip(self):
        rng = 0x12345678
        vals = []
        for i in range(100000):
            rng = (rng * 1103515245 + 12345) & 0xFFFFFFFF
            v = rng - (1 << 32) if rng & 0x80000000 else rng
            vals.append(v)
        vals[:5] = [0, 1, -1, 2**31 - 1, -2**31]
        src = array("i", vals)
        enc = perf4.zz32_encode_batch(src)
        self.assertEqual(enc.typecode, "I")
        back = perf4.zz32_decode_batch(enc)
        self.assertEqual(back.typecode, "i")
        self.assertEqual(back.tolist(), src.tolist())

    def test_out_buffer_reuse(self):
        src = array("i", [1, -1, 0, -2])
        out = array("I", [0]) * 4
        r1 = perf4.zz32_encode_batch(src, out)
        self.assertIs(r1, out)
        self.assertEqual(r1.tolist(), [2, 1, 0, 3])
        src2 = array("i", [-7, 7])
        out2 = array("I", [0]) * 2
        perf4.zz32_encode_batch(src2, out2)
        self.assertEqual(out2.tolist(), [13, 14])

    def test_inplace_returns_same_object(self):
        buf = array("I", [0, 0xFFFFFFFF, 1])   # 0, -1, 1 的位模式
        r = perf4.zz32_encode_inplace(buf)
        self.assertIs(r, buf)
        self.assertEqual(r.tolist(), [0, 1, 2])

    def test_bytes_and_memoryview_input(self):
        raw = array("i", [-1, 1, 0]).tobytes()
        self.assertEqual(perf4.zz32_encode_batch(raw).tolist(), [1, 2, 0])
        self.assertEqual(perf4.zz32_encode_batch(memoryview(raw)).tolist(), [1, 2, 0])

    def test_list_input(self):
        self.assertEqual(perf4.zz32_encode_batch([0, 1, -1]).tolist(), [0, 2, 1])

    def test_empty(self):
        self.assertEqual(len(perf4.zz32_encode_batch(array("i"))), 0)
        self.assertEqual(len(perf4.zz32_encode_batch([])), 0)

    def test_input_validation(self):
        with self.assertRaises(TypeError):
            perf4.zz32_encode_batch(array("I", [1, 2]))
        with self.assertRaises(TypeError):
            perf4.zz32_encode_batch("not bytes")
        with self.assertRaises(ValueError):
            perf4.zz32_encode_batch(array("i", [1, 2]), array("I", [0]))
        with self.assertRaises(TypeError):
            perf4.zz32_encode_inplace(array("i", [1]))

    def test_input_not_modified(self):
        src = array("i", [-1, 5, -2**31])
        before = src.tolist()
        perf4.zz32_encode_batch(src)
        self.assertEqual(src.tolist(), before)

    def test_fast_path_available(self):
        self.assertIn(perf4.zz32_fast_path_name(), ("scalar", "avx2", "avx512f"))


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False)
    ok = result.result.wasSuccessful()
    print("TEST_ZZ32ENC_PY_RESULT=%s tests_run=%d"
          % ("PASS" if ok else "FAIL", result.result.testsRun))
    sys.exit(0 if ok else 1)
