# -*- coding: utf-8 -*-
"""RLE 服务端 HTTP 契约测试：随机端口起真服务，打全部关键路由。

运行：python3 tests/test_server.py  （或 make test-py）
若 data/rle_manifest.json 不存在（全新检出），先构建一次标准批次。
"""
import json
import os
import sys
import threading
import unittest
import urllib.request
import urllib.error

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_PY = os.path.join(_ROOT, "python")
_SERVER = os.path.join(_ROOT, "server")
sys.path.insert(0, _PY)
sys.path.insert(0, _SERVER)

os.environ.setdefault("RLE_SERVER_QUIET", "1")

import rle  # noqa: E402
import rle_batch  # noqa: E402
import app as server_app  # noqa: E402


class ServerTestBase(unittest.TestCase):
    httpd = None
    thread = None
    base = None

    @classmethod
    def setUpClass(cls):
        if rle_batch.load_manifest() is None:
            rle_batch.build_batch(verbose=False)
        cls.httpd = server_app.create_server("127.0.0.1", 0)
        port = cls.httpd.server_address[1]
        cls.base = "http://127.0.0.1:%d" % port
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        if cls.httpd is not None:
            cls.httpd.shutdown()
            cls.httpd.server_close()
        if cls.thread is not None:
            cls.thread.join(timeout=5)

    def get(self, path, raw=False):
        req = urllib.request.Request(self.base + path)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = resp.read()
                headers = dict(resp.headers)
                status = resp.status
        except urllib.error.HTTPError as e:
            body = e.read()
            headers = dict(e.headers)
            status = e.code
        return (status, body, headers) if raw else (status, json.loads(body), headers)

    def post(self, path, data, raw=False):
        req = urllib.request.Request(
            self.base + path, data=data, method="POST",
            headers={"Content-Type": "application/octet-stream"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = resp.read()
                return resp.status, body, dict(resp.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)


class TestServerRoutes(ServerTestBase):
    def test_index_html(self):
        status, body, headers = self.get("/", raw=True)
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        text = body.decode("utf-8")
        self.assertIn("RLE", text)
        self.assertIn("/api/summary", text)

    def test_health(self):
        status, j, _ = self.get("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(j["ok"])
        self.assertIn(j["kernel"], ("avx2", "sse2", "scalar"))
        self.assertTrue(j["batch_ready"])

    def test_summary(self):
        status, j, _ = self.get("/api/summary")
        self.assertEqual(status, 200)
        self.assertEqual(j["kernel"], rle.KERNEL)
        patterns = {p["pattern"] for p in j["by_pattern"]}
        self.assertIn("shard", patterns)
        self.assertIn("same", patterns)
        self.assertGreater(j["manifest_total"]["count"], 30)
        # fast 基准点存在（bench_rle 跑过）或为空都不致命，但表结构要在
        self.assertIsInstance(j["bench_fast_points"], list)

    def test_shards_list_and_filter(self):
        status, j, _ = self.get("/api/shards")
        self.assertEqual(status, 200)
        self.assertGreater(len(j["shards"]), 30)
        status, j2, _ = self.get("/api/shards?pattern=same")
        self.assertTrue(all(s["pattern"] == "same" for s in j2["shards"]))
        self.assertTrue(any(s["name"] == "headline_same_4800" for s in j2["shards"]))

    def test_shard_compressed_and_raw_roundtrip(self):
        name = "headline_shard_4800"
        want = rle_batch.generate(4800, "shard", rle_batch.SEED_BASE + 104)
        status, enc, headers = self.get("/api/shard/%s/compressed" % name, raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Orig-Size"), "4800")
        # 记录流结构 + 同一套解回
        self.assertEqual(len(enc) % 2, 0)
        self.assertEqual(rle.decompress(enc), want)
        # /raw 服务端按需解回
        status, raw, headers = self.get("/api/shard/%s/raw" % name, raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(raw, want)
        self.assertEqual(headers.get("X-Orig-Size"), "4800")

    def test_shard_raw_download_header(self):
        name = "headline_same_4800"
        status, raw, headers = self.get("/api/shard/%s/raw?download=1" % name, raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(raw, b"\xAB" * 4800)
        self.assertIn("attachment", headers.get("Content-Disposition", ""))

    def test_path_traversal_rejected(self):
        status, body, _ = self.get("/api/shard/..%2f..%2fetc/passwd/compressed", raw=True)
        self.assertIn(status, (400, 404))
        status2, _, _ = self.get("/api/shard/nonexistent_xyz/compressed")
        self.assertEqual(status2, 404)

    def test_post_compress_json(self):
        data = rle_batch.generate(4800, "rand", 424242)
        status, body, _ = self.post("/api/compress", data)
        self.assertEqual(status, 200)
        j = json.loads(body)
        self.assertTrue(j["correct"])
        self.assertEqual(j["orig_size"], 4800)
        self.assertGreater(j["comp_size"], 4800)  # 全不同 -> 膨胀
        self.assertIn(j["kernel"], ("avx2", "sse2", "scalar"))
        # 用返回的压缩流独立解回
        enc = rle.compress(data)  # 同确定性内核
        self.assertEqual(rle.decompress(enc), data)

    def test_post_compress_raw_mode(self):
        data = b"hello-rle-server-" * 100
        status, enc, headers = self.post("/api/compress?raw=1", data, raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Correct"), "1")
        self.assertEqual(rle.decompress(enc), data)

    def test_unknown_route(self):
        status, j, _ = self.get("/api/nope")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
