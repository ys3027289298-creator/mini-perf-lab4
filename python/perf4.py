# -*- coding: utf-8 -*-
"""ctypes 绑定。

32 位 ZigZag（有符号 -> 无符号）：
- ``zz32_encode(v)``         单值，一次 ctypes ABI 调用；
- ``zz32_decode(u)``         单值解码；
- ``zz32_encode_batch(a)``   整批一次调用，返回 array('I')；
- ``zz32_encode_inplace(a)`` 原地编码，a 为 array('I') 可写缓冲；
- ``zz32_decode_batch(...)`` 整批解码回 array('i')；
- ``zz32_slow_py_encode``    纯 Python 参考实现（逐条时代的慢基线）。

百万级数据不要逐值调用 ``zz32_encode``：每次 ctypes 封送约百纳秒，
批量接口整段只封送一次。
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

# ---- 32 位 ZigZag：有符号 <-> 无符号 ----
_LIB.p4_zz32_encode.argtypes = [ctypes.c_int32]
_LIB.p4_zz32_encode.restype = ctypes.c_uint32
_LIB.p4_zz32_decode.argtypes = [ctypes.c_uint32]
_LIB.p4_zz32_decode.restype = ctypes.c_int32
_LIB.p4_zz32_encode32_batch.argtypes = [
    ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_uint32), _SZ]
_LIB.p4_zz32_encode32_batch.restype = ctypes.c_int
_LIB.p4_zz32_decode32_batch.argtypes = [
    ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_int32), _SZ]
_LIB.p4_zz32_decode32_batch.restype = ctypes.c_int
_LIB.p4_zz32_encode32_inplace.argtypes = [ctypes.POINTER(ctypes.c_uint32), _SZ]
_LIB.p4_zz32_encode32_inplace.restype = ctypes.c_int
_LIB.p4_zz32_fast_path.argtypes = []
_LIB.p4_zz32_fast_path.restype = ctypes.c_int
_LIB.p4_zz32_fast_path_name.argtypes = []
_LIB.p4_zz32_fast_path_name.restype = ctypes.c_char_p


def popcount(x): return _LIB.p4_popcount(x)
def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)


# ================= 32 位 ZigZag 编解码 =================
def zz32_encode(v):
    """把单个 int32 有符号数编成 uint32（ZigZag32）。

    0 -> 0, -1 -> 1, 1 -> 2, INT32_MIN(-2147483648) -> 0xFFFFFFFF。
    负数编出来落在正区间，不再是负值。
    """
    return _LIB.p4_zz32_encode(ctypes.c_int32(int(v)))


def zz32_decode(u):
    """把单个 uint32 无符号数解回 int32：0 -> 0, 1 -> -1, 2 -> 1。"""
    return _LIB.p4_zz32_decode(ctypes.c_uint32(int(u) & 0xFFFFFFFF))


def zz32_fast_path():
    """C 批量内核的运行时快路径等级：0=scalar, 2=avx2, 5=avx512f。"""
    return _LIB.p4_zz32_fast_path()


def zz32_fast_path_name():
    """快路径名称：'scalar' / 'avx2' / 'avx512f'。"""
    return _LIB.p4_zz32_fast_path_name().decode("ascii")


def zz32_slow_py_encode(v):
    """纯 Python 规范参考实现：((v & 0xFFFFFFFF) << 1) ^ 符号掩码。"""
    u = int(v) & 0xFFFFFFFF
    return ((u << 1) ^ (0 - (u >> 31))) & 0xFFFFFFFF


def zz32_slow_py_decode(u):
    """纯 Python 规范参考实现（按 32 位有符号重解释）。"""
    u = int(u) & 0xFFFFFFFF
    return ctypes.c_int32((u >> 1) ^ (0 - (u & 1))).value


def _i32_input(values):
    """把输入整理成 (ctypes c_int32 数组, n)。

    array('i') 与可写缓冲零拷贝；bytes / 只读 memoryview 复制一次；
    普通整数可迭代对象收进 array('i')。
    """
    if isinstance(values, _array.array):
        if values.typecode != "i" or values.itemsize != 4:
            raise TypeError("array 输入必须是 array('i')（itemsize=4），"
                            "实际 typecode=%r itemsize=%d"
                            % (values.typecode, values.itemsize))
        n = len(values)
        carr = (ctypes.c_int32 * n).from_buffer(values) if n else None
        return carr, n
    if isinstance(values, memoryview):
        if values.nbytes % 4 != 0:
            raise ValueError("memoryview 字节数必须是 4 的倍数，实际 %d" % values.nbytes)
        n = values.nbytes // 4
        if n == 0:
            return None, 0
        if values.readonly:
            carr = (ctypes.c_int32 * n).from_buffer_copy(values.tobytes())
        else:
            carr = (ctypes.c_int32 * n).from_buffer(values)
        return carr, n
    if isinstance(values, (bytes, bytearray)):
        if len(values) % 4 != 0:
            raise ValueError("字节缓冲长度必须是 4 的倍数，实际 %d" % len(values))
        n = len(values) // 4
        if n == 0:
            return None, 0
        if isinstance(values, bytes):
            carr = (ctypes.c_int32 * n).from_buffer_copy(values)
        else:
            carr = (ctypes.c_int32 * n).from_buffer(values)
        return carr, n
    if isinstance(values, str):
        raise TypeError("不支持字符串作为二进制缓冲，"
                        "请传 array('i')/bytes/bytearray/memoryview")
    a = _array.array("i", values)
    if a.itemsize != 4:
        raise RuntimeError("本平台 array('i') itemsize=%d，不是 32 位" % a.itemsize)
    n = len(a)
    carr = (ctypes.c_int32 * n).from_buffer(a) if n else None
    return carr, n


def zz32_encode_batch(values, out=None):
    """整批 ZigZag32 编码，一次 ctypes 调用处理完，返回 array('I')。

    ``values`` 可为 array('i')、bytes/bytearray/memoryview（长度为 4 的倍数）
    或 int32 整数可迭代对象。传入预分配的 ``out``（等长 array('I')）时
    直接写入并返回它，便于基准复用、零额外分配。
    """
    carr, n = _i32_input(values)
    if out is None:
        out = _array.array("I", [0]) * n
    elif not isinstance(out, _array.array) or out.typecode != "I" or out.itemsize != 4:
        raise TypeError("out 必须是 itemsize=4 的 array('I')")
    elif len(out) != n:
        raise ValueError("out 长度 %d 与输入值个数 %d 不一致" % (len(out), n))
    if n:
        oarr = (ctypes.c_uint32 * n).from_buffer(out)
        rc = _LIB.p4_zz32_encode32_batch(carr, oarr, n)
        if rc != 0:
            raise RuntimeError("p4_zz32_encode32_batch 失败，返回码 %d" % rc)
    return out


def zz32_encode_inplace(buf):
    """原地编码：array('I') 缓冲里的 int32 位模式就地换成编码值，返回同一对象。"""
    if not isinstance(buf, _array.array) or buf.typecode != "I" or buf.itemsize != 4:
        raise TypeError("buf 必须是 itemsize=4 的 array('I')")
    n = len(buf)
    if n:
        carr = (ctypes.c_uint32 * n).from_buffer(buf)
        rc = _LIB.p4_zz32_encode32_inplace(carr, n)
        if rc != 0:
            raise RuntimeError("p4_zz32_encode32_inplace 失败，返回码 %d" % rc)
    return buf


def zz32_decode_batch(values, out=None):
    """整批 ZigZag32 解码，一次 ctypes 调用处理完，返回 array('i')。

    ``values`` 为编码后的 array('I')/bytes/可写缓冲或整数可迭代对象。
    """
    if isinstance(values, _array.array):
        if values.typecode != "I" or values.itemsize != 4:
            raise TypeError("array 输入必须是 array('I')（itemsize=4）")
        n = len(values)
        carr = (ctypes.c_uint32 * n).from_buffer(values) if n else None
    elif isinstance(values, memoryview):
        if values.nbytes % 4 != 0:
            raise ValueError("memoryview 字节数必须是 4 的倍数")
        n = values.nbytes // 4
        carr = None
        if n:
            carr = ((ctypes.c_uint32 * n).from_buffer_copy(values.tobytes())
                    if values.readonly else (ctypes.c_uint32 * n).from_buffer(values))
    elif isinstance(values, (bytes, bytearray)):
        if len(values) % 4 != 0:
            raise ValueError("字节缓冲长度必须是 4 的倍数")
        n = len(values) // 4
        carr = None
        if n:
            carr = ((ctypes.c_uint32 * n).from_buffer_copy(values)
                    if isinstance(values, bytes)
                    else (ctypes.c_uint32 * n).from_buffer(values))
    elif isinstance(values, str):
        raise TypeError("不支持字符串作为二进制缓冲")
    else:
        a = _array.array("I", values)
        n = len(a)
        carr = (ctypes.c_uint32 * n).from_buffer(a) if n else None
    if out is None:
        out = _array.array("i", [0]) * n
    elif not isinstance(out, _array.array) or out.typecode != "i" or out.itemsize != 4:
        raise TypeError("out 必须是 itemsize=4 的 array('i')")
    elif len(out) != n:
        raise ValueError("out 长度 %d 与输入值个数 %d 不一致" % (len(out), n))
    if n:
        oarr = (ctypes.c_int32 * n).from_buffer(out)
        rc = _LIB.p4_zz32_decode32_batch(carr, oarr, n)
        if rc != 0:
            raise RuntimeError("p4_zz32_decode32_batch 失败，返回码 %d" % rc)
    return out
