# -*- coding: utf-8 -*-
"""ctypes 绑定。

校验值任务（CRC32/ISO-HDLC）的两条整批路径：

* ``crc32(b)`` —— 一整段 bytes 一次 ctypes 调用进 C，标量结果一次返回。
  ``bytes`` 经 ``c_char_p`` 直接传内部缓冲指针，不拷贝；1 MiB 整批
  只有“缓冲交入 + 结果交回”两次封送。
* ``crc32_blocks(data, block_size)`` —— 服务端“每块一个值”路径：
  整段输入一次交入、``uint32`` 结果数组一次交回，底层只有一次
  ``p4_crc32_blocks`` C 调用，块内逐块走同一张编译期常量表。

``crc32_slow`` 是逐位基线（``p4_crc32_slow``），只用于正确性对照，
不进入线上路径。
"""
import array
import ctypes
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_LIB = None
_candidates = []
_env_lib = os.environ.get("PERF4_LIB")
if _env_lib:
    _candidates.append(_env_lib)
_candidates += (
    os.path.join(_ROOT, "build", "plain", "libperf4.so"),
    os.path.join(_ROOT, "build", "asan", "libperf4.so"),
    os.path.join(_ROOT, "libperf4.so"),
)
for cand in _candidates:
    if os.path.exists(cand):
        _LIB = ctypes.CDLL(cand)
        break
if _LIB is None:
    raise RuntimeError("找不到 libperf4.so，先跑 make（或设置 PERF4_LIB）")

_U = ctypes.c_uint
_U32 = ctypes.c_uint32
_CP = ctypes.c_char_p
_SZ = ctypes.c_size_t
_U64 = ctypes.c_uint64
_U32P = ctypes.POINTER(_U32)
_U64P = ctypes.POINTER(_U64)

_LIB.p4_popcount.argtypes = [_U]; _LIB.p4_popcount.restype = ctypes.c_uint
_LIB.p4_crc32.argtypes = [_CP, _SZ]; _LIB.p4_crc32.restype = _U
_LIB.p4_crc32_slow.argtypes = [_CP, _SZ]; _LIB.p4_crc32_slow.restype = _U
_LIB.p4_adler32.argtypes = [_CP, _SZ]; _LIB.p4_adler32.restype = _U
_LIB.p4_bitmap_count.argtypes = [_CP, _SZ]; _LIB.p4_bitmap_count.restype = _SZ
_LIB.p4_reverse_bits.argtypes = [_U]; _LIB.p4_reverse_bits.restype = _U
_LIB.p4_swap16.argtypes = [_U]; _LIB.p4_swap16.restype = _U

# ---- CRC32 整批分块 / 边界统计 ABI ----
_blocks_call = _LIB.p4_crc32_blocks
_blocks_call.argtypes = [_CP, _SZ, _SZ, _U32P, _SZ]
_blocks_call.restype = _SZ

_reset_stats_call = _LIB.p4_crc32_reset_stats
_reset_stats_call.argtypes = []
_reset_stats_call.restype = None

_stats_call = _LIB.p4_crc32_stats
_stats_call.argtypes = [_U64P, _U64P, _U64P, _U64P]
_stats_call.restype = None


def popcount(x): return _LIB.p4_popcount(x)


def _as_bytes(b):
    """bytes 原样返回（c_char_p 零拷贝）；其他连续缓冲退化为一次 bytes()。"""
    if isinstance(b, bytes):
        return b
    return bytes(b)


def crc32(b):
    """整段数据的 CRC32（快速查表内核）。空输入返回 0。

    对 bytes 只发生一次 ctypes 调用、零缓冲拷贝；返回 0..2**32-1 的 int。
    """
    return int(_LIB.p4_crc32(_as_bytes(b), len(b)))


# 任务书里的“校验值”入口名。
checksum = crc32
crc32_fast = crc32


def crc32_slow(b):
    """逐位基线，仅用于与快速路径做完全一致性比对。"""
    return int(_LIB.p4_crc32_slow(_as_bytes(b), len(b)))


def crc32_blocks(data, block_size):
    """按固定块长逐块计算 CRC32，一次 C 调用返回 array('I')。

    最后一块不足 ``block_size`` 时按实际长度计算。输出数组由 Python
    分配、C 直接写入（``from_buffer`` 视图，无额外拷贝）；整个批次
    只有一次封送调用（输入进、结果数组出）。
    """
    if not isinstance(block_size, int) or block_size <= 0:
        raise ValueError("block_size 必须是正整数")
    raw = _as_bytes(data)
    n = len(raw)
    nblocks = (n + block_size - 1) // block_size
    out = array.array("I", [0]) * nblocks if nblocks else array.array("I")
    if nblocks:
        if array.array("I").itemsize != 4:
            raise RuntimeError("平台 unsigned int 不是 4 字节")
        out_view = (_U32 * nblocks).from_buffer(out)
        got = int(_blocks_call(raw, n, block_size, out_view, nblocks))
        if got != nblocks:
            raise RuntimeError("p4_crc32_blocks 返回块数 %d，期望 %d" % (got, nblocks))
    return out


def crc32_reset_stats():
    """清零 C 内核的整批边界计数（验收封送次数用）。"""
    _reset_stats_call()


def crc32_stats():
    """返回 (标量批次数, 标量字节数, 分块批次数, 分块值总数)。

    每一次 ``crc32`` / ``crc32_blocks`` 调用进入 C 内核各计一次。
    """
    a, b, c, d = _U64(), _U64(), _U64(), _U64()
    _stats_call(ctypes.byref(a), ctypes.byref(b),
                ctypes.byref(c), ctypes.byref(d))
    return int(a.value), int(b.value), int(c.value), int(d.value)


def adler32(b): return _LIB.p4_adler32(_as_bytes(b), len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)
