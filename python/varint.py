# -*- coding: utf-8 -*-
"""批量变长整数编码的 Python 入口。

三层实现，按输入类型自动选择最快路径：

1. ``pvarint`` CPython 扩展（``make`` 时构建）：直接吃 ``list/tuple``
   或任意可迭代整数，在 C 内完成 PyLong 转换 + LEB128 发射，
   1e6 列表端到端约几毫秒；
2. ctypes 批量接口：输入是 ``array('Q'/'q')``、numpy uint64 数组、
   ``memoryview`` 等连续缓冲时零拷贝传入 C；
3. 回退：把普通可迭代对象收进 ``array('Q')`` 再走 ctypes（正确但多一次转换）。

线格式：无符号 LEB128（与 ``p4_varint_encode`` 相同），0 -> ``b'\\x00'``，
每个 uint64 最多 10 字节。``signed=True`` 时先用 zigzag 映射到 uint64，
可编码 int64（含负数），同样最多 10 字节。
"""
import array as _array
import ctypes
import importlib.util
import os
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

try:
    import perf4  # noqa: E402
except RuntimeError:
    # 允许绕过 make 直接跑脚本：缺库时先构建一次。
    subprocess.run(["make", "-C", _ROOT, "all"],
                   check=False, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)
    import perf4  # noqa: E402

_LIB = perf4._LIB
_SIZE_MAX = perf4._SIZE_MAX

_c_uint64 = ctypes.c_uint64
_c_int64 = ctypes.c_int64
_c_uint8 = ctypes.c_uint8
_c_size_t = ctypes.c_size_t


def _load_extension():
    suffix = sysconfig_ext_suffix()
    candidates = [
        os.path.join(_ROOT, "build", "plain", "pvarint" + suffix),
        os.path.join(_ROOT, "build", "asan", "pvarint" + suffix),
        os.path.join(_HERE, "pvarint" + suffix),
    ]
    for path in candidates:
        if os.path.isfile(path):
            try:
                spec = importlib.util.spec_from_file_location("pvarint", path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return mod
            except Exception:
                continue
    return None


def sysconfig_ext_suffix():
    try:
        import sysconfig
        return sysconfig.get_config_var("EXT_SUFFIX") or ".so"
    except Exception:
        return ".so"


_EXT = _load_extension()


def extension_available():
    """CPython 扩展热路径是否可用。"""
    return _EXT is not None


def bound(n):
    """n 个值编码后的字节数最坏上界（10*n）。"""
    return n * 10


def _is_raw_u64_buffer(values):
    """判断 values 是否为可零拷贝读取的连续 64 位整数缓冲。"""
    if isinstance(values, _array.array):
        return values.typecode in ("Q", "q") and values.itemsize == 8
    # numpy 数组（若环境装有）：dtype 为 uint64/int64 且 C 连续
    try:
        import numpy as np
        if isinstance(values, np.ndarray):
            return (values.dtype == np.uint64 or values.dtype == np.int64) \
                and values.flags["C_CONTIGUOUS"] and values.itemsize == 8
    except Exception:
        pass
    if isinstance(values, memoryview):
        return values.itemsize == 8 and values.format in ("Q", "q", "@Q", "@q") \
            and values.contiguous
    return False


def _buffer_ctypes_array(values, signed):
    """把连续 64 位缓冲包成 ctypes 数组（零拷贝），返回 (ct_arr, n, keep)。"""
    if isinstance(values, _array.array):
        n = len(values)
        ct = (_c_int64 * n).from_buffer(values) if signed \
            else (_c_uint64 * n).from_buffer(values)
        return ct, n, values
    try:
        import numpy as np
        if isinstance(values, np.ndarray):
            arr = values if values.dtype == (np.int64 if signed else np.uint64) \
                else np.ascontiguousarray(values, dtype=np.int64 if signed else np.uint64)
            n = arr.size
            ct = (_c_int64 * n).from_buffer(arr) if signed \
                else (_c_uint64 * n).from_buffer(arr)
            return ct, n, arr
    except Exception:
        pass
    if isinstance(values, memoryview):
        n = len(values)
        if values.readonly:
            # 只读 memoryview 不能 from_buffer 共享，拷贝一份再传入。
            ct = (_c_int64 * n).from_buffer_copy(values) if signed \
                else (_c_uint64 * n).from_buffer_copy(values)
        else:
            ct = (_c_int64 * n).from_buffer(values) if signed \
                else (_c_uint64 * n).from_buffer(values)
        return ct, n, values
    raise TypeError("不支持的缓冲类型")


def encode(values, signed=False):
    """把一批整数编成 LEB128 字节流，返回 ``bytes``。

    ``values`` 可以是 list/tuple/任意可迭代 int，或 array('Q'/'q')、
    numpy uint64/int64 数组、memoryview。非负整数走无符号格式；
    ``signed=True`` 时按 zigzag 编码 int64。
    """
    # 1) list/tuple/普通可迭代：优先 C 扩展一次完成转换+编码。
    if _EXT is not None and not _is_raw_u64_buffer(values):
        return _EXT.encode_ints(values, bool(signed))

    # 2) 连续 64 位缓冲：ctypes 零拷贝。
    if _is_raw_u64_buffer(values):
        ct_in, n, _keep = _buffer_ctypes_array(values, signed)
        cap = n * 10
        out = bytearray(cap)
        ct_out = (_c_uint8 * cap).from_buffer(out)
        fn = _LIB.p4_zigzag_encode_batch if signed else _LIB.p4_varint_encode_batch
        k = fn(ctypes.addressof(ct_in), n, ctypes.addressof(ct_out), cap)
        if k == 0 and n != 0:
            raise RuntimeError("批量编码失败（容量或参数错误）")
        # 直接从 C 缓冲拷出精确长度的 bytes，避免 bytearray 切片的二次拷贝。
        return ctypes.string_at(ctypes.addressof(ct_out), k)

    # 3) 回退：收进 array 再走 ctypes。
    arr = _array.array("q" if signed else "Q", values)
    return encode(arr, signed=signed)


def decode(data, signed=False):
    """把 LEB128 字节流解码为 ``array('Q')``（signed 时为 ``array('q')``）。

    直接写入预分配数组，不产生逐值 Python 整数对象；适合服务端按需读块。
    """
    if isinstance(data, (bytes, bytearray, memoryview)):
        nbytes = len(data)
    else:
        raise TypeError("data 必须是 bytes/bytearray/memoryview")
    if nbytes == 0:
        return _array.array("q" if signed else "Q")

    # 终止字节数 == 值个数（合法流）；用 C 计数，避免 Python 扫 50MB。
    if isinstance(data, bytes):
        ct_in = (_c_uint8 * nbytes).from_buffer_copy(data)
    elif isinstance(data, memoryview) and data.readonly:
        ct_in = (_c_uint8 * nbytes).from_buffer_copy(data)
    else:
        ct_in = (_c_uint8 * nbytes).from_buffer(data)  # bytearray/可写 mv
    count = _LIB.p4_varint_count_terms(ctypes.addressof(ct_in), nbytes)

    out = _array.array("q" if signed else "Q", [0]) * count
    ct_out = (_c_int64 * count).from_buffer(out) if signed \
        else (_c_uint64 * count).from_buffer(out)
    fn = _LIB.p4_zigzag_decode_batch if signed else _LIB.p4_varint_decode_batch
    rc = fn(ctypes.addressof(ct_in), nbytes, ctypes.addressof(ct_out), count)
    if rc == _SIZE_MAX:
        raise ValueError("损坏的 varint 字节流（截断/超长/溢出）")
    if rc != count:
        del out[rc:]
    return out


def decode_list(data, signed=False):
    """解码为 Python ``list[int]``（便利/交叉校验；大批量用 :func:`decode`）。"""
    if _EXT is not None:
        return _EXT.decode_list(data, bool(signed))
    return decode(data, signed=signed).tolist()


def crc32(data):
    """复用 libperf4 的查表 CRC32，给归档块做完整性校验。"""
    if isinstance(data, bytearray):
        data = bytes(data)
    return _LIB.p4_crc32(data, len(data))


# 参考用的纯 Python 单值编解码（测试交叉验证，不参与热路径）。
def py_encode_one(v):
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def py_decode_all(buf):
    vals = []
    i = 0
    while i < len(buf):
        v = 0
        shift = 0
        while True:
            b = buf[i]
            i += 1
            v |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        vals.append(v)
    return vals
