# -*- coding: utf-8 -*-
"""tests/test_zigzag32_py.py —— 经 ctypes 绑定验收 32 位 ZigZag 解码。

运行：python3 -I tests/test_zigzag32_py.py
（Makefile 的 make test 会自动执行；需要先 make 生成 build/plain/libperf4.so）
"""
import array
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import perf4  # noqa: E402

INT32_MIN = -2147483648
UINT32_MAX = 0xFFFFFFFF


class TestZz32Vectors(unittest.TestCase):
    def test_anchor_vectors(self):
        # 题面采样点与关键边界
        cases = [
            (0x00000000, 0),
            (0x00000001, -1),
            (0x00000002, 1),
            (0x00000003, -2),
            (0x00000004, 2),
            (0xFFFFFFFE, 2147483647),
            (UINT32_MAX, INT32_MIN),
        ]
        for u, want in cases:
            with self.subTest(u=hex(u)):
                self.assertEqual(perf4.zz32_decode(u), want)
                self.assertEqual(perf4.zz32_decode(u), perf4.zz32_slow_py_decode(u))

    def test_encode_anchors(self):
        cases = [
            (0, 0x00000000),
            (-1, 0x00000001),
            (1, 0x00000002),
            (-2, 0x00000003),
            (2147483647, 0xFFFFFFFE),
            (INT32_MIN, UINT32_MAX),
        ]
        for v, want in cases:
            with self.subTest(v=v):
                self.assertEqual(perf4.zz32_encode(v), want)
                self.assertEqual(perf4.zz32_encode(v), perf4.zz32_slow_py_encode(v))


class TestZz32FiveRequirements(unittest.TestCase):
    """题面“这五样一条不落”。"""

    def test_g1_negative_values_restore(self):
        # 连续负数 -1 .. -200000：旧 bug 下这些会全部解成正数
        neg = array.array("i", range(-1, -200001, -1))
        enc = perf4.zz32_encode_batch(neg)
        back = perf4.zz32_decode_batch(enc)
        self.assertEqual(len(back), len(neg))
        for i in range(len(neg)):
            self.assertEqual(back[i], neg[i], msg="第 %d 个负数未回到原值" % i)

        rnd = random.Random(20261212)
        vals = array.array("i", (rnd.randint(INT32_MIN, 2147483647) for _ in range(200000)))
        enc = perf4.zz32_encode_batch(vals)
        back = perf4.zz32_decode_batch(enc)
        self.assertEqual(list(back), list(vals))

    def test_g2_zero_is_zero(self):
        self.assertEqual(perf4.zz32_decode(0), 0)          # 旧 bug：这里得到 -1
        self.assertEqual(perf4.zz32_encode(0), 0)
        z = array.array("I", [0] * 4096)
        out = perf4.zz32_decode_batch(z)
        self.assertTrue(all(x == 0 for x in out))
        self.assertIs(perf4.zz32_decode_inplace(z), z)
        self.assertTrue(all(x == 0 for x in z))

    def test_g3_roundtrip_both_directions(self):
        rnd = random.Random(424242)
        us = array.array("I", (rnd.getrandbits(32) for _ in range(200000)))
        us[0] = 0
        us[1] = 1
        us[2] = UINT32_MAX
        # E(D(u)) = u
        ds = perf4.zz32_decode_batch(us)
        again = perf4.zz32_encode_batch(ds)
        self.assertEqual(list(again), list(us))
        # D(E(v)) = v（含边界）
        vs = array.array("i", [0, 1, -1, 2147483647, INT32_MIN, -123456789])
        self.assertEqual(list(perf4.zz32_decode_batch(perf4.zz32_encode_batch(vs))), list(vs))

    def test_g4_max_unsigned_is_negative_half(self):
        # 最大那个无符号数解完是它的负一半：UINT32_MAX -> -2^31
        got = perf4.zz32_decode(UINT32_MAX)
        self.assertEqual(got, INT32_MIN)
        self.assertEqual(got, -2147483648)
        self.assertEqual(got, -(1 << 31))

    def test_g5_perf_path_available(self):
        name = perf4.zz32_fast_path_name()
        self.assertIn(name, ("scalar", "avx2", "avx512f"))
        self.assertEqual(perf4.zz32_fast_path(), {"scalar": 0, "avx2": 2, "avx512f": 5}[name])
        print("\nZZ32_PY_FAST_PATH=%s" % name)


class TestZz32Buffers(unittest.TestCase):
    def test_accepts_buffer_kinds(self):
        words = [0, 1, 2, 3, 0xFFFFFFFF, 0x80000000, 0x12345678]
        expected = [perf4.zz32_decode(u) for u in words]

        a = array.array("I", words)
        self.assertEqual(list(perf4.zz32_decode_batch(a)), expected)

        raw = a.tobytes()
        self.assertEqual(list(perf4.zz32_decode_batch(bytes(raw))), expected)
        self.assertEqual(list(perf4.zz32_decode_batch(bytearray(raw))), expected)
        self.assertEqual(list(perf4.zz32_decode_batch(memoryview(raw))), expected)  # 只读
        self.assertEqual(list(perf4.zz32_decode_batch(memoryview(bytearray(raw)))), expected)

        self.assertEqual(list(perf4.zz32_decode_batch(words)), expected)  # list 可迭代

    def test_out_reuse(self):
        src = array.array("I", [0xDEADBEEF, 1, 0xFFFFFFFF, 0])
        dst = array.array("i", [0] * len(src))
        ret = perf4.zz32_decode_batch(src, out=dst)
        self.assertIs(ret, dst)
        self.assertEqual(list(dst), [perf4.zz32_decode(u) for u in src])

    def test_empty(self):
        self.assertEqual(list(perf4.zz32_decode_batch([], )), [])
        self.assertEqual(list(perf4.zz32_encode_batch([])), [])

    def test_error_paths(self):
        with self.assertRaises(ValueError):
            perf4.zz32_decode_batch(b"\x01\x02\x03")          # 长度不是 4 的倍数
        with self.assertRaises(ValueError):
            perf4.zz32_decode_batch(bytearray(3))
        with self.assertRaises(TypeError):
            perf4.zz32_decode_batch("not-a-buffer")
        with self.assertRaises(TypeError):
            perf4.zz32_decode_batch(array.array("Q", [1, 2]))  # 8 字节字
        with self.assertRaises(ValueError):
            perf4.zz32_decode_batch(array.array("I", [1, 2]), out=array.array("i", [0]))
        ro = memoryview(bytes(4))  # 只读缓冲区
        with self.assertRaises(TypeError):
            perf4.zz32_decode_inplace(ro)

    def test_inplace_returns_same_object(self):
        buf = array.array("I", [0, 1, 2, 3, 0xFFFFFFFF])
        self.assertIs(perf4.zz32_decode_inplace(buf), buf)
        self.assertEqual(list(buf), [perf4.zz32_decode(u) & 0xFFFFFFFF for u in
                                    [0, 1, 2, 3, 0xFFFFFFFF]])


class TestZz32Million(unittest.TestCase):
    def test_one_million_batch_matches_reference(self):
        n = 1_000_000
        rnd = random.Random(7)
        src = array.array("I", (rnd.getrandbits(32) for _ in range(n)))
        out = perf4.zz32_decode_batch(src)
        self.assertEqual(len(out), n)
        # 抽样 + 首尾全对，避免在 Python 里百万次参考调用拖慢
        for i in (0, 1, 2, n // 2, n - 2, n - 1):
            self.assertEqual(out[i], perf4.zz32_slow_py_decode(src[i]))
        # 批量结果与逐条 C 单值一致（抽 2000 点）
        for i in range(0, n, 500):
            self.assertEqual(out[i], perf4.zz32_decode(src[i]))
        print("ZZ32_PY_1M_BATCH correctness=PASS")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        print("TEST_ZZ32_PY_RESULT=PASS tests_run=%d" % result.testsRun)
        sys.exit(0)
    print("TEST_ZZ32_PY_RESULT=FAIL failures=%d errors=%d"
          % (len(result.failures), len(result.errors)))
    sys.exit(1)
