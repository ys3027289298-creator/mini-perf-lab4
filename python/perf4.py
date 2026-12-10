# -*- coding: utf-8 -*-
"""ctypes 绑定。

既有例程逐条调用（基线：每个值一次 ctypes 封送）。
perf5 新增批量 popcount 路径：
    total, counts = perf4.popcount_batch(words)
整批只有两次封送——输入一块连续 uint32 缓冲交入、输出一块 uint8 计数缓冲交回，
底层是一次 p4_popcount_batch C 调用；C 内核运行时分派硬件 POPCNT，
不支持时回退 SWAR。负数按 32 位补码（x & 0xFFFFFFFF）解释。
"""
import array
import ctypes
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_LIB = None
for cand in (os.path.join(_ROOT, "build", "plain", "libperf4.so"),
             os.path.join(_ROOT, "build", "asan", "libperf4.so"),
             os.path.join(_ROOT, "libperf4.so")):
    if os.path.exists(cand):
        _LIB = ctypes.CDLL(cand)
        break
if _LIB is None:
    raise RuntimeError("找不到 libperf4.so，先跑 make")

_U = ctypes.c_uint
_U32 = ctypes.c_uint32
_U8 = ctypes.c_uint8
_CP = ctypes.c_char_p
_SZ = ctypes.c_size_t
_U64 = ctypes.c_uint64
_U32P = ctypes.POINTER(_U32)
_U8P = ctypes.POINTER(_U8)

_LIB.p4_popcount.argtypes = [_U]; _LIB.p4_popcount.restype = ctypes.c_uint
_LIB.p4_crc32.argtypes = [_CP, _SZ]; _LIB.p4_crc32.restype = _U
_LIB.p4_crc32_slow.argtypes = [_CP, _SZ]; _LIB.p4_crc32_slow.restype = _U
_LIB.p4_adler32.argtypes = [_CP, _SZ]; _LIB.p4_adler32.restype = _U
_LIB.p4_bitmap_count.argtypes = [_CP, _SZ]; _LIB.p4_bitmap_count.restype = _SZ
_LIB.p4_reverse_bits.argtypes = [_U]; _LIB.p4_reverse_bits.restype = _U
_LIB.p4_swap16.argtypes = [_U]; _LIB.p4_swap16.restype = _U

# ---- perf5 批量 popcount 的 ABI ----
_popcount_fast_call = _LIB.p4_popcount_fast
_popcount_fast_call.argtypes = [_U]
_popcount_fast_call.restype = ctypes.c_uint

_kernel_call = _LIB.p4_popcount_kernel
_kernel_call.argtypes = []
_kernel_call.restype = ctypes.c_char_p

# 配置好签名的批量入口；bench 可 monkeypatch 本名字包一层计数
_batch_call = _LIB.p4_popcount_batch
_batch_call.argtypes = [_U32P, _SZ, _U8P]
_batch_call.restype = _U64

_hex_decode_call = _LIB.p4_hex_decode
_hex_decode_call.argtypes = [_CP, _SZ, _U8P, _SZ]
_hex_decode_call.restype = ctypes.c_int

MASK32 = 0xFFFFFFFF


def popcount(x):
    """基线：逐条走 C 里的逐位循环 p4_popcount（每次调用一次封送）。"""
    return _LIB.p4_popcount(x)


def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)


def popcount_fast(x):
    """单值快速内核（硬件 popcnt / SWAR 分派）。

    注意 Python 侧每次调用仍有一次 ctypes 封送（百纳秒量级）；
    任务书“单个 <= 2 ns”指 C 内核的每词成本，由
    tests/test_popcount_batch.c 与 bench/bench_popcount.py 测量。
    """
    return int(_popcount_fast_call(x & MASK32))


def popcount_kernel():
    """实际生效的 C 内核名：'popcnt' 或 'swar'。"""
    return _kernel_call().decode("ascii")


def hex_decode(s):
    """绑定仓库自带的 p4_hex_decode（服务端编解码路径用），返回解码字节。"""
    if isinstance(s, str):
        s = s.encode("ascii")
    out = (_U8 * (len(s) // 2))()
    m = _hex_decode_call(s, len(s), out, len(out))
    if m < 0:
        raise ValueError("hex 解码失败：长度为奇数或含非法字符")
    return bytes(out[:m])


def _marshal_in(values):
    """封送 1（进）：整批归一为一块 uint32 连续缓冲。

    接受：
      - array('I')：类型/宽度匹配时直接复用（零拷贝，服务端编解码路径形态）；
      - bytes / bytearray / memoryview：按小端 uint32 线格式解包；
      - list / tuple：逐值掩码为 32 位无符号词（负数取补码表示）。
    """
    if isinstance(values, array.array):
        if values.typecode == "I" and array.array("I").itemsize == 4:
            return values
        return array.array("I", (v & MASK32 for v in values))
    if isinstance(values, (bytes, bytearray, memoryview)):
        raw = bytes(values)
        if len(raw) % 4 != 0:
            raise ValueError("字节长度不是 4 的倍数，无法按 uint32 批处理")
        buf = array.array("I")
        buf.frombytes(raw)
        if sys.byteorder != "little":
            buf.byteswap()
        return buf
    return array.array("I", (v & MASK32 for v in values))


def _marshal_out(out):
    """封送 2（出）：结果计数缓冲（uint8，每词 0..32）交 C 直接写入。"""
    if not isinstance(out, bytearray):
        raise TypeError("out 必须是 bytearray")
    return out


def popcount_batch(values, out=None):
    """整批数 32 位置位位。

    返回 (total_bits, counts)：
      total_bits —— 全批置位总数（C 侧 uint64 累加）；
      counts     —— bytearray，counts[i] 为第 i 个 uint32 的置位数（0..32）。

    整批只发生两次封送：输入缓冲一次交入、输出缓冲一次交回，
    中间只有一次 p4_popcount_batch ctypes 调用。
    """
    in_buf = _marshal_in(values)
    n = len(in_buf)
    if n == 0:
        return 0, bytearray()
    if out is None:
        out = bytearray(n)
    if len(out) < n:
        raise ValueError("out 缓冲长度小于批次 n")
    _marshal_out(out)
    in_view = (_U32 * n).from_buffer(in_buf)
    out_view = (_U8 * n).from_buffer(out)
    total = int(_batch_call(in_view, n, out_view))
    return total, out
