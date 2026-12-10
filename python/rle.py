# -*- coding: utf-8 -*-
"""rlefast 的 ctypes 绑定与生产级 Python API（perf lab 5）。

线格式与仓库 p4_rle_bytes / p4_rle_unbytes 相同：
    [uint8 run_len(1..255)][uint8 value] 记录序列。

公开接口：
    kernel()                     -> 实际 C 内核名 "avx2"/"sse2"/"scalar"
    selfcheck()                   -> C 内置自检是否通过
    compress(data: bytes)        -> bytes   一次性压缩（最坏输出 2*n）
    decompress(data: bytes)      -> bytes   一次性还原
    compress_into(data, out)     -> int     写入调用方 bytearray，返回字节数
    decompress_into(data, out)   -> int     写入调用方 bytearray，返回还原长度
    compress_file(src, dst, ...) -> dict    分块流式压成 .rle 文件（有界内存）
    decompress_file(src, dst)    -> int     .rle 文件按需解回文件

性能要点（实测踩坑后定型）：
    - 不在每次调用时动态创建 ``(c_uint8 * cap)`` 数组类型——那会制造大量
      被 GC 跟踪的堆类型，默认 GC 下整次 compress 会从 ~100us 劣化到
      ~1.5ms（1MiB 高熵）；数组类型按 cap 缓存复用；
    - compress() 走线程局部的可复用 scratch 缓冲，稳态每次调用只有
      一次 ctypes 调用 + 一次结果拷贝；返回的 bytes 是独立副本；
    - 解码长度由 C 的 rle_decoded_length 求和，不在 Python 里逐记录扫。

性能验收口径见 bench/rle_acceptance.py：计时的是本模块的公开
compress()/decompress() 入口（含封送与结果拷贝，GC 保持默认开启），
取最佳样本。
"""
import ctypes
import os
import threading

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

_ERR = ctypes.c_size_t(-1).value


class RLEError(RuntimeError):
    """rlefast 内核返回错误（空指针/容量不足/畸形流）。"""


def _load_library():
    candidates = []
    mode = os.environ.get("RLE_MODE") or os.environ.get("MODE")
    if mode:
        candidates.append(os.path.join(_ROOT, "build", mode, "librlefast.so"))
    candidates += [
        os.path.join(_ROOT, "build", "plain", "librlefast.so"),
        os.path.join(_ROOT, "build", "asan", "librlefast.so"),
    ]
    for path in candidates:
        if os.path.exists(path):
            return ctypes.CDLL(path), path
    raise RuntimeError(
        "找不到 librlefast.so（搜索过 %s），先在仓库根目录跑 make"
        % "、".join(candidates))


_lib, LIB_PATH = _load_library()

_SZ = ctypes.c_size_t
_U8_PTR = ctypes.POINTER(ctypes.c_uint8)

_lib.rle_encode.argtypes = [ctypes.c_char_p, _SZ, _U8_PTR, _SZ]
_lib.rle_encode.restype = _SZ
_lib.rle_decode.argtypes = [ctypes.c_char_p, _SZ, _U8_PTR, _SZ]
_lib.rle_decode.restype = _SZ
_lib.rle_decoded_length.argtypes = [ctypes.c_char_p, _SZ]
_lib.rle_decoded_length.restype = _SZ
_lib.rle_kernel_name.argtypes = []
_lib.rle_kernel_name.restype = ctypes.c_char_p
_lib.rle_selfcheck.argtypes = []
_lib.rle_selfcheck.restype = ctypes.c_int

KERNEL = _lib.rle_kernel_name().decode("ascii")

# 按容量缓存 ctypes 数组类型，避免每次调用动态建类型（GC 抖动源）。
_ARRAY_TYPES = {}
_ARRAY_TYPES_LOCK = threading.Lock()


def _u8_array_type(cap):
    typ = _ARRAY_TYPES.get(cap)
    if typ is None:
        with _ARRAY_TYPES_LOCK:
            typ = _ARRAY_TYPES.get(cap)
            if typ is None:
                typ = ctypes.c_uint8 * cap
                _ARRAY_TYPES[cap] = typ
    return typ


# 线程局部 scratch：compress() 的可复用输出缓冲与绑定视图。
_TLS = threading.local()


def _scratch(cap):
    """返回 (bytearray, ctypes 数组视图, cap)，容量至少 cap，线程内复用。"""
    buf = getattr(_TLS, "buf", None)
    cur = getattr(_TLS, "cap", 0)
    if buf is None or cur < cap:
        new_cap = max(cap, cur * 2 if cur else cap)
        buf = bytearray(new_cap)
        view = _u8_array_type(new_cap).from_buffer(buf)
        _TLS.buf = buf
        _TLS.view = view
        _TLS.cap = new_cap
        return buf, view, new_cap
    return buf, _TLS.view, cur


def kernel():
    """返回运行时实际选用的 C 内核名。"""
    return KERNEL


def library_path():
    return LIB_PATH


def selfcheck():
    """C 侧多模式/边界/双向兼容自检；通过返回 True。"""
    return bool(_lib.rle_selfcheck())


def _check(ret, what):
    if ret == _ERR:
        raise RLEError("%s 失败：内核返回 (size_t)-1（容量不足或输入畸形）" % what)
    return ret


def compress_into(data, out):
    """把 data 压缩进调用方提供的可变字节缓冲 out（bytearray 等）。

    out 的容量必须 >= 2*len(data)（本格式最坏膨胀一倍）。
    返回实际写出的压缩字节数。
    """
    n = len(data)
    cap = len(out)
    view = _u8_array_type(cap).from_buffer(out)
    k = _lib.rle_encode(data, n, view, cap)
    return _check(k, "rle_encode")


def decompress_into(data, out):
    """把压缩记录流 data 解进调用方缓冲 out（容量需 >= 还原长度）。"""
    n = len(data)
    cap = len(out)
    view = _u8_array_type(cap).from_buffer(out)
    m = _lib.rle_decode(data, n, view, cap)
    return _check(m, "rle_decode")


def decoded_length(data):
    """扫描记录流返回还原后的字节数（C 求和，同时校验流合法性）。"""
    m = _lib.rle_decoded_length(data, len(data))
    return _check(m, "rle_decoded_length")


def compress(data):
    """压缩一段 bytes-like 数据，返回精确长度的 bytes 记录流。

    热路径使用线程局部复用缓冲；返回值是独立副本，下次调用不会改写它。
    4800 字节分片在 avx2 内核上的公开入口最佳耗时为亚两微秒级；
    1MiB 高熵数据约百微秒量级。
    """
    n = len(data)
    if n == 0:
        return b""
    need = n * 2  # rle_max_encoded
    _buf, view, cap = _scratch(need)
    k = _lib.rle_encode(data, n, view, cap)
    k = _check(k, "rle_encode")
    # 只拷贝有效前缀；bytes(memoryview) 一次拷贝成不可变结果
    return bytes(memoryview(_buf)[:k])


def decompress(data):
    """把 compress() 产出的记录流还原为原始 bytes。"""
    n = len(data)
    if n == 0:
        return b""
    dec_len = decoded_length(data)
    out = bytearray(dec_len)
    m = decompress_into(data, out)
    if m != dec_len:
        raise RLEError("rle_decode 长度不一致：扫描 %d，实际 %d" % (dec_len, m))
    return bytes(out)


# 语义别名，方便不同调用习惯
rle_compress = compress
rle_decompress = decompress
compress_bytes = compress
decompress_bytes = decompress


def compress_file(src_path, dst_path, chunk_size=65536, io_buffer=None):
    """分块流式压缩文件：每次读 chunk_size 字节，编码进复用的输出缓冲，
    立即写入 dst_path。任意时刻额外缓冲 O(chunk_size)，与文件总长无关，
    满足峰值内存 <= 输入 1.5 倍的生产路径口径。

    io_buffer 控制两个文件对象的 Python 层读写缓冲字节数（None 用默认
    8KiB）；内存探针在小分片上把它降到与 chunk 同量级，避免固定 IO 缓冲
    淹没按比例的内存口径。

    跨块的连续段会在块边界处拆成两条同值记录（格式允许），
    解回内容与单遍压缩完全一致；块边界开销每 64KiB 至多 2 字节。

    返回 dict：src/dst 大小、压缩后大小、压缩比、块数、内核。
    """
    src_size = os.path.getsize(src_path)
    if src_size == 0:
        open(dst_path, "wb").close()
        return {"src": src_path, "dst": dst_path, "orig_size": 0,
                "comp_size": 0, "ratio": 0.0, "chunks": 0,
                "chunk_size": chunk_size, "kernel": KERNEL}
    chunks = 0
    comp_size = 0
    # 输出缓冲按本文件实际最大块长分配（小文件不必占满 chunk*2）
    max_chunk = min(chunk_size, src_size)
    out = bytearray(max_chunk * 2)  # 最坏：每字节一条 len=1 记录
    out_view = _u8_array_type(max_chunk * 2).from_buffer(out)
    kw = {"buffering": io_buffer} if io_buffer else {}
    with open(src_path, "rb", **kw) as fin, open(dst_path, "wb", **kw) as fout:
        while True:
            chunk = fin.read(chunk_size)
            if not chunk:
                break
            cap = len(chunk) * 2
            k = _lib.rle_encode(chunk, len(chunk), out_view, cap)
            _check(k, "rle_encode(file chunk)")
            fout.write(memoryview(out)[:k])
            comp_size += k
            chunks += 1
    return {
        "src": src_path,
        "dst": dst_path,
        "orig_size": src_size,
        "comp_size": comp_size,
        "ratio": (comp_size / src_size) if src_size else 0.0,
        "chunks": chunks,
        "chunk_size": chunk_size,
        "kernel": KERNEL,
    }


def decompress_file(src_path, dst_path):
    """把 .rle 记录流文件解回 dst_path，返回还原字节数。"""
    with open(src_path, "rb") as f:
        data = f.read()
    raw = decompress(data)
    with open(dst_path, "wb") as f:
        f.write(raw)
    return len(raw)
