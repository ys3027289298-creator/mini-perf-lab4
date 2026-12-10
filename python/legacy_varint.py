# -*- coding: utf-8 -*-
"""任务描述里的“现状”慢实现，原样复刻用于基线对比。

典型特征（也是它在 1e6 规模要 3 秒级、随规模线性但常数巨大的原因）：

* 纯 Python 逐整数循环，每个 7-bit 组都 ``bytes([...])`` 分配一个
  小 bytes 对象；1e6 个平均 4.7 字节的整数会产生约 470 万个小对象；
* 所有小块塞进一个巨型 list，最后才 ``b"".join``，峰值堆里同时存在
  输入整数列表、数百万个 bytes 对象、指针数组和最终输出；
* 每次编码都过 Python 字节码解释器，没有任何批量/原生加速。

这是“被替换的对象”，性能数字只用于对照，不要在生产管线里使用。
"""


def encode_legacy(values):
    """逐值逐字节的纯 Python LEB128 编码（小块列表 + join）。"""
    chunks = []
    push = chunks.append
    for v in values:
        while True:
            b = v & 0x7F
            v >>= 7
            if v:
                push(bytes((b | 0x80,)))
            else:
                push(bytes((b,)))
                break
    return b"".join(chunks)


def encode_legacy_concat(values):
    """另一种常见写法：直接对不可变 bytes 反复 +=（O(n^2) 拷贝，仅作病理对照）。"""
    out = b""
    for v in values:
        chunk = bytearray()
        while True:
            b = v & 0x7F
            v >>= 7
            if v:
                chunk.append(b | 0x80)
            else:
                chunk.append(b)
                break
        out = out + bytes(chunk)
    return out


def encode_python_bytearray(values):
    """“已经不算差”的纯 Python 写法：单个 bytearray 顺序 append。

    线性复杂度、无逐字节对象，但 1e6 仍要两百多毫秒，达不到 20ms 指标。
    """
    out = bytearray()
    for v in values:
        while True:
            b = v & 0x7F
            v >>= 7
            if v:
                out.append(b | 0x80)
            else:
                out.append(b)
                break
    return bytes(out)


def decode_legacy(data):
    """纯 Python 参考解码器（与 varint.py 的 C 解码器结果交叉验证）。"""
    vals = []
    i = 0
    n = len(data)
    while i < n:
        v = 0
        shift = 0
        while True:
            if i >= n:
                raise ValueError("varint 流截断")
            b = data[i]
            i += 1
            v |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
            if shift > 63:
                raise ValueError("varint 超过 10 字节")
        vals.append(v)
    return vals
