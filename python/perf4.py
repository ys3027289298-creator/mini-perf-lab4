# -*- coding: utf-8 -*-
"""ctypes 绑定。

标量接口每次调用过一次封送（保留作基线）。
floor_pow2 是题目要求的“不大于给定值的最大二次幂”入口：
Python 侧先做有符号契约校验，负数直接抛 ValueError（对应 C 接口
p4_floor_pow2 返回 -1 的失败约定），非负整数走 C 的 int64 实现。
floor_pow2_batch 让整批 32 位无符号整数只过一次封送，C 侧单遍写满输出缓冲。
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
    raise RuntimeError("找不到 libperf4.so，先跑 make（或 make MODE=fast）")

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

# ---- floor power of two（题目函数） ----
_LIB.p4_bit_floor.argtypes = [_U]; _LIB.p4_bit_floor.restype = _U
_LIB.p4_floor_pow2.argtypes = [_I64, _PU64]; _LIB.p4_floor_pow2.restype = ctypes.c_int
_LIB.p4_bit_floor_batch.argtypes = [_PU32, _PU32, _SZ]; _LIB.p4_bit_floor_batch.restype = _SZ


def popcount(x): return _LIB.p4_popcount(x)
def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)


def bit_floor(x):
    """32 位无符号 floor pow2 标量（逐条封送，基线用途）。

    只接受 [0, 2**32-1] 的 int；负数在无符号 ABI 上会被回绕成无关的大值，
    正是线上采样到的“负数档位结果与给定值无关”的来源，因此这里直接拒绝。
    带负数失败契约的入口请用 floor_pow2。
    """
    if isinstance(x, bool):
        x = int(x)
    if not isinstance(x, int):
        raise TypeError("bit_floor 的输入必须是 int，得到 %r" % type(x).__name__)
    if x < 0 or x > 0xFFFFFFFF:
        raise ValueError("bit_floor 只接受 0..2^32-1，得到 %r；负数请走 floor_pow2" % x)
    return _LIB.p4_bit_floor(x)


def floor_pow2(x):
    """不大于给定值的最大二次幂。

    契约（五条缺一不可）：
      - 结果始终 <= x；
      - x 是二次幂时返回 x 本身（64 -> 64）；
      - x == 0 返回 0；
      - x == 1 返回 1；
      - x < 0 视为失败，抛 ValueError（C 侧 p4_floor_pow2 返回 -1）。
    例：floor_pow2(63) == 32（旧的向上取整路径会错误地给 64）。

    0 <= x <= 2**63-1 走 C 的 O(1) 前导零实现；更大的 Python 整数用
    任意精度位长兜底，数学契约不变。
    """
    if isinstance(x, bool):
        x = int(x)
    if not isinstance(x, int):
        raise TypeError("floor_pow2 的输入必须是 int，得到 %r" % type(x).__name__)
    if x < 0:
        raise ValueError("floor_pow2 拒绝负数输入（契约：负数返回失败）: %r" % x)
    if x <= 0x7FFFFFFFFFFFFFFF:
        out = _U64()
        rc = _LIB.p4_floor_pow2(x, ctypes.byref(out))
        if rc != 0:
            raise RuntimeError("p4_floor_pow2 失败，返回码 %d，输入 %r" % (rc, x))
        return out.value
    return 0 if x == 0 else 1 << (x.bit_length() - 1)


def _as_u32_array(a, name):
    if not isinstance(a, array) or a.typecode != "I":
        raise TypeError("%s 必须是 array('I')（连续的 32 位无符号整数缓冲）" % name)
    return a


def floor_pow2_batch(a, out=None):
    """对一整个 array('I') 批量求 floor pow2，整批只发生一次 ctypes 调用。

    a   : array('I')，输入非负 32 位整数（负数请先在标量入口校验/分流）。
    out : 可选，预分配的同长度 array('I')；不传则新建，可复用以避免重复分配。
    返回 out。语义与 bit_floor 逐条一致：0 -> 0、1 -> 1、63 -> 32、64 -> 64。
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
        _LIB.p4_bit_floor_batch((_U32 * n).from_buffer(a),
                                (_U32 * n).from_buffer(out), n)
    return out
