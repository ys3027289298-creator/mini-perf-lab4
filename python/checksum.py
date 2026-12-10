# -*- coding: utf-8 -*-
"""任务书入口模块：``from checksum import checksum, checksum_blocks``。

实现与账本在 :mod:`checksum_service`，C/ctypes 绑定在 :mod:`perf4`。
"""
from checksum_service import (  # noqa: F401
    DEFAULT_BLOCK_SIZE,
    LEDGER,
    MarshalLedger,
    bitwise_crc32,
    checksum,
    checksum_blocks,
)
import perf4  # noqa: F401

__all__ = [
    "checksum",
    "checksum_blocks",
    "bitwise_crc32",
    "MarshalLedger",
    "LEDGER",
    "DEFAULT_BLOCK_SIZE",
    "perf4",
]
