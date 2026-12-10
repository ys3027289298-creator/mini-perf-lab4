# -*- coding: utf-8 -*-
"""server/app.py 的 HTTP 接口与前端页面测试（随机端口 + 临时序列化库）。

运行：python3 -I tests/test_server.py   （或 make test-py）
覆盖：健康检查、前端页面、JSON 逐值翻转（边界/负数）、生成批次、
      LE/hex 线格式翻转、raw 字节流、/api/values 逐值表、批次落库、
      /api/summary、400/404 错误路径。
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
_PY = os.path.join(_HERE, "..", "python")
_SERVER = os.path.join(_HERE, "..", "server")
sys.path.insert(0, _PY)
sys.path.insert(0, _SERVER)

import serialization_db as sdb  # noqa: E402
import serialization_service as svc  # noqa: E402
import app as server_app  # noqa: E402


class BswapServerApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="bswap_server_")
        sdb.DB_PATH = os.path.join(cls._tmp.name, "serialization.db")
        svc.LEDGER_DB_PATH = os.path.join(cls._tmp.name, "lib_serialization.db")
        cls.httpd = server_app.make_server("127.0.0.1", 0)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.port
        cls.last_batch_id = None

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
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def json_call(self, method, path, body=None, headers=None):
        status, raw, hdrs = self.call(method, path, body, headers)
        return status, json.loads(raw.decode("utf-8")), hdrs

    def test_01_health(self):
        status, obj, _ = self.json_call("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(obj["ok"])
        self.assertIn(obj["kernel"], ("ssse3-pshufb", "scalar-bswap"))
        self.assertEqual(obj["gates"]["batch_1m_ms"], 3.0)
        self.assertEqual(obj["gates"]["single_ns"], 3.0)
        self.assertEqual(obj["gates"]["speedup_x"], 30.0)
        self.assertEqual(obj["gates"]["scale_sizes"],
                         [10_000, 100_000, 1_000_000, 10_000_000])
        self.assertIn("ledger", obj)

    def test_02_index_page(self):
        status, raw, headers = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        text = raw.decode("utf-8")
        self.assertIn("字节序翻转", text)
        self.assertIn("序列化", text)
        self.assertIn("/api/serialization/flip", text)

    def test_03_json_values_boundaries_and_negatives(self):
        values = [0, 1, 0xFFFFFFFF, -1, -2, 0x11223344]
        status, obj, _ = self.json_call("POST", "/api/serialization/flip",
                                        {"values": values})
        self.assertEqual(status, 200, obj)
        self.assertEqual(obj["n"], 6)
        self.assertEqual(obj["marshals"], 2)
        self.assertEqual(obj["crossings"], 2)
        self.assertTrue(obj["correct"], obj)
        self.assertTrue(obj["ok"])
        self.assertEqual([v["out_hex"] for v in obj["values"]],
                         ["0x00000000", "0x01000000", "0xFFFFFFFF",
                          "0xFFFFFFFF", "0xFEFFFFFF", "0x44332211"])
        # 跨用例共享给 test_08（每个测试方法是新实例，必须写类属性）
        type(self).last_batch_id = obj["batch_id"]
        # 每个值的字节位置明细齐全
        row = next(v for v in obj["values"] if v["in_hex"] == "0x11223344")
        self.assertEqual(row["in_le_hex"], "44332211")
        self.assertEqual(row["moved_hex"], "11223344")

    def test_04_generated_zero_batch(self):
        status, obj, _ = self.json_call(
            "POST", "/api/serialization/flip", {"n": 10000, "pattern": "zero"})
        self.assertEqual(status, 200, obj)
        self.assertEqual(obj["n"], 10000)
        self.assertTrue(obj["correct"])
        self.assertTrue(obj["ok"])
        self.assertEqual(len(obj["values"]), 2000)  # 大批次只回预览
        self.assertTrue(obj["values_truncated"])
        self.assertTrue(all(v["out_value"] == 0 for v in obj["values"]))

    def test_05_wire_le32_json(self):
        raw = struct.pack("<II", 0x11223344, 0xFFFFFFFF)
        status, obj, _ = self.json_call(
            "POST", "/api/serialization/wire?enc=le32", raw,
            {"Content-Type": "application/octet-stream"})
        self.assertEqual(status, 200, obj)
        self.assertEqual(obj["n"], 2)
        self.assertTrue(obj["correct"])
        self.assertEqual(obj["pattern"], "le32-wire")
        self.assertEqual(obj["wire_out_hex"], "11223344ffffffff")

    def test_06_wire_hex(self):
        status, obj, _ = self.json_call(
            "POST", "/api/serialization/wire?enc=hex",
            b"11223344 ffffffff\n", {"Content-Type": "text/plain"})
        self.assertEqual(status, 200, obj)
        self.assertEqual(obj["n"], 2)
        self.assertEqual(obj["pattern"], "hex-wire")
        self.assertTrue(obj["correct"])

    def test_07_wire_raw_stream(self):
        status, body, headers = self.call(
            "POST", "/api/serialization/wire?format=raw",
            bytes.fromhex("11223344"),
            {"Content-Type": "application/octet-stream"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "application/octet-stream")
        self.assertEqual(body, bytes.fromhex("44332211"))
        self.assertEqual(headers.get("X-Bswap-N"), "1")
        self.assertEqual(headers.get("X-Correct"), "1")
        self.assertEqual(headers.get("X-Kernel"),
                         "ssse3-pshufb" if server_app.perf4.bswap32_fast_path()
                         else "scalar-bswap")

    def test_08_values_endpoint_and_db_rows(self):
        # test_03 的批次逐值行可经 /api/values 取回
        status, obj, _ = self.json_call(
            "GET", "/api/values?batch_id=%s" % self.last_batch_id)
        self.assertEqual(status, 200, obj)
        self.assertEqual(obj["count"], 6)
        self.assertEqual(obj["values"][-1]["out_hex"], "0x44332211")

        status, obj, _ = self.json_call("GET", "/api/batches?limit=50")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(obj["batches"]), 5)
        conn = sdb.connect(sdb.DB_PATH)
        try:
            n_runs = conn.execute("SELECT COUNT(*) FROM serialization").fetchone()[0]
            n_vals = conn.execute(
                "SELECT COUNT(*) FROM serialization_value").fetchone()[0]
            sources = {r[0] for r in conn.execute(
                "SELECT DISTINCT source FROM serialization")}
            lib_n = svc.lib_ledger_connect(svc.LEDGER_DB_PATH).execute(
                "SELECT COUNT(*) FROM serialization").fetchone()[0]
        finally:
            conn.close()
        self.assertGreaterEqual(n_runs, 5)
        self.assertGreaterEqual(n_vals, 6)
        self.assertIn("server", sources)
        self.assertIn("codec", sources)
        self.assertGreaterEqual(lib_n, 5)  # 每个 POST 都记库侧表

    def test_09_summary_structure(self):
        status, obj, _ = self.json_call("GET", "/api/summary")
        self.assertEqual(status, 200)
        self.assertIn("points", obj)
        self.assertEqual(obj["algo"], "bswap32")

    def test_10_bad_requests(self):
        status, obj, _ = self.json_call("POST", "/api/serialization/flip",
                                        {"n": -5})
        self.assertEqual(status, 400)
        self.assertIn("error", obj)
        status, obj, _ = self.json_call("POST", "/api/serialization/flip",
                                        {"values": [1, "x"]})
        self.assertEqual(status, 400)
        status, _, _ = self.call("POST", "/api/serialization/wire",
                                 b"\x00\x00\x00",
                                 {"Content-Type": "application/octet-stream"})
        self.assertEqual(status, 400)
        status, obj, _ = self.json_call("GET", "/api/values")
        self.assertEqual(status, 400)

    def test_11_unknown_route(self):
        status, obj, _ = self.json_call("GET", "/api/nope")
        self.assertEqual(status, 404)
        self.assertIn("error", obj)


if __name__ == "__main__":
    unittest.main(verbosity=2)
