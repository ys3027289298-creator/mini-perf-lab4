# -*- coding: utf-8 -*-
"""ctypes 绑定。

标量接口每次调用过一次封送（保留作基线）。
next_pow2 是题目要求的“不小于给定值的最小二次幂”入口：
Python 侧先做类型/域校验，非负整数走 C 的 int64 实现 p4_next_pow2_i64
（0 -> 1、1 -> 1、65 -> 128、127 -> 128、二次幂返回自身）；
超出 int64 的 Python 整数用任意精度位长兜底，数学契约不变。
next_pow2_batch 让整批 32 位无符号整数只过一次封送，C 侧单遍写满输出缓冲，
是“一千万次 <= 10 ms”预算对应的 Python 路径（逐条标量封送只作基线）。
"""
import ctypes
import os
from array import array

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_LIB = None
_LIB_PATH = None
for cand in (os.path.join(_ROOT, "build", "fast", "libperf4.so"),
             os.path.join(_ROOT, "build", "plain", "libperf4.so"),
             os.path.join(_ROOT, "build", "asan", "libperf4.so")):
    if os.path.exists(cand):
        _LIB = ctypes.CDLL(cand)
        _LIB_PATH = cand
        break
if _LIB is None:
    raise RuntimeError("找不到 libperf4.so，先跑 make")

_U = ctypes.c_uint
_U32 = ctypes.c_uint32
_U64 = ctypes.c_uint64
_I64 = ctypes.c_int64
_CP = ctypes.c_char_p
_SZ = ctypes.c_size_t
_PU32 = ctypes.POINTER(_U32)
_PU64 = ctypes.POINTER(_U64)

_LIB.p4_popcount.argtypes = [_U]; _LIB.p4_popcount.restype = ctypes.c_uint
_LIB.p4_crc32.argtypes = [_CP, _SZ]; _LIB.p4_crc32.restype = _U
_LIB.p4_crc32_slow.argtypes = [_CP, _SZ]; _LIB.p4_crc32_slow.restype = _U
_LIB.p4_adler32.argtypes = [_CP, _SZ]; _LIB.p4_adler32.restype = _U
_LIB.p4_bitmap_count.argtypes = [_CP, _SZ]; _LIB.p4_bitmap_count.restype = _SZ
_LIB.p4_reverse_bits.argtypes = [_U]; _LIB.p4_reverse_bits.restype = _U
_LIB.p4_swap16.argtypes = [_U]; _LIB.p4_swap16.restype = _U

# ---- next power of two（题目函数） ----
_LIB.p4_next_pow2.argtypes = [_U]; _LIB.p4_next_pow2.restype = _U
_LIB.p4_next_pow2_i64.argtypes = [_I64, _PU64]; _LIB.p4_next_pow2_i64.restype = ctypes.c_int
_LIB.p4_next_pow2_batch.argtypes = [_PU32, _PU32, _SZ]; _LIB.p4_next_pow2_batch.restype = _SZ


def popcount(x): return _LIB.p4_popcount(x)
def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)


def next_pow2_u32(x):
    """32 位无符号 ceil pow2 标量（直接绑定导出符号 p4_next_pow2，逐条封送）。

    只接受 [0, 2**32-1] 的 int；注意 u32 返回域里 x > 2^31 的非二次幂
    真解 2^32 无法表示，C 核心返回 0 作溢出标记；完整域请用 next_pow2。
    """
    if isinstance(x, bool):
        x = int(x)
    if not isinstance(x, int):
        raise TypeError("next_pow2_u32 的输入必须是 int，得到 %r" % type(x).__name__)
    if x < 0 or x > 0xFFFFFFFF:
        raise ValueError("next_pow2_u32 只接受 0..2^32-1，得到 %r" % x)
    return _LIB.p4_next_pow2(x)


def next_pow2(x):
    """不小于给定值的最小二次幂（题目入口）。

    五项契约缺一不可：
      - 结果是不小于 x 的最小二次幂（65 -> 128，而不是 64）；
      - x == 1 返回 1；
      - x 本身是二次幂时返回它本身（64 -> 64、128 -> 128）；
      - x == 0 返回 1；
      - O(1) 前导零实现，单次与一千万次批量均满足性能预算（见
        bench/bench_next_pow2.py 与 artifacts/next_pow2_acceptance.md）。
    例：next_pow2(64) == 64、next_pow2(65) == 128、next_pow2(127) == 128、
        next_pow2(0) == 1。

    0 <= x <= 2**63-1 走 C 的 int64 实现；更大的 Python 整数用任意精度
    位长兜底，数学契约不变。负数不在题目域内，抛 ValueError。
    """
    if isinstance(x, bool):
        x = int(x)
    if not isinstance(x, int):
        raise TypeError("next_pow2 的输入必须是 int，得到 %r" % type(x).__name__)
    if x < 0:
        raise ValueError("next_pow2 拒绝负数输入（题目域为非负整数）: %r" % x)
    if x <= 0x7FFFFFFFFFFFFFFF:
        out = _U64()
        rc = _LIB.p4_next_pow2_i64(x, ctypes.byref(out))
        if rc != 0:
            raise RuntimeError("p4_next_pow2_i64 失败，返回码 %d，输入 %r" % (rc, x))
        return out.value
    # 任意精度参考口径：ceil_pow2(x) = 1 << (x-1).bit_length()（x>=1）；x==0 -> 1
    return 1 if x == 0 else 1 << (x - 1).bit_length()


def _as_u32_array(a, name):
    if not isinstance(a, array) or a.typecode != "I":
        raise TypeError("%s 必须是 array('I')（连续的 32 位无符号整数缓冲）" % name)
    return a


def next_pow2_batch(a, out=None):
    """对一整个 array('I') 批量求 ceil pow2，整批只发生一次 ctypes 调用。

    a   : array('I')，输入非负 32 位整数；
    out : 可选的预分配同长度 array('I')；不传则新建，可复用以避免重复分配。
    返回 out。语义与 p4_next_pow2_u32 一致：0 -> 1、1 -> 1、64 -> 64、
    65 -> 128、127 -> 128。
    """
    _as_u32_array(a, "a")
    n = len(a)
    if out is None:
        out = array("I", [0]) * n
    else:
        _as_u32_array(out, "out")
        if len(out) != n:
            raise ValueError("out 长度必须与输入一致：%d != %d" % (len(out), n))
    if n:
        _LIB.p4_next_pow2_batch((_U32 * n).from_buffer(a),
                                (_U32 * n).from_buffer(out), n)
    return out
