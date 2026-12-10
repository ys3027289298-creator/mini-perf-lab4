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

# ---- 批量变长编码（第三批）----
_LIB.p4_varint_bound.argtypes = [_SZ]; _LIB.p4_varint_bound.restype = _SZ
_LIB.p4_varint_encode_batch.argtypes = [ctypes.c_void_p, _SZ, ctypes.c_void_p, _SZ]
_LIB.p4_varint_encode_batch.restype = _SZ
_LIB.p4_varint_decode_batch.argtypes = [ctypes.c_void_p, _SZ, ctypes.c_void_p, _SZ]
_LIB.p4_varint_decode_batch.restype = _SZ
_LIB.p4_varint_count_terms.argtypes = [ctypes.c_void_p, _SZ]; _LIB.p4_varint_count_terms.restype = _SZ
_LIB.p4_zigzag_encode_batch.argtypes = [ctypes.c_void_p, _SZ, ctypes.c_void_p, _SZ]
_LIB.p4_zigzag_encode_batch.restype = _SZ
_LIB.p4_zigzag_decode_batch.argtypes = [ctypes.c_void_p, _SZ, ctypes.c_void_p, _SZ]
_LIB.p4_zigzag_decode_batch.restype = _SZ
_LIB.p4_varint_encode.argtypes = [ctypes.c_uint64, ctypes.c_void_p, _SZ]
_LIB.p4_varint_encode.restype = _SZ
_LIB.p4_varint_decode.argtypes = [ctypes.c_void_p, _SZ, ctypes.POINTER(ctypes.c_uint64)]
_LIB.p4_varint_decode.restype = _SZ
_LIB.p4_zigzag_encode.argtypes = [ctypes.c_int64]
_LIB.p4_zigzag_encode.restype = ctypes.c_uint64
_LIB.p4_zigzag_decode.argtypes = [ctypes.c_uint64]
_LIB.p4_zigzag_decode.restype = ctypes.c_int64
_SIZE_MAX = ctypes.c_size_t(-1).value


def popcount(x): return _LIB.p4_popcount(x)
def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)


def varint_encode_one(v):
    """单值 LEB128，返回 bytes（与 C p4_varint_encode 同格式，最多 10 字节）。"""
    buf = ctypes.create_string_buffer(10)
    n = _LIB.p4_varint_encode(ctypes.c_uint64(v), buf, 10)
    return buf.raw[:n] if n else b""


def varint_decode_one(b, pos=0):
    """从 b[pos:] 解一个 LEB128，返回 (value, 新位置)；损坏抛 ValueError。"""
    out = ctypes.c_uint64(0)
    n = _LIB.p4_varint_decode(b[pos:], len(b) - pos, ctypes.byref(out))
    if n == 0:
        raise ValueError("varint 解码失败")
    return out.value, pos + n


def zigzag_encode(v): return _LIB.p4_zigzag_encode(v)
def zigzag_decode(v): return _LIB.p4_zigzag_decode(v)
