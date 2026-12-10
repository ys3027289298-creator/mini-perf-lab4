# -*- coding: utf-8 -*-
"""
纯 Python 基线实现（不依赖 C 扩展），作为「快的倍数」的对照基准；
另含一个朴素 ctypes 写法，复现采样时看到的「内存多占输出一倍」。
"""
import ctypes
import os
import sys

# 同时兼容「import python.baseline」与「sys.path 含 python/ 后 import baseline」
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import perf4 as _p4  # noqa: E402


def _nib(c):
    if '0' <= c <= '9':
        return ord(c) - ord('0')
    if 'a' <= c <= 'f':
        return ord(c) - ord('a') + 10
    if 'A' <= c <= 'F':
        return ord(c) - ord('A') + 10
    return -1


def hex_decode_pure(s):
    """逐字符纯 Python 解码。失败返回 None。"""
    if isinstance(s, (bytes, bytearray)):
        s = s.decode('latin1')
    n = len(s)
    if n % 2:
        return None
    out = bytearray(n // 2)
    for i in range(0, n, 2):
        h, l = _nib(s[i]), _nib(s[i + 1])
        if h < 0 or l < 0:
            return None
        out[i // 2] = (h << 4) | l
    return bytes(out)


def hex_decode_naive_ctypes(s):
    """
    朴素绑定：先开一块 ctypes 输出缓冲（≈ 输出大小），再用 bytearray
    逐字节拷一份返回 —— 峰值时两块同尺寸缓冲并存，额外占用恰好约等于
    一倍输出，正是采样里观察到的现象。失败返回 None。
    """
    if isinstance(s, str):
        s = s.encode('ascii')
    n = len(s)
    if n % 2:
        return None
    m = n // 2
    raw = (ctypes.c_uint8 * m)()                       # 第一块：输出大小
    rc = _p4._LIB.p4_hex_decode(s, n, raw, m)
    if rc < 0:
        return None
    result = bytearray(m)                              # 第二块：再一份输出
    for i in range(m):
        result[i] = raw[i]
    return bytes(result)
