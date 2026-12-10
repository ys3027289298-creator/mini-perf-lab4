# -*- coding: utf-8 -*-
"""ctypes 绑定。

标量接口每次调用过一次封送（保留作基线）；
批量接口 clz_batch 让整批整数只过一次封送：
输入/输出都是连续内存（array('I')），C 侧单遍写满输出缓冲，
Python 不再搬运任何返回值。
"""
import ctypes
import os
from array import array

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

# 优先用 fast（硬件 lzcnt + O3），退回 plain（可移植 bsr 序列）。
_LIB = None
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
_CP = ctypes.c_char_p
_SZ = ctypes.c_size_t
_PU = ctypes.POINTER(_U32)

_LIB.p4_popcount.argtypes = [_U]; _LIB.p4_popcount.restype = ctypes.c_uint
_LIB.p4_clz.argtypes = [_U]; _LIB.p4_clz.restype = ctypes.c_uint
_LIB.p4_crc32.argtypes = [_CP, _SZ]; _LIB.p4_crc32.restype = _U
_LIB.p4_crc32_slow.argtypes = [_CP, _SZ]; _LIB.p4_crc32_slow.restype = _U
_LIB.p4_adler32.argtypes = [_CP, _SZ]; _LIB.p4_adler32.restype = _U
_LIB.p4_bitmap_count.argtypes = [_CP, _SZ]; _LIB.p4_bitmap_count.restype = _SZ
_LIB.p4_reverse_bits.argtypes = [_U]; _LIB.p4_reverse_bits.restype = _U
_LIB.p4_swap16.argtypes = [_U]; _LIB.p4_swap16.restype = _U

# 批量：两个连续缓冲 + 元素数，整批一次调用。返回元素数。
_LIB.p4_clz_batch.argtypes = [_PU, _PU, _SZ]
_LIB.p4_clz_batch.restype = _SZ


def popcount(x): return _LIB.p4_popcount(x)
def clz(x):
    """逐条封送的标量前导零，仅用于基线对照。"""
    return _LIB.p4_clz(x)


def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)


def _as_u32_array(a, name):
    if not isinstance(a, array) or a.typecode != "I":
        raise TypeError("%s 必须是 array('I')（连续的 32 位无符号整数缓冲）" % name)
    return a


def clz_batch(a, out=None):
    """对一整个 array('I') 批量求前导零。

    整批只发生一次 ctypes 调用（入站输入缓冲 + 出站输出缓冲，即两次封送），
    C 侧直接写满 out，无逐元素返回值搬运。

    参数
    ----
    a   : array('I')，输入整数。
    out : 可选，预分配的同长度 array('I')；不传则新建。
           传入可复用以避免每批重新分配（服务端热路径建议复用）。
    返回
    ----
    out，长度与 a 相同；0 的前导零为 32。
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
        _LIB.p4_clz_batch((_U32 * n).from_buffer(a),
                          (_U32 * n).from_buffer(out), n)
    return out
