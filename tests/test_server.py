# -*- coding: utf-8 -*-
"""server/app.py 的 HTTP 接口测试：随机端口起服务 + 临时基准库。

运行：python3 tests/test_server.py   （或 make test-py）
覆盖：健康检查、前端页面、JSON 批次（含负数/边界）、
      原始 uint32-LE 与 hex 编解码路径、raw 计数流、基准表落库、400 错误。
"""
import json
import os
import struct
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "python"))
sys.path.insert(0, os.path.join(_HERE, "..", "server"))

import benchdb  # noqa: E402
import app as server_app  # noqa: E402


class ServerApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        benchdb.DB_PATH = os.path.join(cls._tmp.name, "test-bench.db")
        cls.httpd = server_app.make_server("127.0.0.1", 0)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.port

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        cls._tmp.cleanup()

    def call(self, method, path, body=None, headers=None):
        if body is not None and not isinstance(body, (bytes, bytearray)):
            data = json.dumps(body).encode("utf-8")
            headers = dict(headers or {})
            headers.setdefault("Content-Type", "application/json")
        else:
            data = bytes(body) if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def json_call(self, method, path, body=None, headers=None):
        status, raw, _ = self.call(method, path, body, headers)
        return status, json.loads(raw.decode("utf-8"))

    def test_01_health(self):
        status, obj = self.json_call("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(obj["ok"])
        self.assertEqual(obj["kernel"], "popcnt")
        self.assertEqual(obj["budget_ns_per_elem"], 2.0)

    def test_02_index_page(self):
        status, raw, headers = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        text = raw.decode("utf-8")
        self.assertIn("popcount", text.lower())
        self.assertIn("每批", text)  # 前端标题/文案

    def test_03_generated_zero_batch(self):
        status, obj = self.json_call("POST", "/api/popcount",
                                    {"n": 10000, "pattern": "zero"})
        self.assertEqual(status, 200, obj)
        self.assertEqual(obj["n"], 10000)
        self.assertEqual(obj["total_bits"], 0)
        self.assertTrue(obj["correct"])
        self.assertTrue(obj["ok"])
        self.assertEqual(obj["marshals"], 2)
        self.assertEqual(obj["counts"], [0] * 10000)
        self.assertEqual(obj["hist"][0], 10000)

    def test_04_json_values_boundaries_and_negatives(self):
        values = [0, 1, 0xFFFFFFFF, -1, -2, -2147483648]
        status, obj = self.json_call("POST", "/api/popcount", {"values": values})
        self.assertEqual(status, 200, obj)
        self.assertEqual(obj["counts"], [0, 1, 32, 32, 31, 1])
        self.assertEqual(obj["total_bits"], 97)
        self.assertTrue(obj["correct"])
        self.assertTrue(obj["ok"])

    def test_05_codec_le32_json(self):
        raw = struct.pack("<II", 0x00000000, 0xFFFFFFFF)
        status, obj = self.json_call("POST", "/api/codec/popcount",
                                     raw, {"Content-Type": "application/octet-stream"})
        self.assertEqual(status, 200, obj)
        self.assertEqual(obj["n"], 2)
        self.assertEqual(obj["total_bits"], 32)
        self.assertEqual(obj["pattern"], "le32-wire")
        self.assertEqual(obj["hist"][0], 1)
        self.assertEqual(obj["hist"][32], 1)

    def test_06_codec_hex(self):
        status, obj = self.json_call(
            "POST", "/api/codec/popcount?enc=hex", b"00000000 ffffffff\n",
            {"Content-Type": "text/plain"})
        self.assertEqual(status, 200, obj)
        self.assertEqual(obj["total_bits"], 32)
        self.assertEqual(obj["pattern"], "hex-wire")
        self.assertIsNotNone(obj["decode_ms"])

    def test_07_codec_raw_counts_stream(self):
        raw = struct.pack("<III", 0, 1, 0xFFFFFFFF)
        status, body, headers = self.call(
            "POST", "/api/codec/popcount?format=raw", raw,
            {"Content-Type": "application/octet-stream"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "application/octet-stream")
        self.assertEqual(body, bytes([0, 1, 32]))
        self.assertEqual(headers.get("X-Total-Bits"), "33")
        self.assertEqual(headers.get("X-Kernel"), "popcnt")

    def test_08_batches_api_and_db_rows(self):
        status, obj = self.json_call("GET", "/api/batches?limit=50")
        self.assertEqual(status, 200)
        # test_03..test_07 共 5 个 POST 批次（03/04 走 server，05/06/07 走 codec）
        self.assertGreaterEqual(len(obj["batches"]), 5)
        for b in obj["batches"]:
            self.assertIn("total_bits", b)
            self.assertIn("n", b)
        # 直接查临时基准表，确认落库
        conn = benchdb.connect(benchdb.DB_PATH)
        try:
            n_rows = conn.execute("SELECT COUNT(*) FROM benchmark_batch").fetchone()[0]
            sources = {r[0] for r in conn.execute(
                "SELECT DISTINCT source FROM benchmark_batch")}
        finally:
            conn.close()
        self.assertGreaterEqual(n_rows, 5)
        self.assertIn("server", sources)
        self.assertIn("codec", sources)

    def test_09_summary(self):
        status, obj = self.json_call("GET", "/api/summary")
        self.assertEqual(status, 200)
        # 临时库里没有 bench 来源的四档点，points 可以为空，但接口结构要在
        self.assertIn("points", obj)

    def test_10_bad_request(self):
        status, obj = self.json_call("POST", "/api/popcount", {"n": -5})
        self.assertEqual(status, 400)
        self.assertIn("error", obj)
        status, obj = self.json_call("POST", "/api/codec/popcount",
                                     b"\x00\x00\x00",
                                     {"Content-Type": "application/octet-stream"})
        self.assertEqual(status, 400)

    def test_11_unknown_route(self):
        status, obj = self.json_call("GET", "/api/nope")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
