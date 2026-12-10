# -*- coding: utf-8 -*-
"""ctypes 绑定。"""
import ctypes
import glob
import importlib.util
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_LIB = None
for cand in (os.path.join(_ROOT, "build", "plain", "libperf4.so"),
             os.path.join(_ROOT, "build", "asan", "libperf4.so")):
    if os.path.exists(cand):
        _LIB = ctypes.CDLL(cand)
        break

# C 扩展优先（省掉 ctypes 封送）；没有就用 ctypes 回退
_ext = None
for cand in sorted(glob.glob(os.path.join(_ROOT, "build", "*", "perf4ext*.so"))):
    spec = importlib.util.spec_from_file_location("perf4ext", cand)
    _ext = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(_ext)
    break

if _LIB is None and _ext is None:
    raise RuntimeError("找不到 libperf4.so，先跑 make")

_U = ctypes.c_uint
_CP = ctypes.c_char_p
_SZ = ctypes.c_size_t

if _LIB is not None:
    _LIB.p4_popcount.argtypes = [_U]; _LIB.p4_popcount.restype = ctypes.c_uint
    _LIB.p4_crc32.argtypes = [_CP, _SZ]; _LIB.p4_crc32.restype = _U
    _LIB.p4_crc32_slow.argtypes = [_CP, _SZ]; _LIB.p4_crc32_slow.restype = _U
    _LIB.p4_adler32.argtypes = [_CP, _SZ]; _LIB.p4_adler32.restype = _U
    _LIB.p4_bitmap_count.argtypes = [_CP, _SZ]; _LIB.p4_bitmap_count.restype = _SZ
    _LIB.p4_reverse_bits.argtypes = [_U]; _LIB.p4_reverse_bits.restype = _U
    _LIB.p4_swap16.argtypes = [_U]; _LIB.p4_swap16.restype = _U
    _LIB.p4_base32_encode.argtypes = [_CP, _SZ, _CP, _SZ]; _LIB.p4_base32_encode.restype = _SZ

# 直接建定长 bytes 让 C 原地写：一次分配、零拷贝，峰值内存 = 输出本身
_Bytes_New = ctypes.pythonapi.PyBytes_FromStringAndSize
_Bytes_New.argtypes = [ctypes.c_void_p, ctypes.c_ssize_t]
_Bytes_New.restype = ctypes.py_object


def popcount(x): return _LIB.p4_popcount(x)
def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)


def base32_encode(data):
    """RFC 4648 Base32（带 '=' 填充），返回 bytes，与 base64.b32encode 一致。"""
    n = len(data)
    out = _Bytes_New(None, (n + 4) // 5 * 8)
    _LIB.p4_base32_encode(data, n, out, len(out))
    return out


if _ext is not None:
    base32_encode = _ext.b32encode
