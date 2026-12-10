# -*- coding: utf-8 -*-
"""账目层 + HTTP 接口测试（stdlib unittest，无第三方依赖）。"""
import base64
import http.client
import json
import os
import random
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "server"))

from server import accounting, app as appmod  # noqa: E402

POPCOUNT_TABLE = bytes(sum((b >> k) & 1 for k in range(8)) for b in range(256))


class AccountingDBTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "accounting.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_known_pattern_matches_c_baseline(self):
        row = accounting.record_image(self.db, "img-known",
                                      bytes([0xFF, 0x00, 0xAA, 0x00]), 32)
        self.assertEqual(row["bit_count"], 12)
        self.assertEqual(row["nbits"], 32)
        self.assertAlmostEqual(row["density"], 12 / 32)
        got = accounting.get_image(self.db, "img-known")
        self.assertEqual(got["bit_count"], 12)

    def test_all_zero_1m_returns_zero(self):
        row = accounting.record_image(self.db, "zero-1m", bytes(1 << 20))
        self.assertEqual(row["bit_count"], 0)
        self.assertEqual(row["density"], 0.0)

    def test_random_64k_matches_byte_table(self):
        data = random.Random(7).randbytes(1 << 16)
        ref = sum(data.translate(POPCOUNT_TABLE))
        row = accounting.record_image(self.db, "random-64k", data)
        self.assertEqual(row["bit_count"], ref)

    def test_tail_bits_masked(self):
        # 13 字节、逻辑 100 位；尾字节填充位写满垃圾也不得计入
        data = bytearray(random.Random(9).randbytes(13))
        data[-1] |= (0xFF << (100 % 8)) & 0xFF
        ref = accounting.perf4.bitmap_count_slow(bytes(data), 100)
        row = accounting.record_image(self.db, "tail-100", bytes(data), 100)
        self.assertEqual(row["bit_count"], ref)
        self.assertLess(row["bit_count"], 100)

    def test_upsert_replaces_row(self):
        accounting.record_image(self.db, "dup", b"\xff\xff", 16)
        accounting.record_image(self.db, "dup", b"\x00\x00", 16)
        images = accounting.list_images(self.db)
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0]["bit_count"], 0)
        s = accounting.summary(self.db)
        self.assertEqual(s["image_count"], 1)

    def test_invalid_nbits_rejected(self):
        with self.assertRaises(ValueError):
            accounting.record_image(self.db, "bad", b"\x00", 17)
        with self.assertRaises(ValueError):
            accounting.record_image(self.db, "  ", b"\x00")

    def test_seed_demo(self):
        rows = accounting.seed_demo(self.db)
        ids = {r["image_id"] for r in rows}
        self.assertIn("demo-zero-1m", ids)
        self.assertIn("demo-ones-1m", ids)
        self.assertIn("demo-random-10m", ids)
        zero = accounting.get_image(self.db, "demo-zero-1m")
        ones = accounting.get_image(self.db, "demo-ones-1m")
        self.assertEqual(zero["bit_count"], 0)
        self.assertEqual(ones["bit_count"], (1 << 20) * 8)
        self.assertEqual(len(accounting.list_images(self.db)), len(rows))


class AccountingHTTPTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = os.path.join(cls.tmp.name, "http.db")
        cls.httpd = appmod.build_server(cls.db, "127.0.0.1", 0)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=3)
        cls.tmp.cleanup()

    def _req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        return resp.status, raw

    def test_health_and_index(self):
        status, raw = self._req("GET", "/api/health")
        self.assertEqual(status, 200)
        health = json.loads(raw)
        self.assertTrue(health["ok"])
        self.assertIn("libperf4", health["lib"])

        status, raw = self._req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("位图位用量账目".encode("utf-8"), raw)

    def test_post_json_and_list(self):
        payload = json.dumps({
            "image_id": "http-json-img",
            "nbits": 32,
            "bitmap_b64": base64.b64encode(bytes([0xFF, 0x00, 0xAA, 0x00])).decode(),
        }).encode()
        status, raw = self._req("POST", "/api/images", payload,
                                {"Content-Type": "application/json"})
        self.assertEqual(status, 201, raw)
        row = json.loads(raw)["image"]
        self.assertEqual(row["bit_count"], 12)

        status, raw = self._req("GET", "/api/images")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        ids = {im["image_id"] for im in data["images"]}
        self.assertIn("http-json-img", ids)
        self.assertGreaterEqual(data["summary"]["image_count"], 1)

        status, raw = self._req("GET", "/api/images/http-json-img")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["bit_count"], 12)

    def test_post_raw_upload_with_headers(self):
        bm = bytes([0xFF] * 16 + [0x00] * 16)  # 256 位，128 个 1
        status, raw = self._req(
            "POST", "/api/images", bm,
            {"Content-Type": "application/octet-stream",
             "X-Image-Id": "http-raw-img", "X-Nbits": str(len(bm) * 8)})
        self.assertEqual(status, 201, raw)
        self.assertEqual(json.loads(raw)["image"]["bit_count"], 128)

    def test_seed_endpoint(self):
        status, raw = self._req("POST", "/api/demo/seed")
        self.assertEqual(status, 201, raw)
        self.assertGreaterEqual(json.loads(raw)["seeded"], 5)

    def test_404_and_bad_request(self):
        status, _ = self._req("GET", "/api/nope")
        self.assertEqual(status, 404)
        status, raw = self._req("POST", "/api/images", b"not-json",
                                {"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        status, _ = self._req("GET", "/api/images/missing-id")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
