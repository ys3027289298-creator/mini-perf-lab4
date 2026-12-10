# -*- coding: utf-8 -*-
"""bswap32 ctypes 绑定与整批两次封送契约的 Python 验收测试。

可独立运行：python3 -I tests/test_bswap_py.py
全部通过退出码 0，否则 1。只用标准库。大规模四档（1万..1000万）的
阈值验收在 bench/bswap_acceptance.py；C 侧全量对拍在 tests/test_bswap_c.c。
"""
import array
import os
import struct
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "python"))
import perf4  # noqa: E402
import bswap_ref as ref  # noqa: E402

FAILS = []
CHECKS = 0


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILS.append(msg)
        print("FAIL:", msg)


def main():
    print("BSWAP_PY_FAST_PATH=%s" % perf4.bswap32_kernel_name())

    # 1) 边界与固定向量（题目点名：0 与全一；评估脚本的固定口令）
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
        check(got == want, "scalar bswap(0x%08X)=0x%08X want 0x%08X"
              % (x, got, want))
        check(perf4.bswap32(perf4.bswap32(x)) == x,
              "double call must restore 0x%08X" % x)
        check(perf4.bswap32_slow_py(x) == want,
              "pure-python mask reference mismatch for 0x%08X" % x)

    # 仓库自带序列化例程在本机同为字节反转语义
    for fn in (perf4.to_le32, perf4.to_be32, perf4.from_le32, perf4.from_be32):
        check(fn(0x11223344) == 0x44332211,
              "serialization routine %s mismatch" % fn.__name__)

    # 2) 四个字节各自的位置：256 值 × 4 位置全矩阵（经批量 API 落字节）
    for p in range(4):
        for b in range(256):
            x = b << (8 * p)
            out = perf4.bswap_batch([x])
            check(out[0] == ref.mask_bswap32(x),
                  "position matrix integer p=%d b=0x%02X" % (p, b))
            raw = x.to_bytes(4, "little")
            moved = perf4.bswap32_bytes(raw)
            check(moved[3 - p] == b,
                  "position matrix byte p=%d b=0x%02X got byte %d=0x%02X"
                  % (p, b, 3 - p, moved[3 - p]))

    # 3) 两万随机值：ctypes 单值 vs 掩码参考 + 往返
    seed = 123456789
    rnd = []
    for _ in range(20000):
        seed = (seed * 1664525 + 1013904223) & 0xFFFFFFFF
        rnd.append(seed)
    for x in rnd:
        check(perf4.bswap32(x) == ref.mask_bswap32(x),
              "random scalar mismatch x=0x%08X" % x)
        check(perf4.bswap32(perf4.bswap32(x)) == x,
              "random roundtrip x=0x%08X" % x)

    # 4) bswap_batch 整数契约：list（含负数补码）、返回 array('I')
    data = [0, 1, 2, 3, 0xFFFFFFFF, 0x80000000, -1, -2, -2147483648]
    out = perf4.bswap_batch(data)
    check(isinstance(out, array.array) and out.typecode == "I",
          "bswap_batch must return array('I')")
    expect = [ref.mask_bswap32(v) for v in data]
    check(out.tolist() == expect, "bswap_batch list contract: %r != %r"
          % (out.tolist(), expect))
    check(perf4.bswap_batch([]).tolist() == [], "empty batch -> empty array")

    # 复用调用方缓冲
    words = ref.gen_words(10000, "mixed", seed=7)
    dst = array.array("I", [0]) * len(words)
    ret = perf4.bswap_batch(words, dst)
    check(ret is dst, "bswap_batch should reuse caller out buffer")
    check(dst.tobytes() == ref.bytewise_move_flip(words.tobytes()),
          "reused-buffer batch must equal literal byte-move reference")

    # 5) 封送计数：整批恰好 1 次进封送 + 1 次出封送 + 1 次 C 调用
    stat = {"in": 0, "out": 0, "c": 0}
    oi, oo, oc = perf4._marshal_in, perf4._marshal_out, perf4._batch_call

    def cin(v):
        stat["in"] += 1
        return oi(v)

    def cout(v):
        stat["out"] += 1
        return oo(v)

    def ccall(*a, **k):
        stat["c"] += 1
        return oc(*a, **k)

    perf4._marshal_in = cin
    perf4._marshal_out = cout
    perf4._batch_call = ccall
    try:
        perf4.bswap_batch([1, 2, 3, -1, 0xFFFFFFFF])
    finally:
        perf4._marshal_in = oi
        perf4._marshal_out = oo
        perf4._batch_call = oc
    check(stat == {"in": 1, "out": 1, "c": 1},
          "batch must cross marshals exactly {in:1,out:1,c:1}, got %r" % stat)

    # 6) 一百万批量：与逐字节搬移参考、array.byteswap 逐字节一致；双翻复原
    n = 1_000_000
    big = ref.gen_words(n, "mixed", seed=20261211)
    check(big.itemsize == 4, "platform array('I') must be 4 bytes")
    orig_bytes = big.tobytes()
    bulk = perf4.bswap_batch(big)
    check(bulk.tobytes() == ref.bytewise_move_flip(orig_bytes),
          "1M batch != literal byte-move reference (full)")
    check(bulk.tobytes() == ref.array_byteswap(orig_bytes),
          "1M batch != array.byteswap (full)")

    buf = bytearray(orig_bytes)
    check(perf4.bswap32_inplace(buf) is buf, "inplace returns same bytearray")
    check(bytes(buf) == ref.bytewise_move_flip(orig_bytes),
          "1M inplace != byte-move reference")
    perf4.bswap32_inplace(buf)
    check(bytes(buf) == orig_bytes, "second inplace swap restores all bytes")

    # 评估脚本里的固定口令形态
    pat = bytearray([0x11, 0x22, 0x33, 0x44] * 4)
    perf4.bswap32_inplace(pat)
    check(pat[:8].hex() == "4433221144332211",
          "evaluator pattern inplace head: %s" % pat[:8].hex())
    perf4.bswap32_inplace(pat)
    check(pat[:8].hex() == "1122334411223344", "evaluator pattern double back")

    # 7) bytes / copy_into / memoryview / array 各路径
    moved = ref.bytewise_move_flip(orig_bytes[:4096])
    check(perf4.bswap32_bytes(orig_bytes[:4096]) == moved,
          "bswap32_bytes content mismatch")
    check(orig_bytes == big.tobytes(), "bswap32_bytes modified input")
    check(perf4.bswap32_bytes(b"") == b"", "empty bytes -> empty")

    dst = bytearray(4096)
    written = perf4.bswap32_copy_into(orig_bytes[:4096], dst)
    check(written == 4096 and bytes(dst) == moved, "copy_into bytearray mismatch")
    mv_dst = memoryview(bytearray(4096))
    perf4.bswap32_copy_into(memoryview(orig_bytes[:4096]), mv_dst)
    check(mv_dst.tobytes() == moved, "copy_into memoryview mismatch")
    wmv = memoryview(bytearray(orig_bytes[:4096]))
    perf4.bswap32_inplace(wmv)
    check(wmv.tobytes() == moved, "writable memoryview inplace mismatch")
    orig1024 = big[:1024].tobytes()
    arr = array.array("I", big[:1024])
    perf4.bswap32_inplace(arr)
    check(arr.tobytes() == ref.bytewise_move_flip(orig1024),
          "array('I') inplace equals byte-move reference")
    check(arr.tobytes() == ref.array_byteswap(orig1024),
          "array('I') inplace equals array.byteswap oracle")

    many = perf4.bswap32_array_words([0x11223344, 0, 0xFFFFFFFF, 0x01020304])
    check(many.tolist() == [0x44332211, 0, 0xFFFFFFFF, 0x04030201],
          "array_words vectors: %r" % many.tolist())

    # 8) 长度/类型错误
    for bad in (bytearray(b"\x01\x02\x03"), b"\x01\x02", memoryview(b"\x00" * 3)):
        try:
            perf4.bswap32_bytes(bad)
            check(False, "odd length should raise for %r" % bytes(bad))
        except ValueError:
            pass
    try:
        perf4.bswap32_inplace(b"immutable")
        check(False, "inplace on bytes should raise TypeError")
    except TypeError:
        pass
    try:
        perf4.bswap32_copy_into(b"\x11\x22\x33\x44", bytearray(3))
        check(False, "copy_into short dst should raise")
    except ValueError:
        pass

    # 9) 真实序列化链路：值 -> 小端文件 -> 读入批量翻转 -> 大端线序核对 -> 翻回
    with tempfile.TemporaryDirectory(prefix="bswap_py_") as td:
        path = os.path.join(td, "values_100k.bin")
        m = 100_000
        ws = ref.gen_words(m, "mixed", seed=99)
        with open(path, "wb") as f:
            f.write(ws.tobytes())
        with open(path, "rb") as f:
            raw = f.read()
        wire = bytearray(raw)
        perf4.bswap32_inplace(wire)
        expect_head = b"".join(struct.pack(">I", ws[i]) for i in range(16))
        check(bytes(wire[:64]) == expect_head,
              "converted buffer must be big-endian wire serialization")
        for i in (0, 1, 12345, 50000, m - 1):
            (be,) = struct.unpack_from(">I", wire, i * 4)
            check(be == ws[i], "wire word %d: %08x != %08x" % (i, be, ws[i]))
        perf4.bswap32_inplace(wire)
        check(bytes(wire) == raw, "file pipeline double swap restores bytes")

    print("TEST_BSWAP_PY checks=%d failures=%d -> %s"
          % (CHECKS, len(FAILS), "FAIL" if FAILS else "PASS"))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
