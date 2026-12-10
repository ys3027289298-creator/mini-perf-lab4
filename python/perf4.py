# -*- coding: utf-8 -*-
"""ctypes 绑定。

单值接口每次调用都过一次封送（marshaling）；批量接口把整批整数装进一块
连续缓冲，一次 FFI 调用进出，100 万个整数的往返只过两次封送。
"""
import array
import ctypes
import ctypes.util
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

# 大块工作缓冲走 libc malloc（不清零）。ctypes 的 (c_uint8*N)() 会把整块
# 写零，1e6 整数最坏要 10MB，清零本身就是一笔可观开销；C 侧会写满所用字节，
# 未用尾部不会被读，所以不需要清零。缓冲按容量缓存复用，atexit 统一释放。
_LIBC = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6")
_LIBC.malloc.argtypes = [ctypes.c_size_t]
_LIBC.malloc.restype = ctypes.c_void_p
_LIBC.free.argtypes = [ctypes.c_void_p]
_LIBC.free.restype = None
_enc_buf = None    # (cap, ctypes 数组)
_dec_buf = None


def _get_enc_buf(cap):
    global _enc_buf
    if _enc_buf is None or _enc_buf[0] < cap:
        if _enc_buf is not None:
            _LIBC.free(ctypes.addressof(_enc_buf[1]))
        p = _LIBC.malloc(cap)
        if not p:
            raise MemoryError("malloc 失败：%d 字节" % cap)
        _enc_buf = (cap, (ctypes.c_uint8 * cap).from_address(p))
    return _enc_buf[1]


def _get_dec_buf(count):
    global _dec_buf
    cap = count * 8
    if _dec_buf is None or _dec_buf[0] < cap:
        if _dec_buf is not None:
            _LIBC.free(ctypes.addressof(_dec_buf[1]))
        p = _LIBC.malloc(cap)
        if not p:
            raise MemoryError("malloc 失败：%d 字节" % cap)
        _dec_buf = (cap, (ctypes.c_uint64 * count).from_address(p))
    return _dec_buf[1]


import atexit  # noqa: E402


@atexit.register
def _release_buffers():
    global _enc_buf, _dec_buf
    for slot_name in ("_enc_buf", "_dec_buf"):
        slot = globals()[slot_name]
        if slot is not None:
            _LIBC.free(ctypes.addressof(slot[1]))
            globals()[slot_name] = None   # 置空，避免重复 free，且允许后续重新分配

_U = ctypes.c_uint
_U8P = ctypes.POINTER(ctypes.c_uint8)
_U64P = ctypes.POINTER(ctypes.c_uint64)
_CP = ctypes.c_char_p
_SZ = ctypes.c_size_t
_I64 = ctypes.c_int64
_U64 = ctypes.c_uint64

_LIB.p4_popcount.argtypes = [_U]; _LIB.p4_popcount.restype = ctypes.c_uint
_LIB.p4_crc32.argtypes = [_CP, _SZ]; _LIB.p4_crc32.restype = _U
_LIB.p4_crc32_slow.argtypes = [_CP, _SZ]; _LIB.p4_crc32_slow.restype = _U
_LIB.p4_adler32.argtypes = [_CP, _SZ]; _LIB.p4_adler32.restype = _U
_LIB.p4_bitmap_count.argtypes = [_CP, _SZ]; _LIB.p4_bitmap_count.restype = _SZ
_LIB.p4_reverse_bits.argtypes = [_U]; _LIB.p4_reverse_bits.restype = _U
_LIB.p4_swap16.argtypes = [_U]; _LIB.p4_swap16.restype = _U

# 单值 varint：一次调用 = 一次封送，仅供边界单测和慢路径对照
_LIB.p4_varint_encode.argtypes = [_U64, _U8P, _SZ]
_LIB.p4_varint_encode.restype = _SZ
_LIB.p4_varint_decode.argtypes = [_U8P, _SZ, _U64P]
_LIB.p4_varint_decode.restype = _SZ

# 批量 varint：整块缓冲一次进出
_LIB.p4_varint_encode_batch.argtypes = [_U64P, _SZ, _U8P, _SZ]
_LIB.p4_varint_encode_batch.restype = _SZ
_LIB.p4_varint_decode_batch.argtypes = [_U8P, _SZ, _U64P, _SZ, ctypes.POINTER(_SZ)]
_LIB.p4_varint_decode_batch.restype = ctypes.c_int
_LIB.p4_varint_count.argtypes = [_U8P, _SZ]
_LIB.p4_varint_count.restype = _SZ

# 封送计数：每跨一次 Python -> C 的 FFI 边界 +1
marshals = 0


def reset_marshals():
    """清零封送计数器，返回清零前的值。"""
    global marshals
    old = marshals
    marshals = 0
    return old


def popcount(x):
    global marshals
    marshals += 1
    return _LIB.p4_popcount(x)


def crc32(b):
    global marshals
    marshals += 1
    return _LIB.p4_crc32(b, len(b))


def crc32_slow(b):
    global marshals
    marshals += 1
    return _LIB.p4_crc32_slow(b, len(b))


def adler32(b):
    global marshals
    marshals += 1
    return _LIB.p4_adler32(b, len(b))


def bitmap_count(bm, nbits):
    global marshals
    marshals += 1
    return _LIB.p4_bitmap_count(bm, nbits)


def reverse(x):
    global marshals
    marshals += 1
    return _LIB.p4_reverse_bits(x)


def swap16(x):
    global marshals
    marshals += 1
    return _LIB.p4_swap16(x)


def _as_u64_array(values):
    """把输入归一化成一块原生连续 uint64 缓冲（array('Q') 走零拷贝）。"""
    if isinstance(values, array.array) and values.typecode == 'Q':
        return values
    if isinstance(values, memoryview) and values.format == 'Q' and values.ndim == 1:
        return array.array('Q', values)
    if isinstance(values, (bytes, bytearray, memoryview)):
        if len(values) % 8 != 0:
            raise ValueError("字节缓冲长度必须是 8 的倍数")
        return array.array('Q', values)
    return array.array('Q', values)


def _u64_view(buf):
    """在 array('Q') 上建零拷贝 ctypes 指针视图（平台上 c_uint64 可能是 c_ulong，
    不能直接把 array 传给 LP_c_uint64，必须显式 from_buffer）。"""
    return (ctypes.c_uint64 * len(buf)).from_buffer(buf)


def _ro_u8(data):
    """对字节流建零拷贝 ctypes 指针（C 侧只读，不拷贝整块）。

    返回 (指针, keepalive)；keepalive 必须活到 C 调用结束。
    bytes 用 c_char_p 取其内部缓冲地址；bytearray 用 from_buffer 借地址。
    """
    n = len(data)
    if n == 0:
        return None, data
    if isinstance(data, bytearray):
        return ctypes.cast(
            (ctypes.c_char * n).from_buffer(data), _U8P), data
    # bytes（或其他只读缓冲先归一化成 bytes）
    if not isinstance(data, bytes):
        data = bytes(data)
    return ctypes.cast(ctypes.c_char_p(data), _U8P), data


def varint_encode_one(v):
    """单值编码（慢路径用）：一次调用一次封送，返回 bytes。"""
    global marshals
    marshals += 1
    buf = (ctypes.c_uint8 * 10)()
    k = _LIB.p4_varint_encode(_U64(v), buf, 10)
    if k == 0:
        raise ValueError("varint 编码失败")
    return bytes(buf[:k])


def varint_decode_one(b):
    """单值解码（慢路径用）：一次调用一次封送。"""
    global marshals
    marshals += 1
    n = len(b)
    src = (ctypes.c_uint8 * n)(*b)
    out = ctypes.c_uint64(0)
    k = _LIB.p4_varint_decode(src, n, ctypes.byref(out))
    if k == 0:
        raise ValueError("varint 解码失败")
    return out.value


def varint_encode_batch(values):
    """整批编码：一次封送，返回编码后的 bytes。

    入参可为 list/tuple/array('Q')/8 字节缓冲。100 万个整数只跨一次 FFI 边界。
    工作缓冲内部 malloc（不清零）并按容量缓存复用，服务端连续多批不重复分配。
    """
    global marshals
    buf = _as_u64_array(values)
    n = len(buf)
    cap = n * 10
    out = _get_enc_buf(cap)
    src = _u64_view(buf)
    marshals += 1
    k = _LIB.p4_varint_encode_batch(src, n, out, cap)
    if k == 0 and n != 0:
        raise ValueError("批量 varint 编码失败")
    # string_at 精确取前 k 字节；bytes(out[:k]) 会先建临时数组，慢一个数量级
    return ctypes.string_at(out, k)


def varint_decode_batch(data, n=None, as_array=False):
    """整批解码：一次封送。

    data 是 varint_encode_batch 产出的字节流；n 为已知个数时可传入（省一次
    计数封送），否则按流里的终止字节数预分配。默认零拷贝返回 ctypes uint64
    数组（最快；其 == 是身份比较，逐元素一致性请用 bytes 比对，或传 as_array）。
    as_array=True 时返回标准 array('Q')，会多一次整块拷贝。
    """
    global marshals
    nbytes = len(data)
    src, keep = _ro_u8(data)   # 零拷贝指向 Python 字节流，C 侧只读
    if n is None:
        marshals += 1
        n = _LIB.p4_varint_count(src, nbytes)
    out = _get_dec_buf(n)
    got = _SZ(0)
    marshals += 1
    rc = _LIB.p4_varint_decode_batch(src, nbytes, out, n, ctypes.byref(got))
    if rc != 0:
        raise ValueError("批量 varint 解码失败：流截断或越界")
    # 在同一地址取精确长度的零拷贝视图，不复制结果
    result = (ctypes.c_uint64 * got.value).from_address(ctypes.addressof(out))
    if as_array:
        return array.array('Q', result)
    return result


def varint_count(data):
    """数一条 varint 流里有多少个值（前端按接口看每批编了多长）。"""
    global marshals
    src, keep = _ro_u8(data)
    marshals += 1
    return _LIB.p4_varint_count(src, len(data))
