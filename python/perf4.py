# -*- coding: utf-8 -*-
"""ctypes 绑定。

既有例程逐条调用（基线：每个值一次 ctypes 封送）。
新增批量循环右转路径（任务书口径：转 k 位后最低 k 位是原最高 k 位，
位映射为 输入第 i 位 -> 输出第 (i+k) & 31 位）：

    perf4.rotr_batch(values, k)      # 整批一次 C 调用，返回新 array('I')
    perf4.rotr_inplace(buf, k)      # 原地整批一次 C 调用（array/bytearray/memoryview/numpy）
    perf4.rotr_task(x, k)           # 单值（每次一次封送，仅对照）

批量入口把整批压成一次 C 调用：输入/输出都是连续 uint32 内存，
C 侧单遍读一次写一次，Python 不做任何逐元素搬运。
C 内核按 CPU 运行时分派 AVX-512 rolv / AVX2 / 标量，
大缓冲再按块分给多个线程，线程数可用环境变量 P4_ROTR_WORKERS 调整。
"""
import array
import ctypes
import os
import sys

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

_LIB.p4_popcount.argtypes = [_U]; _LIB.p4_popcount.restype = ctypes.c_uint
_LIB.p4_crc32.argtypes = [_CP, _SZ]; _LIB.p4_crc32.restype = _U
_LIB.p4_crc32_slow.argtypes = [_CP, _SZ]; _LIB.p4_crc32_slow.restype = _U
_LIB.p4_adler32.argtypes = [_CP, _SZ]; _LIB.p4_adler32.restype = _U
_LIB.p4_bitmap_count.argtypes = [_CP, _SZ]; _LIB.p4_bitmap_count.restype = _SZ
_LIB.p4_reverse_bits.argtypes = [_U]; _LIB.p4_reverse_bits.restype = _U
_LIB.p4_swap16.argtypes = [_U]; _LIB.p4_swap16.restype = _U

# ---- 批量右转（任务书口径）的 ABI：一个 C 调用完成整批 ----
_batch_call = _LIB.p4_rotr_batch
_batch_call.argtypes = [ctypes.c_void_p, _SZ, ctypes.c_void_p, _U]
_batch_call.restype = ctypes.c_int

_parallel_call = _LIB.p4_rotr_parallel
_parallel_call.argtypes = [ctypes.c_void_p, _SZ, _U]
_parallel_call.restype = None

_task_u32_call = _LIB.p4_rotr_task_u32
_task_u32_call.argtypes = [_U, _U]
_task_u32_call.restype = _U

_dispatch_call = _LIB.p4_rotr_dispatch
_dispatch_call.argtypes = []
_dispatch_call.restype = ctypes.c_int

_workers_call = _LIB.p4_rotr_workers
_workers_call.argtypes = []
_workers_call.restype = ctypes.c_uint

MASK32 = 0xFFFFFFFF


def popcount(x): return _LIB.p4_popcount(x)
def crc32(b): return _LIB.p4_crc32(b, len(b))
def crc32_slow(b): return _LIB.p4_crc32_slow(b, len(b))
def adler32(b): return _LIB.p4_adler32(b, len(b))
def bitmap_count(bm, nbits): return _LIB.p4_bitmap_count(bm, nbits)
def reverse(x): return _LIB.p4_reverse_bits(x)
def swap16(x): return _LIB.p4_swap16(x)


def rotr_task(x, k):
    """单值任务书口径右转。k 任意整数，内部 & 31；k=0/32 返回原值。"""
    return int(_task_u32_call(x & MASK32, k & MASK32))


def rotr_dispatch():
    """当前 C 分派级别：'avx512' / 'avx2' / 'scalar'。"""
    return {2: "avx512", 1: "avx2", 0: "scalar"}.get(_dispatch_call(), "scalar")


def rotr_workers():
    """当前生效的批处理线程数。"""
    return int(_workers_call())


def _u32_view(buf, name):
    """把可写连续缓冲解释成整块 uint32 视图，返回 (ctypes 数组, 元素数)。

    接受 array('I'/'L'/'i'...)、bytearray、memoryview、numpy uint32/int32 等
    任何支持可写缓冲区协议且字节长度是 4 的倍数的对象。不做逐元素拷贝。
    """
    try:
        mv = memoryview(buf)
    except TypeError:
        raise TypeError("%s 必须是支持缓冲区协议的连续内存，收到 %r" % (name, type(buf)))
    if mv.readonly:
        raise TypeError("%s 必须是可写缓冲（bytes 只读，请用 rotr_batch）" % name)
    if not mv.c_contiguous:
        raise ValueError("%s 必须是 C 连续内存" % name)
    if mv.nbytes % 4:
        raise ValueError("%s 的字节长度必须是 4 的倍数，当前 %d" % (name, mv.nbytes))
    n = mv.nbytes // 4
    if n == 0:
        return None, 0
    return (ctypes.c_uint32 * n).from_buffer(mv), n


def rotr_inplace(buf, k):
    """原地按任务书口径旋转整个 uint32 缓冲，整批一次 C 调用，返回 buf 本身。

    典型用法（三亿/六亿个值不额外分配输出）：
        a = array('I', ...)        # 或 numpy 的 uint32 数组
        perf4.rotr_inplace(a, 5)   # 只有一次 C 调用，无 Python 侧逐元素循环
    """
    k &= 31
    if not k:
        return buf
    view, n = _u32_view(buf, "buf")
    if n == 0:
        return buf
    _parallel_call(ctypes.addressof(view), n, k)
    return buf


def _marshal_in(values):
    """输入归一为 array('I') 连续缓冲；已是 array('I') 时零拷贝复用。"""
    if isinstance(values, array.array):
        if values.typecode == "I" and values.itemsize == 4:
            return values
        return array.array("I", (int(v) & MASK32 for v in values))
    if isinstance(values, (bytes, bytearray, memoryview)):
        raw = bytes(values)
        if len(raw) % 4:
            raise ValueError("字节长度不是 4 的倍数，无法按 uint32 批处理")
        # 走与 little-endian 一致的线格式；大端机器上先翻字节再让 C 按本机序读。
        b = array.array("I")
        b.frombytes(raw)
        if sys.byteorder != "little":
            b.byteswap()
        return b
    try:
        return array.array("I", (int(v) & MASK32 for v in values))
    except (TypeError, ValueError):
        raise TypeError("无法把 %r 当作一串 32 位整数" % (type(values),))


def rotr_batch(values, k, out=None):
    """整批按任务书口径循环右转，返回 array('I')。

    参数
    ----
    values : array('I') / list / tuple / bytes-like，按 32 位无符号词解释
             （负数取补码 & 0xFFFFFFFF）。
    k      : 任意整数，内部 & 31；k=0 或 32 时原样返回一份副本。
    out    : 可选，预分配的同长度 array('I')，复用以避免每批重新分配。
    返回
    ----
    out，长度与输入相同。整批只发生一次 C 调用。
    """
    in_buf = _marshal_in(values)
    n = len(in_buf)
    if out is None:
        out = array.array("I", [0]) * n
    else:
        if not isinstance(out, array.array) or out.typecode != "I":
            raise TypeError("out 必须是 array('I')")
        if len(out) != n:
            raise ValueError("out 长度必须与输入一致：%d != %d" % (len(out), n))
    if n == 0:
        return out
    inv = (ctypes.c_uint32 * n).from_buffer(in_buf)
    outv = (ctypes.c_uint32 * n).from_buffer(out)
    rc = _batch_call(ctypes.addressof(inv), n, ctypes.addressof(outv), k & 31)
    if rc != 0:
        raise ValueError("p4_rotr_batch 返回错误码 %d" % rc)
    return out


def rotr_into(values, out, k):
    """把 values 旋转后写入已有 array('I') out；返回 out。等价 rotr_batch(values, k, out)。"""
    return rotr_batch(values, k, out)


def rotr_slow_py(x, k):
    """纯 Python 逐位参考（任务书口径）：把第 i 位搬到 (i+k)&31 的位置，用于对拍。"""
    k &= 31
    if not k:
        return x & MASK32
    x &= MASK32
    r = 0
    for i in range(32):
        if x & (1 << i):
            r |= 1 << ((i + k) & 31)
    return r
