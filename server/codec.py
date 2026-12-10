# -*- coding: utf-8 -*-
"""
服务端十六进制编解码路径。

- 解码走 perf4.ReuseDecoder：输出缓冲跨批复用，额外内存 <= 输出的 10%，
  每批只过一次 ctypes 封送。
- 每批单独计时，连同规模、命中路径、结果摘要写进编码表 hex_batches。
"""
import hashlib
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "python"))
import perf4  # noqa: E402

from .db import BatchStore  # noqa: E402


class HexCodecService:
    def __init__(self, db_path):
        self.store = BatchStore(db_path)
        # 复用缓冲：跨批增长、不随每批重新分配
        self._decoder = perf4.ReuseDecoder()
        self.path = perf4.fast_path()

    def decode_batch(self, data):
        """
        解码一批十六进制输入。data 为 str/bytes/bytearray。
        返回 dict（同时已落库）。非法输入 status=invalid。
        """
        if isinstance(data, str):
            try:
                payload = data.encode("ascii")
            except UnicodeEncodeError:
                payload = data.encode("ascii", errors="replace")
        else:
            payload = bytes(data)
        n_chars = len(payload)

        t0 = time.perf_counter()
        view, n_bytes = self._decoder.decode(payload)
        elapsed_us = (time.perf_counter() - t0) * 1e6

        if n_bytes < 0:
            # 非 ASCII 经 replace 后会产生 '?'，落到非十六进制分支
            error = "odd-length" if (n_chars & 1) else "non-hex-char"
            row_id = self.store.insert(
                n_chars=n_chars, n_bytes=0, elapsed_us=round(elapsed_us, 3),
                path=self.path, status="invalid", sha256="", error=error)
            return {"id": row_id, "status": "invalid", "error": error,
                    "n_chars": n_chars, "elapsed_us": round(elapsed_us, 3),
                    "path": self.path}

        digest = hashlib.sha256(view).hexdigest()
        row_id = self.store.insert(
            n_chars=n_chars, n_bytes=n_bytes, elapsed_us=round(elapsed_us, 3),
            path=self.path, status="ok", sha256=digest)
        return {"id": row_id, "status": "ok", "n_chars": n_chars,
                "n_bytes": n_bytes, "elapsed_us": round(elapsed_us, 3),
                "path": self.path, "sha256": digest}

    def list_batches(self, limit=50):
        return self.store.list_batches(limit)

    def stats(self):
        return self.store.stats()

    def close(self):
        self.store.close()
