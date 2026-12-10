# -*- coding: utf-8 -*-
"""bswap32 ctypes 绑定与文件流水线的正确性验收。

可独立运行：python3 -I tests/test_bswap_py.py
全部通过退出码 0，否则 1。不依赖 numpy 等第三方包。
"""
import array
import os
import struct
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "python"))
import perf4  # noqa: E402

FAILS = []
CHECKS = 0


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def ref_bswap(x):
    return perf4.bswap32_slow_py(x)


def main():
    print("BSWAP_PY_FAST_PATH=%s" % ("ssse3" if perf4.bswap32_fast_path() else "scalar"))

    # 1) 边界与固定向量（题目点名：0 与全一）
    edge = {
        0x00000000: 0x00000000,
        0xFFFFFFFF: 0xFFFFFFFF,
        0x11223344: 0x44332211,
        0x01020304: 0x04030201,
        0x80000000: 0x00000080,
        0x00000001: 0x01000000,
        0xDEADBEEF: 0xEFBEADDE,
    }
    for x, want in edge.items():
        got = perf4.bswap32(x)
        check(got == want, "scalar bswap(0x%08x)=0x%08x want 0x%08x" % (x, got, want))
        check(perf4.bswap32(perf4.bswap32(x)) == x,
              "double call must restore 0x%08x" % x)

    # 2) 两万随机值：ctypes 单值 vs 纯 Python 参考 + 往返
    seed = 123456789
    rnd = []
    for _ in range(20000):
        seed = (seed * 1664525 + 1013904223) & 0xFFFFFFFF
        rnd.append(seed)
    for x in rnd:
        check(perf4.bswap32(x) == ref_bswap(x), "oracle mismatch x=0x%08x" % x)
        check(perf4.bswap32(perf4.bswap32(x)) == x, "roundtrip x=0x%08x" % x)

    # 3) 百万字节级批量：bytearray 原地翻转，与 array.byteswap / 参考对拍
    n = 1_000_000
    words = array.array("I", ((i * 2654435761 + 17) & 0xFFFFFFFF for i in range(n)))
    check(words.itemsize == 4, "platform array('I') must be 4 bytes")
    orig_bytes = words.tobytes()

    buf = bytearray(orig_bytes)
    ret = perf4.bswap32_inplace(buf)
    check(ret is buf, "bswap32_inplace should return the same buffer")

    ref_arr = array.array("I", words)
    ref_arr.byteswap()  # 标准库等价实现（本机小端，逐 4 字节反转）
    ref_bytes = ref_arr.tobytes()

    def first_diff(a, b):
        for i in range(min(len(a), len(b))):
            if a[i] != b[i]:
                return i
        return -1 if len(a) == len(b) else min(len(a), len(b))

    check(bytes(buf) == ref_bytes,
          "bytearray bulk mismatch vs array.byteswap, first diff at %r"
          % first_diff(bytes(buf), ref_bytes))

    # 与逐字参考在抽样位置比对整字
    got_words = array.array("I")
    got_words.frombytes(bytes(buf))
    sample_ok = all(got_words[i] == ref_bswap(words[i]) for i in range(0, n, 997))
    check(sample_ok, "bulk sample vs pure-python reference failed")

    # 再翻一次必须逐字节回到原始文件字节
    perf4.bswap32_inplace(buf)
    check(bytes(buf) == orig_bytes, "second bulk swap must restore original bytes")

    # 4) bytes 拷贝路径不改源，返回新字节
    out = perf4.bswap32_bytes(orig_bytes)
    check(isinstance(out, bytes) and len(out) == len(orig_bytes),
          "bswap32_bytes length/type")
    check(orig_bytes == words.tobytes(), "bswap32_bytes modified its input")
    check(out == ref_bytes, "bswap32_bytes content mismatch")
    check(perf4.bswap32_bytes(b"") == b"", "empty bytes -> empty")

    # copy_into：复用预分配 dst，源不变，结果一致；长度/类型错误
    dst = bytearray(len(orig_bytes))
    written = perf4.bswap32_copy_into(orig_bytes, dst)
    check(written == len(orig_bytes) and bytes(dst) == ref_bytes,
          "bswap32_copy_into bytearray dst mismatch")
    check(orig_bytes == words.tobytes(), "copy_into modified source")
    dst_mv = memoryview(bytearray(len(orig_bytes)))
    perf4.bswap32_copy_into(memoryview(orig_bytes), dst_mv)
    check(dst_mv.tobytes() == ref_bytes, "bswap32_copy_into memoryview dst mismatch")
    try:
        perf4.bswap32_copy_into(orig_bytes, bytearray(len(orig_bytes) - 4))
        check(False, "copy_into length mismatch should raise")
    except ValueError:
        pass

    # memoryview（只读与可写）
    mv_out = perf4.bswap32_bytes(memoryview(orig_bytes))
    check(mv_out == ref_bytes, "memoryview bytes input mismatch")
    wmv = memoryview(bytearray(orig_bytes))
    perf4.bswap32_inplace(wmv)
    check(wmv.tobytes() == ref_bytes, "writable memoryview inplace mismatch")

    # array('I') 直接原地
    arr = array.array("I", words)
    perf4.bswap32_inplace(arr)
    check(arr.tobytes() == ref_bytes, "array('I') inplace mismatch")

    # 高层词序列接口 + 两次复原
    many = perf4.bswap32_array_words([0x11223344, 0, 0xFFFFFFFF, 0x01020304])
    check(many.tolist() == [0x44332211, 0, 0xFFFFFFFF, 0x04030201],
          "bswap32_array_words vectors: %r" % many.tolist())
    perf4.bswap32_inplace(many)
    check(many.tolist() == [0x11223344, 0, 0xFFFFFFFF, 0x01020304],
          "bswap32_array_words double swap")

    # 5) 长度/类型错误
    for bad in (bytearray(b"\x01\x02\x03"), b"\x01\x02", memoryview(b"\x00" * 3)):
        try:
            perf4.bswap32_bytes(bad)
            check(False, "odd length should raise for %r" % (bytes(bad),))
        except ValueError:
            pass
    try:
        perf4.bswap32_inplace(b"immutable")
        check(False, "inplace on bytes should raise TypeError")
    except TypeError:
        pass

    # 6) 模拟真实链路：值写文件 -> 读入 -> 批量转换 -> 按大端序列化核对 -> 再翻回
    with tempfile.TemporaryDirectory(prefix="bswap_py_") as td:
        path = os.path.join(td, "values_100k.bin")
        m = 100_000
        ws = array.array("I", ((i * 7919 + 3) & 0xFFFFFFFF for i in range(m)))
        with open(path, "wb") as f:
            f.write(ws.tobytes())
        with open(path, "rb") as f:
            raw = f.read()
        check(len(raw) == m * 4, "file size")
        wire = bytearray(raw)
        perf4.bswap32_inplace(wire)
        # 转换后的前 64 字节必须等于前 16 个值的大端序列化
        expect_head = b"".join(struct.pack(">I", ws[i]) for i in range(16))
        check(bytes(wire[:64]) == expect_head,
              "converted buffer is big-endian wire serialization")
        # 用 struct 全量解包抽样核对
        for i in (0, 1, 12345, 50000, m - 1):
            (be,) = struct.unpack_from(">I", wire, i * 4)
            check(be == ws[i], "file pipeline word %d: %08x != %08x" % (i, be, ws[i]))
        # 调两次回到文件原值
        perf4.bswap32_inplace(wire)
        check(bytes(wire) == raw, "file pipeline double swap restores file bytes")

    print("TEST_BSWAP_PY checks=%d failures=%d -> %s"
          % (CHECKS, len(FAILS), "FAIL" if FAILS else "PASS"))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
