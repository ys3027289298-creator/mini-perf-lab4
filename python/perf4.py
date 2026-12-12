# -*- coding: utf-8 -*-
"""ctypes 绑定。"""
import ctypes
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_LIB = None
_LIB_PATH = None
for cand in (os.path.join(_ROOT, "build", "plain", "libperf4.so"),
             os.path.join(_ROOT, "build", "asan", "libperf4.so")):
    if os.path.exists(cand):
        _LIB = ctypes.CDLL(cand)
        _LIB_PATH = cand
        break
if _LIB is None:
    raise RuntimeError("找不到 libperf4.so，先跑 make")

_U = ctypes.c_uint
_U32 = ctypes.c_uint32
_CP = ctypes.c_char_p
_SZ = ctypes.c_size_t
_VP = ctypes.c_void_p
_PSZ = ctypes.POINTER(_SZ)
_PU = ctypes.POINTER(_U32)

_LIB.p4_popcount.argtypes = [_U]; _LIB.p4_popcount.restype = ctypes.c_uint
_LIB.p4_crc32.argtypes = [_CP, _SZ]; _LIB.p4_crc32.restype = _U
_LIB.p4_crc32_slow.argtypes = [_CP, _SZ]; _LIB.p4_crc32_slow.restype = _U
_LIB.p4_adler32.argtypes = [_CP, _SZ]; _LIB.p4_adler32.restype = _U
_LIB.p4_bitmap_count.argtypes = [_CP, _SZ]; _LIB.p4_bitmap_count.restype = _SZ
_LIB.p4_reverse_bits.argtypes = [_U]; _LIB.p4_reverse_bits.restype = _U
_LIB.p4_swap16.argtypes = [_U]; _LIB.p4_swap16.restype = _U

# ---- 第三批：一亿短串 32 位批量哈希（五判据验收） ----
HASH_SEED = 0x20261212
HASH_BAND = 1 << 27
HASH_BITSET_BYTES = 1 << 29  # 2^32 bit

_LIB.p4_short_hash32.argtypes = [_VP, _SZ, _U32]
_LIB.p4_short_hash32.restype = _U32
_LIB.p4_hash_corpus_size.argtypes = [_SZ]
_LIB.p4_hash_corpus_size.restype = _SZ
_LIB.p4_hash_corpus_build.argtypes = [_VP, _VP, _SZ]
_LIB.p4_hash_corpus_build.restype = _SZ
_LIB.p4_hash_batch_packed.argtypes = [_VP, _VP, _SZ, _U32, _VP]
_LIB.p4_hash_batch_packed.restype = ctypes.c_int
_LIB.p4_hash_batch_packed_mt.argtypes = [_VP, _VP, _SZ, _U32, _VP, _U]
_LIB.p4_hash_batch_packed_mt.restype = ctypes.c_int
_LIB.p4_hash_default_workers.argtypes = []
_LIB.p4_hash_default_workers.restype = _U
_LIB.p4_hash_unique_scan.argtypes = [_VP, _SZ, _VP, _PSZ, _PU]
_LIB.p4_hash_unique_scan.restype = ctypes.c_int
_LIB.p4_u32_array_equal.argtypes = [_VP, _VP, _SZ]
_LIB.p4_u32_array_equal.restype = ctypes.c_int

# 仓库里既有通用哈希（题面采样对照用）
_LIB.p4_fnv1a.argtypes = [_CP, _SZ]; _LIB.p4_fnv1a.restype = _U
_LIB.p4_murmur3_32.argtypes = [_CP, _SZ, _U32]; _LIB.p4_murmur3_32.restype = _U
_LIB.p4_djb2_bytes.argtypes = [_CP, _SZ]; _LIB.p4_djb2_bytes.restype = _U


def popcount(x): return _LIB.p4_popcount(x)
def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)


# ================= 一亿短串批量哈希 =================

def fnv1a(b):
    """既有 FNV-1a 32 位（空串返回偏移基值 2166136261）。"""
    return int(_LIB.p4_fnv1a(b, len(b)))


def murmur3_32(b, seed=0):
    """既有 MurmurHash3 x86_32。"""
    return int(_LIB.p4_murmur3_32(b, len(b), seed & 0xFFFFFFFF))


def djb2(b):
    """既有 djb2 字节版。"""
    return int(_LIB.p4_djb2_bytes(b, len(b)))


def short_hash32(b, seed=HASH_SEED):
    """单条短串哈希（与批量内核同一 C 函数）。

    接受 bytes / bytearray / memoryview / str（按 UTF-8 编码）。
    以显式长度为界，串里允许 NUL。
    """
    if isinstance(b, str):
        b = b.encode("utf-8")
    if isinstance(b, bytes):
        # create_string_buffer 自带 NUL 终止，但 C 侧只按 n 读，NUL 也安全。
        buf = ctypes.create_string_buffer(b, len(b) + 1)
        ptr = ctypes.addressof(buf)
        n = len(b)
        keep = buf
    else:
        mv = memoryview(b)
        if not mv.c_contiguous:
            raise ValueError("只接受 C 连续缓冲区")
        n = mv.nbytes
        if mv.readonly:
            arr = (ctypes.c_uint8 * n).from_buffer_copy(mv)
        else:
            arr = (ctypes.c_uint8 * n).from_buffer(mv)
        ptr = ctypes.addressof(arr)
        keep = arr
    return int(_LIB.p4_short_hash32(ptr, n, seed & 0xFFFFFFFF))


def hash_default_workers():
    """C 侧默认线程数（P4_HASH_WORKERS 或在线 CPU 数封顶 8）。"""
    return int(_LIB.p4_hash_default_workers())


def hash_corpus_size(nstr):
    """规范语料打包后的字节数。"""
    return int(_LIB.p4_hash_corpus_size(nstr))


def hash_corpus_build(nstr, data=None, off=None):
    """构造验收语料。

    返回 (data, off, total_bytes)：
      data : bytearray，长度恰为 hash_corpus_size(nstr)；
      off  : c_uint32 数组，长度 nstr+1，off[i..i+1) 为第 i 条串。
    第 0 条为空串，第 i>=1 条是 i-1 的规范 base62 文本。
    """
    size = hash_corpus_size(nstr)
    if data is None:
        data = bytearray(size)
    if len(data) < size:
        raise ValueError("data 容量不足：%d < %d" % (len(data), size))
    if off is None:
        off = (ctypes.c_uint32 * (nstr + 1))()
    if len(off) < nstr + 1:
        raise ValueError("off 长度必须为 nstr+1")
    darr = (ctypes.c_uint8 * len(data)).from_buffer(data)
    got = int(_LIB.p4_hash_corpus_build(
        ctypes.addressof(darr), ctypes.addressof(off), nstr))
    if got == (1 << 64) - 1 or got > len(data):
        raise RuntimeError("p4_hash_corpus_build 失败：%d" % got)
    if got != size:
        raise RuntimeError("语料大小不一致：build=%d size=%d" % (got, size))
    if int(off[nstr]) != got:
        raise RuntimeError("off[nstr]=%d != total=%d" % (int(off[nstr]), got))
    return data, off, got


def hash_batch(data, off, nstr, out=None, seed=HASH_SEED, workers=0):
    """整批哈希，一次 C 调用处理 nstr 条打包串。

    workers=0（默认）走标量内核；workers>=1 走对应线程数的并行入口
    （workers=1 也等价标量）。out 为 c_uint32 数组，缺省新分配。
    返回 out。
    """
    if out is None:
        out = (ctypes.c_uint32 * nstr)()
    if len(out) < nstr:
        raise ValueError("out 长度不足")
    darr = (ctypes.c_uint8 * len(data)).from_buffer(data) if isinstance(data, bytearray) \
        else data
    if isinstance(off, ctypes.Array):
        oarr = off
    else:
        oarr = (ctypes.c_uint32 * (nstr + 1)).from_buffer(off)
    if isinstance(out, ctypes.Array):
        uarr = out
    else:
        uarr = (ctypes.c_uint32 * nstr).from_buffer(out)
    dp = ctypes.addressof(darr)
    op = ctypes.addressof(oarr)
    up = ctypes.addressof(uarr)
    if workers and workers > 1:
        rc = int(_LIB.p4_hash_batch_packed_mt(
            dp, op, nstr, seed & 0xFFFFFFFF, up, int(workers)))
    else:
        rc = int(_LIB.p4_hash_batch_packed(
            dp, op, nstr, seed & 0xFFFFFFFF, up))
    if rc != 0:
        raise RuntimeError("p4_hash_batch 返回错误码 %d" % rc)
    return out


def hash_unique_scan(out, nstr):
    """2^32 bit 位图全量唯一性扫描。

    返回 (rc, distinct, first_dup)：rc=0 全部唯一；rc=1 有碰撞。
    位图每次新建并清零（512 MiB）。
    """
    bits = (ctypes.c_uint8 * HASH_BITSET_BYTES)()
    distinct = _SZ(0)
    dup = _U32(0)
    rc = int(_LIB.p4_hash_unique_scan(
        ctypes.addressof(out), nstr, ctypes.addressof(bits),
        ctypes.byref(distinct), ctypes.byref(dup)))
    return rc, int(distinct.value), int(dup.value)


def u32_array_equal(a, b, n):
    """两个 c_uint32 数组前 n 项是否逐元素相等。"""
    return bool(_LIB.p4_u32_array_equal(
        ctypes.addressof(a), ctypes.addressof(b), n))
