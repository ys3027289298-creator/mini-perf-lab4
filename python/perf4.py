# -*- coding: utf-8 -*-
"""ctypes 绑定。

字节序快路径（bswap32）：
- ``bswap32(x)``          单值，一次 ctypes ABI 调用（内核是单条 bswap）；
- ``bswap32_bytes(data)``  bytes-like -> 新 bytes，整段一次 C 批量翻转；
- ``bswap32_inplace(buf)`` bytearray / 可写 memoryview / array('I') 原地批量翻转；
- ``bswap32_slow_py(x)``   纯 Python 四路掩码参考实现，也是“逐条调用”时代的慢基线。

百万级数据不要逐值调用 ``bswap32``——每次 ctypes 封送本身有约百纳秒开销；
应把整段缓冲区交给 ``bswap32_bytes`` / ``bswap32_inplace``，一次调用处理完。
"""
import array as _array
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

# ---- 32 位字节序快路径 ----
_LIB.p4_bswap32.argtypes = [_U]; _LIB.p4_bswap32.restype = _U
_LIB.p4_bswap32_bytes_inplace.argtypes = [ctypes.c_void_p, _SZ]
_LIB.p4_bswap32_bytes_inplace.restype = ctypes.c_int
_LIB.p4_bswap32_bytes_copy.argtypes = [_CP, _SZ, ctypes.c_void_p]
_LIB.p4_bswap32_bytes_copy.restype = ctypes.c_int
_LIB.p4_bswap32_fast_path.argtypes = []; _LIB.p4_bswap32_fast_path.restype = ctypes.c_int


def popcount(x): return _LIB.p4_popcount(x)
def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)


def bswap32(x):
    """翻转单个 32 位无符号整数的字节序（0x11223344 -> 0x44332211）。"""
    return _LIB.p4_bswap32(ctypes.c_uint(x & 0xFFFFFFFF))


def bswap32_fast_path():
    """C 批量内核是否启用了 SSSE3 SIMD 分派。"""
    return bool(_LIB.p4_bswap32_fast_path())


def bswap32_slow_py(x):
    """纯 Python 四路掩码实现：正确性参考，也是逐条调用的慢基线。"""
    x &= 0xFFFFFFFF
    return (((x & 0x000000FF) << 24) | ((x & 0x0000FF00) << 8)
            | ((x & 0x00FF0000) >> 8) | ((x & 0xFF000000) >> 24)) & 0xFFFFFFFF


def _check_len(n):
    if n == 0:
        return
    if n % 4 != 0:
        raise ValueError("bswap32 缓冲区长度必须是 4 的倍数，实际 %d 字节" % n)


def bswap32_bytes(data):
    """把 bytes/bytearray/memoryview/array 按每 4 字节一组翻转，返回新的 bytes。

    一次 ctypes 调用完成“融合拷贝翻转”（C 内核一遍读一遍写），原对象不被
    修改；Python 侧只在最后把输出 bytearray 拷成 bytes。转换后的字节流即
    大端（网络序）表示，可直接序列化发送。
    """
    if isinstance(data, bytes):
        raw = data
    elif isinstance(data, (bytearray, memoryview, _array.array)):
        raw = bytes(data)
    else:
        raise TypeError("data 必须是 bytes/bytearray/memoryview/array，得到 %r"
                        % type(data).__name__)
    n = len(raw)
    _check_len(n)
    if n == 0:
        return b""
    out = bytearray(n)
    out_arr = (ctypes.c_ubyte * n).from_buffer(out)
    rc = _LIB.p4_bswap32_bytes_copy(raw, n, ctypes.addressof(out_arr))
    if rc != 0:
        raise RuntimeError("p4_bswap32_bytes_copy 失败，返回码 %d" % rc)
    return bytes(out)


def bswap32_copy_into(src, dst):
    """把 src 按每 4 字节一组翻转后写入已分配的可写缓冲区 dst，返回字节数。

    与 :func:`bswap32_bytes` 不同，这里不在 Python 侧分配结果对象，适合
    复用输出缓冲的批量流水线（一次 C 融合拷贝翻转，无逐值封送）。
    ``src`` 为 bytes/bytearray/memoryview/array，``dst`` 为等长的
    bytearray / 可写 memoryview / array('I')；长度都必须是 4 的倍数。
    """
    if isinstance(src, bytes):
        src_buf = src
    else:
        src_buf = bytes(src)
    n = len(src_buf)
    _check_len(n)
    if n == 0:
        return 0

    if isinstance(dst, bytearray):
        if len(dst) != n:
            raise ValueError("dst 长度 %d 与 src %d 不一致" % (len(dst), n))
        dst_arr = (ctypes.c_ubyte * n).from_buffer(dst)
        dst_ptr = ctypes.addressof(dst_arr)
    elif isinstance(dst, memoryview):
        if dst.readonly or not dst.contiguous or dst.nbytes != n:
            raise ValueError("dst 必须是等长、连续、可写的 memoryview")
        dst_arr = (ctypes.c_ubyte * n).from_buffer(dst)
        dst_ptr = ctypes.addressof(dst_arr)
    elif isinstance(dst, _array.array):
        if dst.itemsize != 4 or len(dst) * 4 != n:
            raise ValueError("dst 必须是等长的 array('I')")
        dst_arr = (ctypes.c_ubyte * n).from_buffer(dst)
        dst_ptr = ctypes.addressof(dst_arr)
    else:
        raise TypeError("dst 必须是 bytearray/可写 memoryview/array.array，得到 %r"
                        % type(dst).__name__)

    rc = _LIB.p4_bswap32_bytes_copy(src_buf, n, dst_ptr)
    if rc != 0:
        raise RuntimeError("p4_bswap32_bytes_copy 失败，返回码 %d" % rc)
    return n


def bswap32_inplace(buf):
    """对连续可写缓冲区原地批量翻转，返回 buf 本身。

    支持 bytearray、可写 memoryview（字节或 array('I') 视图）、array.array。
    全程只有一次 C 调用，不做逐值封送。
    """
    if isinstance(buf, bytearray):
        n = len(buf)
        _check_len(n)
        if n:
            arr = (ctypes.c_ubyte * n).from_buffer(buf)
            rc = _LIB.p4_bswap32_bytes_inplace(ctypes.addressof(arr), n)
            if rc != 0:
                raise RuntimeError("p4_bswap32_bytes_inplace 失败，返回码 %d" % rc)
        return buf

    if isinstance(buf, memoryview):
        if buf.readonly or not buf.contiguous:
            raise ValueError("需要连续且可写的 memoryview")
        n = buf.nbytes
        _check_len(n)
        if n:
            arr = (ctypes.c_ubyte * n).from_buffer(buf)
            rc = _LIB.p4_bswap32_bytes_inplace(ctypes.addressof(arr), n)
            if rc != 0:
                raise RuntimeError("p4_bswap32_bytes_inplace 失败，返回码 %d" % rc)
        return buf

    if isinstance(buf, _array.array):
        if buf.itemsize != 4:
            raise ValueError("array 的 itemsize 必须为 4（32 位字），实际 %d"
                             % buf.itemsize)
        n = len(buf) * 4
        _check_len(n)
        if n:
            arr = (ctypes.c_ubyte * n).from_buffer(buf)
            rc = _LIB.p4_bswap32_bytes_inplace(ctypes.addressof(arr), n)
            if rc != 0:
                raise RuntimeError("p4_bswap32_bytes_inplace 失败，返回码 %d" % rc)
        return buf

    raise TypeError("不支持的缓冲区类型 %r（支持 bytearray/memoryview/array.array）"
                   % type(buf).__name__)


def bswap32_array_words(words):
    """把整数可迭代对象收进 array('I')，原地批量翻转后返回该 array。"""
    a = _array.array("I", words)
    if a.itemsize != 4:
        raise RuntimeError("本平台 array('I') itemsize=%d，不是 32 位" % a.itemsize)
    return bswap32_inplace(a)
