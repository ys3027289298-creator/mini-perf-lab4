# -*- coding: utf-8 -*-
"""bswap32 任务的独立参考实现与数据生成（库侧共享）。

三套互相独立的正确性口径，验收/测试/服务端共用：

* :func:`bytewise_move_flip` —— 任务书点名的“逐字节搬移”参考：
  对每个 4 字节组做 ``[b0,b1,b2,b3] -> [b3,b2,b1,b0]``，只用字节赋值；
* :func:`mask_bswap32` —— 四路掩码/移位的整数参考（与 C 里既有
  ``p4_to_le32`` 同一表达式）；
* :func:`array_byteswap` —— 标准库 ``array.array.byteswap``（C 级等价实现）。

任务书阈值集中在本模块，bench/bswap_acceptance.py 与 server/app.py 都引用。
"""
import array
import sys
import time

MASK32 = 0xFFFFFFFF

# 任务书判定条件的硬阈值
BATCH_HEADLINE_N = 1_000_000
BATCH_LIMIT_1M_MS = 3.0      # 翻一百万个 <= 3 ms
SINGLE_LIMIT_NS = 3.0        # 单个内核 <= 3 ns（C ABI 紧循环口径）
SPEEDUP_LIMIT_X = 30.0       # 比逐条封送旧路径快 >= 30 倍
SCALE_SIZES = [10_000, 100_000, 1_000_000, 10_000_000]  # 一万 -> 一千万
SCENARIO_SINGLE_NS = 88.0    # 任务书给定的现状场景：最内层一次约 88 ns
SCENARIO_1M_MARSHALS = 1_000_000

SEED = 20261211

# 题目点名的边界 + 一组有辨识度的字节向量
SPECIAL_WORDS = [
    0x00000000, 0xFFFFFFFF, 0x00000001, 0x80000000,
    0xFFFFFFFE, 0x7FFFFFFF, 0x55555555, 0xAAAAAAAA,
    0x0F0F0F0F, 0xF0F0F0F0, 0x0000FFFF, 0xFFFF0000,
    0x01020304, 0x11223344, 0xDEADBEEF, 0xCAFEBABE,
]

# 负数按 32 位补码表示参与翻转（与 x & 0xFFFFFFFF 同形态）
NEG_INTS = [-1, -2, -3, -4, -128, -256, -65536, -1000000000,
            -2147483647, -2147483648]


def mask_bswap32(x):
    """四路掩码参考：0x11223344 -> 0x44332211。负数先取 32 位补码。"""
    x &= MASK32
    return (((x & 0x000000FF) << 24) | ((x & 0x0000FF00) << 8)
            | ((x & 0x00FF0000) >> 8) | ((x & 0xFF000000) >> 24)) & MASK32


def bytewise_move_flip(data):
    """逐字节搬移参考（最朴素口径）：每 4 字节组内四个字节倒序搬移。

    接受 bytes/bytearray/memoryview，返回新的 bytes；长度须为 4 的倍数。
    不使用任何 bswap 内置、array.byteswap 或掩码表达式。
    """
    raw = bytes(data)
    n = len(raw)
    if n % 4 != 0:
        raise ValueError("长度不是 4 的倍数：%d" % n)
    out = bytearray(n)
    for i in range(0, n, 4):
        out[i + 0] = raw[i + 3]
        out[i + 1] = raw[i + 2]
        out[i + 2] = raw[i + 1]
        out[i + 3] = raw[i + 0]
    return bytes(out)


def array_byteswap(data):
    """标准库参考：按本机字节序解释为 uint32 后逐词 byteswap，返回 bytes。"""
    a = array.array("I")
    a.frombytes(bytes(data))
    if array.array("I").itemsize != 4:
        raise RuntimeError("平台 array('I') 不是 4 字节")
    a.byteswap()
    return a.tobytes()


def words_to_le_bytes(words):
    """整数词序列 -> 小端 uint32 线字节（服务端序列化路径的入线形态）。"""
    a = array.array("I", (int(w) & MASK32 for w in words))
    if a.itemsize != 4:
        raise RuntimeError("平台 array('I') 不是 4 字节")
    if sys.byteorder != "little":  # pragma: no cover - 本机为小端
        a.byteswap()
    return a.tobytes()


def le_bytes_to_words(raw):
    """小端 uint32 线字节 -> array('I') 整数词。"""
    a = array.array("I")
    a.frombytes(bytes(raw))
    if sys.byteorder != "little":  # pragma: no cover
        a.byteswap()
    return a


def xorshift_words(n, seed=SEED):
    """生成 n 个确定性 uint32 词（array('I')，分块 extend 避免大列表）。"""
    st = (int(seed) ^ 0x9E3779B9) & MASK32 or 1
    out = array.array("I")
    chunk = []
    for _ in range(n):
        st ^= (st << 13) & MASK32
        st ^= st >> 17
        st ^= (st << 5) & MASK32
        st &= MASK32
        chunk.append(st)
        if len(chunk) >= 200_000:
            out.extend(chunk)
            chunk.clear()
    if chunk:
        out.extend(chunk)
    return out


def gen_words(n, pattern="mixed", seed=SEED):
    """生成 n 个 uint32 词。

    pattern: mixed（随机 + 注入全部边界）/ zero / ones / alt / boundary /
             negative（负数补码词循环）。
    """
    if pattern == "zero":
        return array.array("I", [0]) * n
    if pattern == "ones":
        return array.array("I", [MASK32]) * n
    if pattern == "alt":
        return array.array("I", ((0x55555555 if (i & 1) == 0 else 0xAAAAAAAA)
                                 for i in range(n)))
    if pattern == "boundary":
        return array.array("I", (SPECIAL_WORDS[i % len(SPECIAL_WORDS)]
                                 for i in range(n)))
    if pattern == "negative":
        return array.array("I", (NEG_INTS[i % len(NEG_INTS)] & MASK32
                                 for i in range(n)))
    words = xorshift_words(n, seed ^ n)
    for k, v in enumerate(SPECIAL_WORDS):
        if k < n:
            words[k] = v
    words[0] = 0x00000000
    words[1] = 0xFFFFFFFF
    words[n - 1] = 0xFFFFFFFF
    if n >= 2:
        words[n - 2] = 0x00000000
    return words


def byte_position_table(x):
    """返回一个词在“小端内存四字节”和“翻转后四字节”的位置明细。

    用于前端/报告展示四个字节各自的去向：
    输入值 x 的 LE 字节为 b0(LSB)..b3(MSB)，逐字节搬移后为 b3,b2,b1,b0。
    """
    raw = int(x) & MASK32
    in_le = [(raw >> (8 * p)) & 0xFF for p in range(4)]   # 内存位置 0..3
    out_moved = list(reversed(in_le))                     # 搬移后的字节序列
    out_value = mask_bswap32(raw)
    out_le = [(out_value >> (8 * p)) & 0xFF for p in range(4)]
    return {
        "in_value": raw,
        "out_value": out_value,
        "in_le_hex": bytes(in_le).hex(),
        "moved_hex": bytes(out_moved).hex(),
        "out_le_hex": bytes(out_le).hex(),
        "in_bytes": in_le,
        "moved_bytes": out_moved,
        # 每个输入字节落到输出的哪个位置
        "position_map": {p: 3 - p for p in range(4)},
    }


def median(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2]


def best_of(fn, rounds):
    """返回 (最佳秒数, 中位数秒数, 全部秒数)。"""
    ts = []
    for _ in range(rounds):
        t0 = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t0)
    return min(ts), median(ts), ts
