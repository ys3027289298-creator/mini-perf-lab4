# -*- coding: utf-8 -*-
"""序列化落库与库级账本测试：serialization 表（数据库）+ 库的 serialization 表。

运行：python3 -I tests/test_serialization.py   （或 make test-py）
全部使用临时目录，不碰仓库 data/ 下的真实库。
"""
import os
import struct
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_PY = os.path.join(_HERE, "..", "python")
sys.path.insert(0, _PY)

import bswap_ref as ref  # noqa: E402
import serialization_db as sdb  # noqa: E402
import serialization_service as svc  # noqa: E402


class SerializationDBTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="bswap_db_")
        self.main_db = os.path.join(self._tmp.name, "serialization.db")
        self.lib_db = os.path.join(self._tmp.name, "lib_serialization.db")
        self.conn = sdb.connect(self.main_db)
        self.lconn = svc.lib_ledger_connect(self.lib_db)

    def tearDown(self):
        self.conn.close()
        self.lconn.close()
        self._tmp.cleanup()

    def test_tables_named_serialization_in_both_stores(self):
        names = {r[0] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("serialization", names)
        self.assertIn("serialization_value", names)
        lib_names = {r[0] for r in self.lconn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("serialization", lib_names)

    def test_insert_run_values_and_queries(self):
        bid = "batch-test-1"
        rid = sdb.insert_run(
            self.conn, batch_id=bid, source="acceptance", pattern="mixed",
            kernel="ssse3-pshufb", n=1000000, nbytes=4000000,
            elapsed_ms=0.1, ns_per_value=0.0001, budget_ms=3.0,
            marshals=2, crossings=2, correct=1, ok=1,
            detail={"gate": True})
        self.assertGreater(rid, 0)
        n = sdb.insert_values(self.conn, bid, [
            {"idx": 0, "in_value": 0x11223344, "out_value": 0x44332211,
             "in_hex": "0x11223344", "out_hex": "0x44332211",
             "in_le_hex": "44332211", "moved_hex": "11223344"},
            {"idx": 1, "in_value": 0, "out_value": 0,
             "in_hex": "0x00000000", "out_hex": "0x00000000",
             "in_le_hex": "00000000", "moved_hex": "00000000"},
        ])
        self.assertEqual(n, 2)
        vals = sdb.get_values(self.conn, bid)
        self.assertEqual([v["out_hex"] for v in vals],
                         ["0x44332211", "0x00000000"])
        pts = sdb.latest_scale_points(self.conn)
        self.assertEqual(len(pts), 1)
        self.assertEqual(pts[0]["n"], 1_000_000)
        self.assertEqual(sdb.counts(self.conn), {"runs": 1, "values": 2})
        recent = sdb.recent(self.conn, source="acceptance")
        self.assertEqual(len(recent), 1)

    def test_service_flip_batch_records_both_tables_and_ledger(self):
        svc.LEDGER.reset()
        words = ref.gen_words(64, "boundary")
        res = svc.flip_batch(
            words, source="library", pattern="boundary",
            conn=self.conn, ledger_conn=self.lconn, time_reps=2)
        self.assertTrue(res["correct"], res)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["crossings"], 2)
        self.assertEqual(res["marshals"], 2)
        self.assertEqual(res["n"], 64)
        # 主库：一条汇总 + 64 条逐值行
        run = self.conn.execute(
            "SELECT * FROM serialization WHERE batch_id=?",
            (res["batch_id"],)).fetchone()
        self.assertIsNotNone(run)
        self.assertEqual(run["source"], "library")
        self.assertEqual(run["crossings"], 2)
        vrows = sdb.get_values(self.conn, res["batch_id"], limit=1000)
        self.assertEqual(len(vrows), 64)
        by_idx = {v["idx"]: v for v in vrows}
        self.assertEqual(by_idx[0]["out_hex"], "0x00000000")   # 注入的 0
        self.assertEqual(by_idx[1]["out_hex"], "0xFFFFFFFF")  # 注入的全一
        self.assertEqual(by_idx[2]["in_hex"], "0x00000001")
        self.assertEqual(by_idx[2]["out_hex"], "0x01000000")
        # 库侧序列化表也有一行
        lib_row = self.lconn.execute(
            "SELECT * FROM serialization WHERE batch_id=?",
            (res["batch_id"],)).fetchone()
        self.assertIsNotNone(lib_row)
        self.assertEqual(lib_row["source"], "library")
        self.assertEqual(lib_row["crossings"], 2)
        # 进程账本：一次整批 = 1 次 C 调用 = 2 次封送
        self.assertEqual(svc.LEDGER.report(),
                         {"batch_calls": 1, "values": 64, "c_calls": 1,
                          "crossings": 2, "per_batch_crossings": 2})

    def test_service_flip_10k_full_bytewise(self):
        words = ref.gen_words(10_000, "mixed", seed=5)
        res = svc.flip_batch(
            words, source="acceptance", pattern="mixed",
            conn=self.conn, ledger_conn=self.lconn, store_values=False,
            time_reps=2)
        self.assertTrue(res["correct"], "10k batch must match byte-move oracle")
        self.assertEqual(res["int_mismatch"], 0)
        self.assertLess(res["elapsed_ms"], 3.0)

    def test_flip_wire_bytes_literal_and_persistence(self):
        # 评估口令：字节组 11 22 33 44 逐字节搬移 -> 44 33 22 11
        res, flipped = svc.flip_wire_bytes(
            bytes.fromhex("11223344"), source="codec",
            pattern="hex-wire", conn=self.conn, ledger_conn=self.lconn)
        self.assertEqual(flipped.hex(), "44332211")
        self.assertTrue(res["correct"])
        self.assertEqual(res["n"], 1)
        self.assertEqual(res["values"][0]["moved_hex"], "44332211")
        # LE 线：0x11223344 打包为 44 33 22 11，翻转后是 11 22 33 44（BE 线）
        raw = struct.pack("<I", 0x11223344)
        res2, out2 = svc.flip_wire_bytes(
            raw, conn=self.conn, ledger_conn=self.lconn, store_values=False)
        self.assertEqual(out2.hex(), "11223344")
        self.assertTrue(res2["correct"])

    def test_bytewise_reference_rejects_odd_length(self):
        with self.assertRaises(ValueError):
            ref.bytewise_move_flip(b"\x01\x02\x03")


if __name__ == "__main__":
    unittest.main(verbosity=2)
