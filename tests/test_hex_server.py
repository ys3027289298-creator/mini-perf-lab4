# -*- coding: utf-8 -*-
"""Hex 服务端 + SQLite 编码表 + 前端接口的冒烟/契约测试。

运行：python3 tests/test_hex_server.py  或  make test-py
"""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
import urllib.error

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "python"))
sys.path.insert(0, os.path.join(_ROOT, "server"))

import app as server_app  # noqa: E402
import perf4  # noqa: E402
import hex_service as hs  # noqa: E402


def _request(base, path, data=None, headers=None, method=None):
    req = urllib.request.Request(base + path, data=data,
                                 headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class HexServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="hex-server-test-")
        cls.db_path = os.path.join(cls.tmp.name, "hex.db")
        cls.httpd, cls.db = server_app.make_server(cls.db_path, "127.0.0.1", 0)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.port

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.db.close()
        cls.tmp.cleanup()

    def test_health_and_frontend(self):
        status, body = _request(self.base, "/api/health")
        self.assertEqual(status, 200)
        h = json.loads(body)
        self.assertTrue(h["ok"])
        self.assertIn(h["kernel"], ("avx2", "scalar"))
        self.assertEqual(h["ledger"]["marshal_crossings"] % 2, 0)
        status, body = _request(self.base, "/")
        self.assertEqual(status, 200)
        self.assertIn("Hex".encode(), body)
        self.assertIn("/api/encode".encode(), body)

    def test_encode_raw_octet_stream_persisted(self):
        payload = b"123456789"  # 9 字节
        status, body = _request(
            self.base, "/api/encode?roundtrip=1", data=payload,
            headers={"Content-Type": "application/octet-stream"}, method="POST")
        self.assertEqual(status, 200, body)
        j = json.loads(body)
        self.assertEqual(j["hex"], "313233343536373839")
        self.assertEqual(j["length"], 9)
        self.assertEqual(j["output_length"], 18)
        self.assertEqual(len(j["hex"]), 18)
        self.assertEqual(j["marshal_crossings"], 2)
        self.assertTrue(j["roundtrip_ok"])
        self.assertIn(j["kernel"], ("avx2", "scalar"))
        self.assertGreaterEqual(j["db_id"], 1)

        # 编码表确实落了完整结果串，且能解回原样
        status, body = _request(self.base, "/api/record/" + j["batch_id"])
        self.assertEqual(status, 200, body)
        rec = json.loads(body)["record"]
        self.assertEqual(rec["hex_text"], "313233343536373839")
        self.assertEqual(rec["input_len"], 9)
        self.assertEqual(rec["output_len"], 18)
        self.assertEqual(rec["marshal_crossings"], 2)
        self.assertEqual(rec["roundtrip_ok"], 1)
        self.assertEqual(bytes.fromhex(rec["hex_text"]), payload)

        status, body = _request(self.base, "/api/records?limit=10")
        self.assertEqual(status, 200)
        rows = json.loads(body)["records"]
        self.assertTrue(any(r["batch_id"] == j["batch_id"] for r in rows))
        summary = self.db.summary()
        self.assertGreaterEqual(summary["batches"], 1)
        self.assertGreaterEqual(summary["output_bytes"], 18)
        checked, bad = self.db.verify_stored_roundtrip()
        self.assertEqual(bad, [])
        self.assertGreaterEqual(checked, 1)

    def test_encode_json_hex_field(self):
        # JSON 的 hex 字段是“原始字节的 hex”：616263 -> 原始 abc -> 编码 616263
        status, body = _request(
            self.base, "/api/encode",
            data=json.dumps({"hex": "616263"}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        self.assertEqual(status, 200, body)
        j = json.loads(body)
        self.assertEqual(j["hex"], "616263")
        self.assertEqual(j["output_length"], 6)

    def test_decode_endpoint(self):
        status, body = _request(
            self.base, "/api/decode", data=b"414243",
            headers={"Content-Type": "text/plain"}, method="POST")
        self.assertEqual(status, 200, body)
        j = json.loads(body)
        self.assertEqual(j["length"], 3)
        self.assertEqual(j["raw_hex"], "414243")
        self.assertTrue(j["roundtrip_matches"])

    def test_batch_4800_roundtrip_through_api(self):
        data = bytes((i * 37) % 256 for i in range(4800))
        status, body = _request(
            self.base, "/api/encode?roundtrip=1", data=data,
            headers={"Content-Type": "application/octet-stream"}, method="POST")
        self.assertEqual(status, 200, body)
        j = json.loads(body)
        self.assertEqual(j["output_length"], 9600)
        self.assertTrue(j["roundtrip_ok"])
        self.assertEqual(j["hex"], data.hex())

    def test_bad_inputs_return_400(self):
        status, body = _request(
            self.base, "/api/encode",
            data=json.dumps({"hex": "abc"}).encode(),  # 奇数长度
            headers={"Content-Type": "application/json"}, method="POST")
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(body))

        status, _ = _request(self.base, "/api/nope")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
