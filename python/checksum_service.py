# -*- coding: utf-8 -*-
"""校验服务层：服务端编解码路径上的整批 CRC32。

任务书的八条判据在这一层的对应关系：

* ``checksum(data)`` 对整段数据发起**一次** ctypes 批量调用
  （``perf4.crc32`` -> C 查表内核），1 MiB 整批只过两次封送：
  输入缓冲交入一次、标量结果交回一次。
* ``checksum_blocks(data, block_size)`` 对“每块一个值”的场景同样只发
  **一次** C 调用（``p4_crc32_blocks``）：整段输入交入、uint32 结果
  数组交回，块值在 C 内逐块算出。
* 结果与逐位算法完全一致（同一 CRC32/ISO-HDLC 定义），空输入为 0；
  C 内核只用常量表与栈，不做随长度增长的堆分配。

``MarshalLedger`` 记录经过本服务层的整批调用数，可与
``perf4.crc32_stats()`` 的 C 内核边界计数交叉核对。
"""
import time
import uuid

import perf4

DEFAULT_BLOCK_SIZE = 4096
U32_MASK = 0xFFFFFFFF


def bitwise_crc32(data):
    """独立的纯 Python 逐位 CRC32 参考实现（验收/测试的第四、八条口径）。

    与 C 侧 ``p4_crc32_slow`` 同一定义：反射多项式 0xEDB88320，
    初值/异或输出 0xFFFFFFFF。空输入返回 0。
    """
    c = U32_MASK
    for byte in data:
        c ^= byte
        for _ in range(8):
            if c & 1:
                c = (c >> 1) ^ 0xEDB88320
            else:
                c >>= 1
    return c ^ U32_MASK


class MarshalLedger:
    """整批封送账本：每次整批调用记 1 次边界调用、2 次方向封送。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.whole_calls = 0
        self.block_calls = 0
        self.whole_bytes = 0
        self.block_bytes = 0
        self.block_values = 0

    def record_whole(self, nbytes):
        self.whole_calls += 1
        self.whole_bytes += int(nbytes)

    def record_blocks(self, nbytes, nblocks):
        self.block_calls += 1
        self.block_bytes += int(nbytes)
        self.block_values += int(nblocks)

    def report(self):
        calls = self.whole_calls + self.block_calls
        return {
            "whole_batch_calls": self.whole_calls,
            "block_batch_calls": self.block_calls,
            "total_batch_calls": calls,
            # 每批：输入缓冲一次封送进 + 结果（标量/数组）一次封送出
            "marshal_crossings": 2 * calls,
            "whole_bytes": self.whole_bytes,
            "block_bytes": self.block_bytes,
            "block_values": self.block_values,
        }


# 进程级默认账本；服务端每个请求走同一进程，统计可直接进 /api/health。
LEDGER = MarshalLedger()


def _to_bytes(data):
    if isinstance(data, bytes):
        return data
    return bytes(data)


def checksum(data, ledger=None):
    """整段校验，返回 dict：value / hex / length / elapsed_ms / crossings。"""
    raw = _to_bytes(data)
    ledger = ledger or LEDGER
    t0 = time.perf_counter()
    value = int(perf4.crc32(raw))
    elapsed_ms = (time.perf_counter() - t0) * 1e3
    ledger.record_whole(len(raw))
    return {
        "batch_id": uuid.uuid4().hex,
        "kind": "whole",
        "length": len(raw),
        "value": value,
        "hex": "%08x" % value,
        "elapsed_ms": elapsed_ms,
        "marshal_crossings": 2,
    }


def checksum_blocks(data, block_size=DEFAULT_BLOCK_SIZE, ledger=None):
    """按固定块长逐块校验，一次 C 调用返回全部块值。

    返回 dict，``blocks`` 每项为
    ``{index, offset, length, value, hex}``；最后一块可为短块。
    """
    if not isinstance(block_size, int) or block_size <= 0:
        raise ValueError("block_size 必须是正整数")
    raw = _to_bytes(data)
    n = len(raw)
    ledger = ledger or LEDGER
    t0 = time.perf_counter()
    values = perf4.crc32_blocks(raw, block_size)
    elapsed_ms = (time.perf_counter() - t0) * 1e3

    blocks = []
    for i, value in enumerate(values):
        off = i * block_size
        ln = min(block_size, n - off)
        blocks.append({
            "index": i,
            "offset": off,
            "length": ln,
            "value": int(value),
            "hex": "%08x" % int(value),
        })
    ledger.record_blocks(n, len(blocks))
    return {
        "batch_id": uuid.uuid4().hex,
        "kind": "blocks",
        "length": n,
        "block_size": block_size,
        "nblocks": len(blocks),
        "elapsed_ms": elapsed_ms,
        "marshal_crossings": 2,
        "blocks": blocks,
    }
