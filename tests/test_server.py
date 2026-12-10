# -*- coding: utf-8 -*-
"""服务端 + SQLite 校验表 + 前端接口的冒烟/契约测试。

运行：python3 tests/test_server.py  或  make test-py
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
import checksum_service as cs  # noqa: E402


def _request(base, path, data=None, headers=None, method=None):
    url = base + path
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class ChecksumServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="checksum-test-")
        cls.db_path = os.path.join(cls.tmp.name, "checksum.db")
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
        self.assertIn("crc32-table", h["kernel"])
        status, body = _request(self.base, "/")
        self.assertEqual(status, 200)
        self.assertIn("CRC32".encode(), body)

    def test_whole_checksum_raw_and_json(self):
        status, body = _request(
            self.base, "/api/checksum", data=b"123456789",
            headers={"Content-Type": "application/octet-stream"}, method="POST")
        self.assertEqual(status, 200, body)
        j = json.loads(body)
        self.assertEqual(j["hex"], "cbf43926")
        self.assertEqual(j["value"], 0xCBF43926)
        self.assertEqual(j["marshal_crossings"], 2)
        self.assertEqual(j["length"], 9)

        status, body = _request(
            self.base, "/api/checksum",
            data=json.dumps({"hex": ""}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["value"], 0)  # C5 经接口成立

    def test_blocks_batch_persisted(self):
        data = bytes(range(256)) * 4  # 1024 B
        bs = 7
        status, body = _request(
            self.base, "/api/blocks?block_size=%d" % bs, data=data,
            headers={"Content-Type": "application/octet-stream"}, method="POST")
        self.assertEqual(status, 200, body)
        j = json.loads(body)
        self.assertEqual(j["nblocks"], (len(data) + bs - 1) // bs)
        self.assertEqual(j["marshal_crossings"], 2)
        first = j["blocks"][0]
        self.assertEqual(first["length"], 7)
        self.assertEqual(first["value"], cs.bitwise_crc32(data[0:7]))
        last = j["blocks"][-1]
        self.assertEqual(last["length"], len(data) - (j["nblocks"] - 1) * bs)
        self.assertEqual(last["value"],
                         cs.bitwise_crc32(data[-(last["length"]):]))

        status, body = _request(self.base, "/api/blocks?limit=200")
        self.assertEqual(status, 200)
        rows = json.loads(body)["blocks"]
        self.assertGreaterEqual(len(rows), j["nblocks"])  # 每块都落了校验表
        summary = self.db.summary()
        self.assertGreaterEqual(summary["block_rows"], j["nblocks"])
        self.assertGreaterEqual(summary["batches"], 1)  # 本次 blocks 汇总行
        records = self.db.recent_records(limit=10)
        self.assertTrue(any(r["kind"] == "blocks" for r in records))

    def test_bad_hex_returns_400(self):
        status, body = _request(
            self.base, "/api/checksum",
            data=json.dumps({"hex": "abc"}).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(body))

    def test_unknown_route_404(self):
        status, _ = _request(self.base, "/api/nope")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
