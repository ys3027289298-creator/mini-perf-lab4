# -*- coding: utf-8 -*-
"""ctypes 绑定。"""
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

# ---- 32 位 ZigZag：无符号 -> 有符号批量解码 ----
_LIB.p4_zz32_encode.argtypes = [ctypes.c_int32]; _LIB.p4_zz32_encode.restype = ctypes.c_uint32
_LIB.p4_zz32_decode.argtypes = [ctypes.c_uint32]; _LIB.p4_zz32_decode.restype = ctypes.c_int32
_LIB.p4_zz32_encode32_batch.argtypes = [
    ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_uint32), _SZ]
_LIB.p4_zz32_encode32_batch.restype = ctypes.c_int
_LIB.p4_zz32_decode32_batch.argtypes = [
    ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_int32), _SZ]
_LIB.p4_zz32_decode32_batch.restype = ctypes.c_int
_LIB.p4_zz32_decode32_inplace.argtypes = [ctypes.POINTER(ctypes.c_uint32), _SZ]
_LIB.p4_zz32_decode32_inplace.restype = ctypes.c_int
_LIB.p4_zz32_fast_path.argtypes = []; _LIB.p4_zz32_fast_path.restype = ctypes.c_int
_LIB.p4_zz32_fast_path_name.argtypes = []; _LIB.p4_zz32_fast_path_name.restype = ctypes.c_char_p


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
    """
    return _LIB.p4_zz32_encode(ctypes.c_int32(int(v)))


def zz32_decode(u):
    """把单个 uint32 无符号数解回 int32（ZigZag32）。

    0 -> 0, 1 -> -1, 2 -> 1, 0xFFFFFFFF -> -2147483648（负的一半）。
    """
    return _LIB.p4_zz32_decode(ctypes.c_uint32(int(u) & 0xFFFFFFFF))


def zz32_fast_path():
    """C 批量内核的运行时快路径等级：0=scalar, 2=avx2, 5=avx512f。"""
    return _LIB.p4_zz32_fast_path()


def zz32_fast_path_name():
    """快路径名称：'scalar' / 'avx2' / 'avx512f'。"""
    return _LIB.p4_zz32_fast_path_name().decode("ascii")


def zz32_slow_py_decode(u):
    """纯 Python 规范参考实现，用于测试对照（不做批量加速）。"""
    u &= 0xFFFFFFFF
    return ctypes.c_int32((u >> 1) ^ (0 - (u & 1))).value


def zz32_slow_py_encode(v):
    """纯 Python 规范编码参考实现。"""
    v = int(v)
    u = v & 0xFFFFFFFF
    return ((u << 1) ^ (0 - (u >> 31))) & 0xFFFFFFFF


def _u32_input(values):
    """把输入整理成 (ctypes c_uint32 数组, n)。

    array('I') 与可写缓冲走零拷贝视图；bytes / 只读 memoryview 复制一次；
    普通整数可迭代对象收进 array('I')。
    """
    if isinstance(values, _array.array):
        if values.typecode != "I" or values.itemsize != 4:
            raise TypeError("array 输入必须是 array('I')（itemsize=4），"
                            "实际 typecode=%r itemsize=%d"
                            % (values.typecode, values.itemsize))
        n = len(values)
        carr = (ctypes.c_uint32 * n).from_buffer(values) if n else None
        return carr, n
    if isinstance(values, memoryview):
        if values.nbytes % 4 != 0:
            raise ValueError("memoryview 字节数必须是 4 的倍数，实际 %d" % values.nbytes)
        n = values.nbytes // 4
        if n == 0:
            return None, 0
        if values.readonly:
            carr = (ctypes.c_uint32 * n).from_buffer_copy(values.tobytes())
        else:
            carr = (ctypes.c_uint32 * n).from_buffer(values)
        return carr, n
    if isinstance(values, (bytes, bytearray)):
        if len(values) % 4 != 0:
            raise ValueError("字节缓冲长度必须是 4 的倍数，实际 %d" % len(values))
        n = len(values) // 4
        if n == 0:
            return None, 0
        if isinstance(values, bytes):
            carr = (ctypes.c_uint32 * n).from_buffer_copy(values)
        else:
            carr = (ctypes.c_uint32 * n).from_buffer(values)
        return carr, n
    if isinstance(values, str):
        raise TypeError("不支持字符串作为二进制缓冲，请传 array('I')/bytes/bytearray/memoryview")
    a = _array.array("I", values)
    if a.itemsize != 4:
        raise RuntimeError("本平台 array('I') itemsize=%d，不是 32 位" % a.itemsize)
    n = len(a)
    carr = (ctypes.c_uint32 * n).from_buffer(a) if n else None
    return carr, n


def zz32_decode_batch(values, out=None):
    """整批 ZigZag32 解码，一次 ctypes 调用处理完，返回 array('i')。

    ``values`` 可为 array('I')、bytes/bytearray/memoryview（长度为 4 的倍数）
    或整数可迭代对象。传入预分配的 ``out``（长度相等的 array('i')）时
    直接写入该缓冲并返回它，便于基准复用、零额外分配。
    """
    carr, n = _u32_input(values)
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


def zz32_encode_batch(values, out=None):
    """整批 ZigZag32 编码；输入为 array('i') 或 int32 整数可迭代对象，
    返回 array('I')。``out`` 可传入等长 array('I') 复用缓冲。"""
    if isinstance(values, _array.array):
        if values.typecode != "i" or values.itemsize != 4:
            raise TypeError("array 输入必须是 array('i')（itemsize=4），"
                            "实际 typecode=%r itemsize=%d"
                            % (values.typecode, values.itemsize))
        n = len(values)
        iarr = (ctypes.c_int32 * n).from_buffer(values) if n else None
    else:
        a = _array.array("i", values)
        if a.itemsize != 4:
            raise RuntimeError("本平台 array('i') itemsize=%d，不是 32 位" % a.itemsize)
        n = len(a)
        iarr = (ctypes.c_int32 * n).from_buffer(a) if n else None
    if out is None:
        out = _array.array("I", [0]) * n
    elif not isinstance(out, _array.array) or out.typecode != "I" or out.itemsize != 4:
        raise TypeError("out 必须是 itemsize=4 的 array('I')")
    elif len(out) != n:
        raise ValueError("out 长度 %d 与输入值个数 %d 不一致" % (len(out), n))
    if n:
        oarr = (ctypes.c_uint32 * n).from_buffer(out)
        rc = _LIB.p4_zz32_encode32_batch(iarr, oarr, n)
        if rc != 0:
            raise RuntimeError("p4_zz32_encode32_batch 失败，返回码 %d" % rc)
    return out


def zz32_decode_inplace(buf):
    """对 array('I') 或 4 字节对齐的可写 bytearray/memoryview 原地解码，返回 buf。"""
    if isinstance(buf, _array.array):
        if buf.typecode != "I" or buf.itemsize != 4:
            raise TypeError("需要 array('I')（itemsize=4），实际 typecode=%r itemsize=%d"
                            % (buf.typecode, buf.itemsize))
        n = len(buf)
        if n:
            carr = (ctypes.c_uint32 * n).from_buffer(buf)
            rc = _LIB.p4_zz32_decode32_inplace(carr, n)
            if rc != 0:
                raise RuntimeError("p4_zz32_decode32_inplace 失败，返回码 %d" % rc)
        return buf
    if isinstance(buf, (bytearray, memoryview)):
        if isinstance(buf, memoryview) and buf.readonly:
            raise TypeError("原地解码需要可写缓冲区，收到只读 memoryview")
        if len(buf) % 4 != 0:
            raise ValueError("缓冲区长度必须是 4 的倍数，实际 %d" % len(buf))
        n = len(buf) // 4
        if n:
            carr = (ctypes.c_uint32 * n).from_buffer(buf)
            rc = _LIB.p4_zz32_decode32_inplace(carr, n)
            if rc != 0:
                raise RuntimeError("p4_zz32_decode32_inplace 失败，返回码 %d" % rc)
        return buf
    raise TypeError("不支持的缓冲区类型 %r（支持 array('I')/bytearray/可写 memoryview）"
                   % type(buf).__name__)
