# -*- coding: utf-8 -*-
"""Hex 编码服务层：服务端编解码路径上的整批十六进制。

任务书硬指标在这一层的对应：

* ``encode_batch(data)`` 对整段数据发起**一次** ctypes 批量调用
  （``perf4.hex_encode`` -> ``p4_hex_encode_fast`` AVX2 内核），
  一整份只过两次封送：输入缓冲交入一次、结果 bytes 交回一次。
* 返回串与独立的逐字节转换 ``bytewise_hex`` / ``bytes.hex()`` 完全一致，
  长度恒为输入的两倍；``roundtrip`` 用独立解码器验回原样。
* 计时只包住生产编码入口（与 checksum 兄弟任务同一量法），数据库写入与
  JSON 序列化不计入“编完多长”。

``HexMarshalLedger`` 记录经过本服务层的整批调用数，可与
``perf4.hex_stats()`` 的 C 内核边界计数交叉核对。
"""
import threading
import time
import uuid

import perf4

HEX_ALPHABET = "0123456789abcdef"


def bytewise_hex(data):
    """独立的纯 Python 逐字节转换（任务叙述里的慢路径口径），返回小写 str。

    不经过 C 内核、也不调用 bytes.hex，作为“结果与逐字节转换完全一致”的
    独立裁判；速度刻意是普通 Python 循环，也用作二十倍加速的基线。
    """
    if isinstance(data, str):
        data = data.encode("utf-8")
    return "".join(HEX_ALPHABET[b >> 4] + HEX_ALPHABET[b & 15] for b in data)


def bytewise_hex_bytes(data):
    """同上，返回 ASCII bytes，便于与 perf4.hex_encode 的返回直接 == 比较。"""
    return bytewise_hex(data).encode("ascii")


def roundtrip_ok(encoded, original):
    """用标准库独立解码路径把 hex 解回，与原始字节逐字节比较。"""
    if isinstance(encoded, bytes):
        encoded = encoded.decode("ascii")
    return bytes.fromhex(encoded) == bytes(original)


class HexMarshalLedger:
    """整批封送账本：每次整批编码记 1 次边界调用、2 次方向封送。"""

    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self.whole_calls = 0
            self.whole_bytes = 0
            self.output_bytes = 0

    def record_whole(self, nbytes, out_bytes):
        with self._lock:
            self.whole_calls += 1
            self.whole_bytes += int(nbytes)
            self.output_bytes += int(out_bytes)

    def report(self):
        with self._lock:
            calls = self.whole_calls
            return {
                "whole_batch_calls": calls,
                "total_batch_calls": calls,
                # 每批：输入缓冲一次封送进 + 结果一次封送出
                "marshal_crossings": 2 * calls,
                "whole_bytes": self.whole_bytes,
                "output_bytes": self.output_bytes,
                "output_expansion": (self.output_bytes / self.whole_bytes
                                     if self.whole_bytes else 0.0),
            }


# 进程级默认账本；服务端每个请求走同一进程，统计可直接进 /api/health。
LEDGER = HexMarshalLedger()


def _to_bytes(data):
    if isinstance(data, bytes):
        return data
    if isinstance(data, str):
        return data.encode("utf-8")
    return bytes(data)


def encode_batch(data, ledger=None, check_roundtrip=False):
    """整段编码，返回 dict：hex / length / output_length / elapsed_ms / 封送数。

    ``elapsed_ms`` 只计量 ``perf4.hex_encode`` 生产入口（含一次 ctypes 调用
    与结果 bytes 构造），不含账本、UUID、落库与 JSON 序列化。
    """
    raw = _to_bytes(data)
    n = len(raw)
    ledger = ledger or LEDGER

    t0 = time.perf_counter()
    encoded = perf4.hex_encode(raw)
    elapsed_ms = (time.perf_counter() - t0) * 1e3

    if len(encoded) != 2 * n:
        raise RuntimeError("输出长度 %d != 2*%d" % (len(encoded), n))

    rt = None
    if check_roundtrip:
        rt = roundtrip_ok(encoded, raw)

    ledger.record_whole(n, len(encoded))
    return {
        "batch_id": uuid.uuid4().hex,
        "kind": "hex",
        "length": n,
        "output_length": len(encoded),
        "hex": encoded.decode("ascii"),
        "elapsed_ms": elapsed_ms,
        "marshal_crossings": 2,
        "kernel": {1: "scalar", 2: "avx2"}.get(perf4.hex_kernel_kind(), "unknown"),
        "roundtrip_ok": rt,
    }
