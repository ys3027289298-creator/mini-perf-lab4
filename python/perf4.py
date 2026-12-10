# -*- coding: utf-8 -*-
"""ctypes 绑定（perf lab 4）。

原有位运算/校验接口保持不变；hex 专项新增整批快路径：

* ``hex_encode(data) -> bytes``：整份数据**一次** ctypes 调用进入
  ``p4_hex_encode_fast``（AVX2 内核，运行时回退标量），输出恰好 2*n
  个小写 ASCII 字节。实现上每次分配一块精确 2*n 的新 bytes，把它的
  内部缓冲地址直接交给 C 内核写入——对象在调用期间只有本地引用、C 只写
  2*n 字节（bytes 分配器已在第 2*n 位放了 NUL），调用结束后原样返回。
  因而路径上只有“结果本身”这一块大堆，没有随长度翻倍的工作缓冲或二次
  整块拷贝；多线程服务里也没有共享可变缓冲。
* 一次整批在封送账本里记 2 次方向封送：输入缓冲交入一次、结果交回一次；
  C 内核边界计数（``hex_stats``）可交叉核对每批恰好 1 次调用。
* ``hex_encode_buffer(data) -> bytearray`` 是完全走公开缓冲协议的零拷贝
  形态：C 直接写进调用方的 bytearray 并返回它，供堆占用探针与对照使用。
"""
import ctypes
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

_candidates = []
if os.environ.get("PERF4_LIB"):
    _candidates.append(os.environ["PERF4_LIB"])
_candidates.extend((
    os.path.join(_ROOT, "build", "plain", "libperf4.so"),
    os.path.join(_ROOT, "build", "asan", "libperf4.so"),
    os.path.join(_ROOT, "libperf4.so"),
))
_LIB = None
for cand in _candidates:
    if cand and os.path.exists(cand):
        _LIB = ctypes.CDLL(cand)
        break
if _LIB is None:
    raise RuntimeError("找不到 libperf4.so，先跑 make（或设置 PERF4_LIB）")

_U = ctypes.c_uint
_U64 = ctypes.c_uint64
_CP = ctypes.c_char_p
_SZ = ctypes.c_size_t

_LIB.p4_popcount.argtypes = [_U]; _LIB.p4_popcount.restype = ctypes.c_uint
_LIB.p4_crc32.argtypes = [_CP, _SZ]; _LIB.p4_crc32.restype = _U
_LIB.p4_crc32_slow.argtypes = [_CP, _SZ]; _LIB.p4_crc32_slow.restype = _U
_LIB.p4_adler32.argtypes = [_CP, _SZ]; _LIB.p4_adler32.restype = _U
_LIB.p4_bitmap_count.argtypes = [_CP, _SZ]; _LIB.p4_bitmap_count.restype = _SZ
_LIB.p4_reverse_bits.argtypes = [_U]; _LIB.p4_reverse_bits.restype = _U
_LIB.p4_swap16.argtypes = [_U]; _LIB.p4_swap16.restype = _U

# 原始逐字节 hex 内核（任务叙述里的慢路径形态），基准对照用。
_LIB.p4_hex_encode.argtypes = [_CP, _SZ, ctypes.c_void_p, _SZ]
_LIB.p4_hex_encode.restype = _SZ
_LIB.p4_hex_decode.argtypes = [_CP, _SZ, ctypes.c_void_p, _SZ]
_LIB.p4_hex_decode.restype = ctypes.c_int

# ---- hex 整批快路径 ABI（地址入参形态，供 into/buffer/统计复用） ----
_hex_fast = _LIB.p4_hex_encode_fast
_hex_fast.argtypes = [_CP, _SZ, ctypes.c_void_p, _SZ]
_hex_fast.restype = _SZ

_hex_decode_fast = _LIB.p4_hex_decode_fast
_hex_decode_fast.argtypes = [_CP, _SZ, ctypes.c_void_p, _SZ]
_hex_decode_fast.restype = ctypes.c_int

_hex_reset_stats = _LIB.p4_hex_reset_stats
_hex_reset_stats.argtypes = []
_hex_reset_stats.restype = None

_hex_stats = _LIB.p4_hex_stats
_hex_stats.argtypes = [ctypes.POINTER(_U64), ctypes.POINTER(_U64),
                       ctypes.POINTER(_U64)]
_hex_stats.restype = None

_hex_kernel_kind = _LIB.p4_hex_kernel_kind
_hex_kernel_kind.argtypes = []
_hex_kernel_kind.restype = _U

# 生产入口专用绑定：输出槽位是 c_char_p，可直接把“待写入的新 bytes”交入，
# ctypes 传给 C 的就是该 bytes 内部缓冲的地址，无拷贝、无临时数组。
_hex_encode_direct = ctypes.CFUNCTYPE(_SZ, _CP, _SZ, _CP, _SZ)(
    ("p4_hex_encode_fast", _LIB))

# CPython 缓冲地址查询（仅 hex_encode_into 的 bytearray 分支用）。
_py_bytes_as_string = ctypes.pythonapi.PyBytes_AsString
_py_bytes_as_string.argtypes = [ctypes.py_object]
_py_bytes_as_string.restype = ctypes.c_void_p
_py_bytearray_as_string = ctypes.pythonapi.PyByteArray_AsString
_py_bytearray_as_string.argtypes = [ctypes.py_object]
_py_bytearray_as_string.restype = ctypes.c_void_p


def popcount(x): return _LIB.p4_popcount(x)
def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)


def _as_bytes(data):
    """bytes 原样返回（c_char_p 直接指向其内部缓冲，零拷贝）；其他缓冲归一化。"""
    if isinstance(data, bytes):
        return data
    if isinstance(data, str):
        return data.encode("utf-8")
    return bytes(data)


def hex_kernel_kind():
    """返回实际分发的内核：1=标量，2=AVX2。"""
    return int(_hex_kernel_kind())


def hex_reset_stats():
    """清零 C 内核的整批边界计数（验收封送次数用）。"""
    _hex_reset_stats()


def hex_stats():
    """返回 (整批调用次数, 输入字节总数, 输出字节总数)。"""
    calls, inb, outb = _U64(), _U64(), _U64()
    _hex_stats(ctypes.byref(calls), ctypes.byref(inb), ctypes.byref(outb))
    return int(calls.value), int(inb.value), int(outb.value)


def hex_encode(data):
    """整批小写 hex 编码，返回长度恰为 2*len(data) 的 bytes。

    整个批次只发起一次 ctypes 调用（输入缓冲交入 + 结果交回 = 两次封送）。
    """
    raw = _as_bytes(data)
    n = len(raw)
    if n == 0:
        return b""
    out = bytes(2 * n)  # 精确结果块；其内部缓冲由 C 直接写满
    k = int(_hex_encode_direct(raw, n, out, 2 * n))
    if k != 2 * n:
        raise RuntimeError("p4_hex_encode_fast 返回 %d，期望 %d" % (k, 2 * n))
    return out


def hex_encode_buffer(data):
    """走公开缓冲协议的零拷贝形态：C 直接写进新 bytearray 并返回它。

    返回的 bytearray 长度为 2*n，内容与 hex_encode(data) 完全一致。
    """
    raw = _as_bytes(data)
    n = len(raw)
    out = bytearray(2 * n)
    if n:
        addr = _py_bytearray_as_string(out)
        k = int(_hex_fast(raw, n, addr, 2 * n))
        if k != 2 * n:
            raise RuntimeError("p4_hex_encode_fast 返回 %d，期望 %d" % (k, 2 * n))
    return out


def hex_encode_into(data, out):
    """把 hex 写入调用方提供的可写缓冲 ``out``（bytearray/bytes 之外的
    可写缓冲或 ctypes 数组）；``len(out)`` 必须 >= 2*len(data)。

    返回写出的字符数（== 2n）；同样只发生一次 ctypes 调用。
    注意：传入 bytes 会写入其内部缓冲（仅限调用方确认该对象尚未发布时）。
    """
    raw = _as_bytes(data)
    n = len(raw)
    need = 2 * n
    if isinstance(out, ctypes.Array):
        addr = ctypes.addressof(out)
        cap = len(out)
    elif isinstance(out, bytearray):
        if len(out) < need:
            raise ValueError("输出缓冲容量 %d < 需要 %d" % (len(out), need))
        addr = _py_bytearray_as_string(out)
        cap = len(out)
    elif isinstance(out, bytes):
        if len(out) < need:
            raise ValueError("输出缓冲容量 %d < 需要 %d" % (len(out), need))
        addr = _py_bytes_as_string(out)
        cap = len(out)
    else:
        view = (ctypes.c_char * len(out)).from_buffer(out)
        addr = ctypes.addressof(view)
        cap = len(out)
    k = int(_hex_fast(raw, n, addr, cap))
    if k != need:
        raise RuntimeError("p4_hex_encode_fast 返回 %d，期望 %d" % (k, need))
    return k


def hex_encode_naive_c(data):
    """原始逐字节 C 内核（p4_hex_encode）的对照入口，返回 bytes。

    每次调用使用独立的 ctypes 字符串缓冲（含 NUL 终止），仅用于基准对照，
    不是生产路径。
    """
    raw = _as_bytes(data)
    n = len(raw)
    buf = ctypes.create_string_buffer(2 * n + 1)
    k = int(_LIB.p4_hex_encode(raw, n, ctypes.addressof(buf), 2 * n + 1))
    return ctypes.string_at(ctypes.addressof(buf), k)


def hex_decode(data):
    """把 ASCII hex（大小写均可）解码回原始 bytes；非法输入抛 ValueError。"""
    if isinstance(data, str):
        raw = data.encode("ascii")
    else:
        raw = bytes(data)
    n = len(raw)
    if n & 1:
        raise ValueError("hex 长度为奇数：%d" % n)
    m = n // 2
    out = bytearray(m)
    if m:
        addr = _py_bytearray_as_string(out)
        rc = int(_hex_decode_fast(raw, n, addr, m))
        if rc < 0:
            raise ValueError("非法 hex 字符")
    return bytes(out)
