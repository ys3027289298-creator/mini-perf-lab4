# -*- coding: utf-8 -*-
"""ctypes 绑定。"""
import ctypes
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_LIB = None
for cand in (os.path.join(_ROOT, "build", "plain", "libperf4.so"),
             os.path.join(_ROOT, "build", "asan", "libperf4.so")):
    if os.path.exists(cand):
        _LIB = ctypes.CDLL(cand)
        break
if _LIB is None:
    raise RuntimeError("找不到 libperf4.so，先跑 make")

_U = ctypes.c_uint
_CP = ctypes.c_char_p
_SZ = ctypes.c_size_t

_LIB.p4_popcount.argtypes = [_U]; _LIB.p4_popcount.restype = ctypes.c_uint
_LIB.p4_crc32.argtypes = [_CP, _SZ]; _LIB.p4_crc32.restype = _U
_LIB.p4_crc32_slow.argtypes = [_CP, _SZ]; _LIB.p4_crc32_slow.restype = _U
_LIB.p4_adler32.argtypes = [_CP, _SZ]; _LIB.p4_adler32.restype = _U
_LIB.p4_bitmap_count.argtypes = [_CP, _SZ]; _LIB.p4_bitmap_count.restype = _SZ
_LIB.p4_reverse_bits.argtypes = [_U]; _LIB.p4_reverse_bits.restype = _U
_LIB.p4_swap16.argtypes = [_U]; _LIB.p4_swap16.restype = _U
_LIB.p4_bitmap_pext.argtypes = [_CP, _CP, ctypes.c_void_p, _SZ]
_LIB.p4_bitmap_pext.restype = _SZ


def popcount(x): return _LIB.p4_popcount(x)
def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)


def bitmap_pext(data, mask, nbits=None):
    """PEXT 式位图压缩：mask 为 1 的位按先后抽出、压紧到输出低位。

    data/mask 为等长 bytes；nbits 默认为 8*len(mask)。
    返回 (out_bytes, ones)，out_bytes 与输入等长、尾部清零。
    """
    if len(data) != len(mask):
        raise ValueError("data 与 mask 必须等长")
    if nbits is None:
        nbits = len(mask) * 8
    if nbits > len(mask) * 8:
        raise ValueError("nbits 超出缓冲长度")
    out = ctypes.create_string_buffer(len(mask))
    ones = _LIB.p4_bitmap_pext(data, mask, out, nbits)
    return out.raw, ones
