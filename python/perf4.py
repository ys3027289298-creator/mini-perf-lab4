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
_I8P = ctypes.POINTER(ctypes.c_uint8)

_LIB.p4_popcount.argtypes = [_U]; _LIB.p4_popcount.restype = ctypes.c_uint
_LIB.p4_crc32.argtypes = [_CP, _SZ]; _LIB.p4_crc32.restype = _U
_LIB.p4_crc32_slow.argtypes = [_CP, _SZ]; _LIB.p4_crc32_slow.restype = _U
_LIB.p4_adler32.argtypes = [_CP, _SZ]; _LIB.p4_adler32.restype = _U
_LIB.p4_bitmap_count.argtypes = [_CP, _SZ]; _LIB.p4_bitmap_count.restype = _SZ
_LIB.p4_reverse_bits.argtypes = [_U]; _LIB.p4_reverse_bits.restype = _U
_LIB.p4_swap16.argtypes = [_U]; _LIB.p4_swap16.restype = _U

# ---- 快速十六进制解码 ----
# int p4_hex_decode_fast(const char *in, size_t n, uint8_t *out, size_t cap)
_LIB.p4_hex_decode_fast.argtypes = [_CP, _SZ, _I8P, _SZ]
_LIB.p4_hex_decode_fast.restype = ctypes.c_int
_LIB.p4_hex_decode_forced.argtypes = [_CP, _SZ, _I8P, _SZ, ctypes.c_char_p]
_LIB.p4_hex_decode_forced.restype = ctypes.c_int
_LIB.p4_hex_fast_path.argtypes = []
_LIB.p4_hex_fast_path.restype = ctypes.c_char_p
# 慢实现，供对拍
_LIB.p4_hex_decode.argtypes = [_CP, _SZ, _I8P, _SZ]
_LIB.p4_hex_decode.restype = ctypes.c_int
# C 内核计时（纳秒）
_LIB.p4_hex_decode_fast_timed.argtypes = [_CP, _SZ, _I8P, _SZ]
_LIB.p4_hex_decode_fast_timed.restype = ctypes.c_long


def popcount(x): return _LIB.p4_popcount(x)
def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)


def fast_path():
    """返回 C 侧实际命中的解码路径名（avx2 / ssse3 / scalar）。"""
    return _LIB.p4_hex_fast_path().decode("ascii")


def _as_ascii(s):
    """str 走 ASCII 编码（含非 ASCII 字符即视为非法输入，抛 ValueError）；
    bytes/bytearray 原样。"""
    if isinstance(s, str):
        try:
            return s.encode("ascii")
        except UnicodeEncodeError as e:
            raise ValueError("non-ascii input") from e
    return s


def hex_decode_forced(s, path):
    """
    强制走指定 C 路径（scalar/ssse3/avx2），供测试把三条实现都覆盖到。
    成功返回 bytes，路径不被本机支持或输入非法时返回 None。
    """
    try:
        data = _as_ascii(s)
    except ValueError:
        return None
    n = len(data)
    if n & 1:
        return None
    m = n >> 1
    out = (ctypes.c_uint8 * m)()
    rc = _LIB.p4_hex_decode_forced(data, n, out, m, path.encode("ascii"))
    return bytes(out) if rc >= 0 else None


def hex_decode_fast(s):
    """
    快速十六进制解码。整批只过一次封送（输入指针传入 C，输出缓冲由
    ctypes 管理、C 直接写入，回 Python 不做逐字节拷贝）。

    成功返回 bytes；奇数长度或含非十六进制字符返回 None。
    """
    try:
        data = _as_ascii(s)
    except ValueError:
        return None
    n = len(data)
    if n & 1:
        return None
    m = n >> 1
    # m==0 时传空数组指针，C 侧直接返回 0，省一层 Python 分支
    out = (ctypes.c_uint8 * m)()
    if _LIB.p4_hex_decode_fast(data, n, out, m) < 0:
        return None
    # bytes() 从 ctypes 数组一次性初始化：这是结果对象本身，不是额外副本。
    return bytes(out)


def hex_decode_slow(s):
    """慢实现（逐字节函数调用 + 分支校验）的绑定，用于对拍与基线对比。"""
    try:
        data = _as_ascii(s)
    except ValueError:
        return None
    n = len(data)
    if n % 2:
        return None
    m = n // 2
    if m == 0:
        return b""
    out = (ctypes.c_uint8 * m)()
    rc = _LIB.p4_hex_decode(data, n, out, m)
    if rc < 0:
        return None
    return bytes(out)


def hex_decode_into(s, buf):
    """
    零额外分配版本：解码进调用方提供的 bytearray/ctypes 缓冲，复用同一批
    处理的内存，适合服务端大批量循环。返回写入字节数，失败返回 -1。
    """
    try:
        data = _as_ascii(s)
    except ValueError:
        return -1
    n = len(data)
    if n % 2:
        return -1
    m = n // 2
    if m > len(buf):
        return -1
    if m == 0:
        return 0
    rc = _LIB.p4_hex_decode_fast(data, n,
                                 (ctypes.c_uint8 * m).from_buffer(buf), m)
    return rc


def kernel_ns(s):
    """
    返回纯 C 内核耗时（纳秒）与结果是否合法（不含 ctypes 封送开销），
    供基准观察计算时间随输入规模的线性增长。失败返回 (-1, False)。
    """
    try:
        data = _as_ascii(s)
    except ValueError:
        return -1, False
    n = len(data)
    if n % 2:
        return -1, False
    m = n // 2
    out = (ctypes.c_uint8 * m)() if m else None
    ns = _LIB.p4_hex_decode_fast_timed(data, n, out, m)
    return ns, ns >= 0


class ReuseDecoder:
    """
    服务端批处理用：输出缓冲在批次之间复用，不随每次解码重新分配，
    把额外内存压到输出的 10% 以内。解码结果在下一次调用前有效
    （如需持久化，由调用方自行 copy 到写库缓冲）。
    """

    def __init__(self, capacity=0):
        self._buf = bytearray(capacity)

    def decode(self, s):
        """返回 (out_memoryview, nbytes)；失败返回 (None, -1)。"""
        try:
            data = _as_ascii(s)
        except ValueError:
            return None, -1
        n = len(data)
        if n % 2:
            return None, -1
        m = n // 2
        if m > len(self._buf):
            self._buf = bytearray(m)      # 仅在容量不够时增长
        if m == 0:
            return memoryview(self._buf)[:0], 0
        rc = _LIB.p4_hex_decode_fast(
            data, n, (ctypes.c_uint8 * m).from_buffer(self._buf), m)
        if rc < 0:
            return None, -1
        return memoryview(self._buf)[:m], m
