# -*- coding: utf-8 -*-
"""ctypes 绑定（mini-perf-lab4）。

既有例程保持逐条调用风格（基线：每个值一次 ctypes 封送）。

字节序翻转（bswap32，序列化路径）新增整批路径：

    out = perf4.bswap_batch(values)      # list/tuple/array('I')/bytes-like
    # out 是 array('I')，out[i] == bswap32(values[i])

整批只有**两次封送**：``_marshal_in`` 把整批归一为一块连续 uint32 缓冲交入，
``_marshal_out`` 把等长输出缓冲交回，中间只有一次 ``p4_bswap32_batch_words``
ctypes 调用（C 内部分派 SSSE3 pshufb / 标量 bswap，一遍读一遍写）。
验收/测试通过 monkeypatch 这三个模块名字统计封送次数。

另有面向字节线格式的接口：
    bswap32(x)                 单值 ABI 调用（内核单条 bswap，~1 ns）
    bswap32_bytes(data)        bytes-like -> 翻转每 4 字节组后的新 bytes
    bswap32_inplace(buf)       bytearray / 可写 memoryview / array('I') 原地翻转
    bswap32_copy_into(src,dst) 融合拷贝翻转到复用缓冲
    bswap32_slow_py(x)         纯 Python 四路掩码参考/慢基线
    to_le32/to_be32/...        仓库自带序列化例程 p4_to_le32 等的绑定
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
_LIB.p4_hex_decode.argtypes = [_CP, _SZ, _U8P, _SZ]
_LIB.p4_hex_decode.restype = ctypes.c_int

# 仓库自带的序列化字节序例程（本实现中语义同为 32 位字节反转）
for _name in ("p4_to_le32", "p4_to_be32", "p4_from_le32", "p4_from_be32"):
    _fn = getattr(_LIB, _name)
    _fn.argtypes = [_U]
    _fn.restype = _U

# ---- bswap32 ABI ----
_LIB.p4_bswap32.argtypes = [_U]
_LIB.p4_bswap32.restype = _U
_LIB.p4_bswap32_fast_path.argtypes = []
_LIB.p4_bswap32_fast_path.restype = ctypes.c_int
_LIB.p4_bswap32_bytes_inplace.argtypes = [ctypes.c_void_p, _SZ]
_LIB.p4_bswap32_bytes_inplace.restype = ctypes.c_int
_LIB.p4_bswap32_bytes_copy.argtypes = [_CP, _SZ, ctypes.c_void_p]
_LIB.p4_bswap32_bytes_copy.restype = ctypes.c_int

# 配置好签名的整批入口；bench/测试可 monkeypatch 本名字包一层计数
_batch_call = _LIB.p4_bswap32_batch_words
_batch_call.argtypes = [_U32P, _SZ, _U32P]
_batch_call.restype = ctypes.c_int

MASK32 = 0xFFFFFFFF


# ---------------- 既有基线例程 ----------------
def popcount(x):
    """基线：逐条走 C 里的逐位循环 p4_popcount（每次调用一次封送）。"""
    return _LIB.p4_popcount(x)


def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)


def hex_decode(s):
    """绑定仓库自带 p4_hex_decode（序列化线格式 hex 路径用），返回解码字节。"""
    if isinstance(s, str):
        s = s.encode("ascii")
    out = (_U8 * (len(s) // 2))()
    m = _LIB.p4_hex_decode(s, len(s), out, len(out))
    if m < 0:
        raise ValueError("hex 解码失败：长度为奇数或含非法字符")
    return bytes(out[:m])


# ---------------- 仓库序列化路径上的字节序例程 ----------------
def to_le32(x): return int(_LIB.p4_to_le32(x & MASK32))
def to_be32(x): return int(_LIB.p4_to_be32(x & MASK32))
def from_le32(x): return int(_LIB.p4_from_le32(x & MASK32))
def from_be32(x): return int(_LIB.p4_from_be32(x & MASK32))


# ---------------- bswap32 单值 / 参考 ----------------
def bswap32(x):
    """翻转单个 32 位无符号整数的字节序（0x11223344 -> 0x44332211）。

    Python 侧每次调用仍有一次 ctypes 封送（百纳秒量级）；任务书
    “单个 <= 3 ns”指 C 内核/ABI 紧循环成本，由 bench/bswap_bench.c 测量。
    """
    return int(_LIB.p4_bswap32(ctypes.c_uint(x & MASK32)))


def bswap32_fast_path():
    """C 批量内核是否启用了 SSSE3 SIMD 分派（True/False）。"""
    return bool(_LIB.p4_bswap32_fast_path())


def bswap32_kernel_name():
    return "ssse3-pshufb" if bswap32_fast_path() else "scalar-bswap"


def bswap32_slow_py(x):
    """纯 Python 四路掩码实现：正确性参考，也是逐条调用时代的慢基线。"""
    x &= MASK32
    return (((x & 0x000000FF) << 24) | ((x & 0x0000FF00) << 8)
            | ((x & 0x00FF0000) >> 8) | ((x & 0xFF000000) >> 24)) & MASK32


# ---------------- 整批两次封送 API（验收主入口） ----------------
def _marshal_in(values):
    """封送 1（进）：整批归一为一块 uint32 连续缓冲。

    接受：
      - array('I') 且宽度为 4：直接复用（零拷贝，服务端序列化路径形态）；
      - bytes / bytearray / memoryview：按小端 uint32 线格式解包，
        再由 C 内核逐 4 字节组搬移（等价于线序 LE<->BE 翻转）；
      - list / tuple / 其它可迭代整数：逐值掩码为 32 位无符号词
        （负数取 32 位补码表示）。
    """
    if isinstance(values, array.array):
        if values.typecode == "I" and array.array("I").itemsize == 4:
            return values
        return array.array("I", (int(v) & MASK32 for v in values))
    if isinstance(values, (bytes, bytearray, memoryview)):
        raw = bytes(values)
        if len(raw) % 4 != 0:
            raise ValueError("字节长度不是 4 的倍数，无法按 uint32 批处理")
        buf = array.array("I")
        buf.frombytes(raw)
        if sys.byteorder != "little":
            buf.byteswap()
        return buf
    return array.array("I", (int(v) & MASK32 for v in values))


def _marshal_out(out):
    """封送 2（出）：等长 uint32 结果缓冲交 C 直接写入。"""
    if not isinstance(out, array.array) or out.typecode != "I" \
            or array.array("I").itemsize != 4:
        raise TypeError("out 必须是 itemsize=4 的 array('I')")
    return out


def bswap_batch(values, out=None):
    """整批翻转 n 个 32 位词的字节序，返回结果 ``array('I')``。

    对整数词序列，``out[i] == bswap32(values[i])``；对字节线输入，
    输出缓冲的字节即“逐 4 字节组搬移”后的线字节。整批只发生两次封送
    （输入块交入、输出块交回）与一次 ``p4_bswap32_batch_words`` 调用。

    传入复用的 ``out``（等长 array('I')）时结果写入该缓冲并原样返回，
    供基准/服务端复用，避免每批分配。
    """
    in_buf = _marshal_in(values)
    n = len(in_buf)
    if n == 0:
        return array.array("I")
    if out is None:
        out = array.array("I", [0]) * n
    if not isinstance(out, array.array) or out.typecode != "I" \
            or array.array("I").itemsize != 4 or len(out) < n:
        raise ValueError("out 必须是长度 >= n 的 array('I')")
    _marshal_out(out)
    in_view = (_U32 * n).from_buffer(in_buf)
    out_view = (_U32 * n).from_buffer(out)
    rc = int(_batch_call(in_view, n, out_view))
    if rc != 0:
        raise RuntimeError("p4_bswap32_batch_words 失败，返回码 %d" % rc)
    return out


# ---------------- 字节缓冲线格式接口（文件/网络序列化路径） ----------------
def _check_len(n):
    if n and n % 4 != 0:
        raise ValueError("bswap32 缓冲区长度必须是 4 的倍数，实际 %d 字节" % n)


def bswap32_bytes(data):
    """bytes/bytearray/memoryview/array -> 每 4 字节组翻转后的新 bytes。

    一次 ctypes 调用完成融合拷贝翻转；原对象不被修改。输出字节布局即
    大端/网络序序列化结果，可直接写库/发接口。
    """
    if isinstance(data, bytes):
        raw = data
    elif isinstance(data, (bytearray, memoryview, array.array)):
        raw = bytes(data)
    else:
        raise TypeError("data 必须是 bytes/bytearray/memoryview/array，得到 %r"
                        % type(data).__name__)
    n = len(raw)
    _check_len(n)
    if n == 0:
        return b""
    out = bytearray(n)
    out_arr = (_U8 * n).from_buffer(out)
    rc = _LIB.p4_bswap32_bytes_copy(raw, n, ctypes.addressof(out_arr))
    if rc != 0:
        raise RuntimeError("p4_bswap32_bytes_copy 失败，返回码 %d" % rc)
    return bytes(out)


def bswap32_copy_into(src, dst):
    """把 src 逐 4 字节组翻转后写入已分配的可写 dst，返回字节数。

    dst 支持等长 bytearray / 连续可写 memoryview / array('I')。
    不在 Python 侧分配结果对象，适合复用输出缓冲的流水线。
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
        dst_arr = (_U8 * n).from_buffer(dst)
        dst_ptr = ctypes.addressof(dst_arr)
    elif isinstance(dst, memoryview):
        if dst.readonly or not dst.contiguous or dst.nbytes != n:
            raise ValueError("dst 必须是等长、连续、可写的 memoryview")
        dst_arr = (_U8 * n).from_buffer(dst)
        dst_ptr = ctypes.addressof(dst_arr)
    elif isinstance(dst, array.array):
        if dst.itemsize != 4 or len(dst) * 4 != n:
            raise ValueError("dst 必须是等长的 array('I')")
        dst_arr = (_U8 * n).from_buffer(dst)
        dst_ptr = ctypes.addressof(dst_arr)
    else:
        raise TypeError("dst 必须是 bytearray/可写 memoryview/array.array，得到 %r"
                        % type(dst).__name__)

    rc = _LIB.p4_bswap32_bytes_copy(src_buf, n, dst_ptr)
    if rc != 0:
        raise RuntimeError("p4_bswap32_bytes_copy 失败，返回码 %d" % rc)
    return n


def bswap32_inplace(buf):
    """对连续可写缓冲原地批量翻转，返回 buf 本身（一次 C 调用）。

    支持 bytearray、可写 memoryview、array.array。
    """
    if isinstance(buf, bytearray):
        n = len(buf)
        _check_len(n)
        if n:
            arr = (_U8 * n).from_buffer(buf)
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
            arr = (_U8 * n).from_buffer(buf)
            rc = _LIB.p4_bswap32_bytes_inplace(ctypes.addressof(arr), n)
            if rc != 0:
                raise RuntimeError("p4_bswap32_bytes_inplace 失败，返回码 %d" % rc)
        return buf

    if isinstance(buf, array.array):
        if buf.itemsize != 4:
            raise ValueError("array 的 itemsize 必须为 4（32 位字），实际 %d"
                             % buf.itemsize)
        n = len(buf) * 4
        _check_len(n)
        if n:
            arr = (_U8 * n).from_buffer(buf)
            rc = _LIB.p4_bswap32_bytes_inplace(ctypes.addressof(arr), n)
            if rc != 0:
                raise RuntimeError("p4_bswap32_bytes_inplace 失败，返回码 %d" % rc)
        return buf

    raise TypeError("不支持的缓冲区类型 %r（支持 bytearray/memoryview/array.array）"
                    % type(buf).__name__)


def bswap32_array_words(words):
    """整数可迭代对象收进 array('I')，原地批量翻转后返回该 array。"""
    a = array.array("I", (int(v) & MASK32 for v in words))
    if a.itemsize != 4:
        raise RuntimeError("本平台 array('I') itemsize=%d，不是 32 位" % a.itemsize)
    return bswap32_inplace(a)
