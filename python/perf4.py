# -*- coding: utf-8 -*-
"""ctypes 绑定。

位图统计热路径在 C 侧（src/perf4.c）：运行时分派 AVX-512 VPOPCNTDQ /
硬件 POPCNT / SWAR，整块位图一次 ctypes 调用、按指针零拷贝传入，
Python 侧不做整图复制、不分块逐位调用。
"""
import ctypes
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

_LIB_PATH = os.environ.get("PERF4_LIB")
if not _LIB_PATH:
    for cand in (os.path.join(_ROOT, "build", "plain", "libperf4.so"),
                 os.path.join(_ROOT, "build", "asan", "libperf4.so")):
        if os.path.exists(cand):
            _LIB_PATH = cand
            break
if not _LIB_PATH or not os.path.exists(_LIB_PATH):
    raise RuntimeError("找不到 libperf4.so，先跑 make")

_LIB = ctypes.CDLL(_LIB_PATH)
# 同一动态库的第二个句柄：用于 c_void_p 指针签名（bytearray/memoryview/ctypes 数组）。
_LIBP = ctypes.CDLL(_LIB_PATH)

_U = ctypes.c_uint
_U64 = ctypes.c_uint64
_CP = ctypes.c_char_p
_VP = ctypes.c_void_p
_SZ = ctypes.c_size_t

_LIB.p4_popcount.argtypes = [_U]; _LIB.p4_popcount.restype = ctypes.c_uint
_LIB.p4_crc32.argtypes = [_CP, _SZ]; _LIB.p4_crc32.restype = _U
_LIB.p4_crc32_slow.argtypes = [_CP, _SZ]; _LIB.p4_crc32_slow.restype = _U
_LIB.p4_adler32.argtypes = [_CP, _SZ]; _LIB.p4_adler32.restype = _U
# 规范入口 p4_bitmap_count 已是快速实现；c_char_p 对 bytes 直接传内部缓冲指针（零拷贝）。
_LIB.p4_bitmap_count.argtypes = [_CP, _SZ]; _LIB.p4_bitmap_count.restype = _SZ
_LIB.p4_bitmap_count_fast.argtypes = [_CP, _SZ]; _LIB.p4_bitmap_count_fast.restype = _SZ
_LIB.p4_bitmap_count_slow.argtypes = [_CP, _SZ]; _LIB.p4_bitmap_count_slow.restype = _SZ
_LIB.p4_bitmap_count_calls.argtypes = []; _LIB.p4_bitmap_count_calls.restype = _U64
_LIB.p4_reverse_bits.argtypes = [_U]; _LIB.p4_reverse_bits.restype = _U
_LIB.p4_swap16.argtypes = [_U]; _LIB.p4_swap16.restype = _U

# 指针签名版本：调用方自行保证指针指向至少 ceil(nbits/8) 字节的可读缓冲。
_LIBP.p4_bitmap_count.argtypes = [_VP, _SZ]; _LIBP.p4_bitmap_count.restype = _SZ
_LIBP.p4_bitmap_count_fast.argtypes = [_VP, _SZ]; _LIBP.p4_bitmap_count_fast.restype = _SZ


def popcount(x): return _LIB.p4_popcount(x)
def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))


def bitmap_count(bm, nbits):
    """统计 LSB-first 打包位图中置位位数（快速路径，一次 FFI 调用）。

    接受 bytes（c_char_p 直接传内部缓冲指针，零拷贝）以及
    bytearray / memoryview / ctypes 数组（取裸指针，from_buffer 共享内存）。
    所有类型最终进入同一个 C 规范入口 ``p4_bitmap_count``。
    """
    ptr, keepalive = _native_pointer(bm)
    if ptr is None:  # bytes：c_char_p 直接指向 bytes 内部缓冲
        return _LIB.p4_bitmap_count(keepalive, nbits)
    return _LIBP.p4_bitmap_count(ptr, nbits)


def bitmap_count_fast(bm, nbits):
    """显式快速分派入口（与 bitmap_count 同一实现）。"""
    return _LIB.p4_bitmap_count_fast(bm, nbits)


def bitmap_count_slow(bm, nbits):
    """仓库原始逐位实现，仅用于正确性对照与提速基线。"""
    return _LIB.p4_bitmap_count_slow(bm, nbits)


def ffi_call_count():
    """规范入口 p4_bitmap_count 被 C 侧进入的累计次数（封送/调用审计）。"""
    return int(_LIB.p4_bitmap_count_calls())


def _native_pointer(bm):
    """返回 (ptr, keepalive)：把缓冲区对象映射为裸指针。

    可写缓冲区用 ctypes from_buffer 与源内存共享（零拷贝）；只读 bytes
    直接返回其自身，由 c_char_p 路径传内部缓冲指针。keepalive 必须在
    原生调用期间持有，防止临时数组被回收。
    """
    if isinstance(bm, bytes):
        return None, bm
    if isinstance(bm, ctypes.Array):
        return ctypes.addressof(bm), bm
    if isinstance(bm, bytearray):
        arr = (ctypes.c_ubyte * len(bm)).from_buffer(bm)
        return ctypes.addressof(arr), arr
    if isinstance(bm, memoryview):
        mv = bm
        if mv.format != "B" or mv.itemsize != 1:
            mv = mv.cast("B")
        if not mv.c_contiguous:
            mv = mv.cast("B", (mv.nbytes,))
        if isinstance(mv.obj, bytes):
            return None, mv.obj
        arr = (ctypes.c_ubyte * mv.nbytes).from_buffer(mv)
        return ctypes.addressof(arr), arr
    raise TypeError("不支持的位图类型: %r" % type(bm))


def count_bits(bm, nbits=None):
    """账目路径使用的零拷贝便捷入口。

    接受 bytes / bytearray / memoryview / ctypes 数组；nbits 缺省为
    字节数 * 8。整块位图只发起一次原生统计调用。
    """
    if nbits is None:
        nbits = memoryview(bm).nbytes * 8
    return bitmap_count(bm, nbits)


def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)
