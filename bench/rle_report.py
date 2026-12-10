# -*- coding: utf-8 -*-
"""RLE 压缩比与性能报表（命令行取数 + Markdown 落盘）。

数据来源：
  bench/rle_report.db（rle_shards 批次台账、rle_bench 基准点、
                       rle_acceptance 判据记录，由 rle_batch / bench_rle /
                       rle_acceptance 写入）
  data/rle_manifest.json（批次清单，含每片比值）
  artifacts/rle_acceptance.json（六条判据最新完整报告）

用法：
  python3 bench/rle_report.py            # 打印摘要并写 artifacts/rle_report.md
  python3 bench/rle_report.py --json     # 额外打印机器可读 JSON
  python3 bench/rle_report.py --md PATH  # 指定 Markdown 输出路径
"""
import argparse
import json
import os
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))

import rledb  # noqa: E402

DEFAULT_MD = os.path.join(ROOT, "artifacts", "rle_report.md")
ACCEPT_JSON = os.path.join(ROOT, "artifacts", "rle_acceptance.json")
MANIFEST = os.path.join(ROOT, "data", "rle_manifest.json")


def gather():
    conn = rledb.connect()
    try:
        summary = rledb.shard_summary(conn)
        points = rledb.latest_bench_points(conn)
        acc_rows = conn.execute(
            "SELECT cid,name,ok,detail FROM rle_acceptance "
            "WHERE id IN (SELECT MAX(id) FROM rle_acceptance GROUP BY cid)"
            " ORDER BY cid").fetchall()
        acceptance_db = [dict(r) for r in acc_rows]
    finally:
        conn.close()

    manifest = None
    if os.path.exists(MANIFEST):
        with open(MANIFEST, "r", encoding="utf-8") as f:
            manifest = json.load(f)

    acceptance_file = None
    if os.path.exists(ACCEPT_JSON):
        with open(ACCEPT_JSON, "r", encoding="utf-8") as f:
            acceptance_file = json.load(f)

    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "kernel": (manifest or {}).get("kernel") or "?",
        "batch_summary": summary,
        "manifest_total": None if manifest is None else {
            "count": manifest["count"],
            "total_orig": manifest["total_orig"],
            "total_comp": manifest["total_comp"],
            "total_ratio": manifest["total_ratio"],
        },
        "bench_points": points,
        "acceptance_db": acceptance_db,
        "acceptance_all_pass": (acceptance_file or {}).get("all_pass"),
        "acceptance_report": ACCEPT_JSON if os.path.exists(ACCEPT_JSON) else None,
    }


def render_markdown(r):
    L = ["# RLE 压缩批次报表（压缩比 / 性能 / 验收）", "",
         "- 生成时间：%s" % r["generated_at"],
         "- C 内核：`%s`" % r["kernel"],
         "- 数据：`bench/rle_report.db` + `data/rle_manifest.json`", ""]

    mt = r["manifest_total"]
    if mt:
        L += ["## 批次总览（%d 个服务分片）" % mt["count"], "",
              "原始 **%d B** → 压缩 **%d B**，总压缩比 **%.4f**"
              "（压缩后/原始；<1 为缩小，>1 为膨胀）。"
              % (mt["total_orig"], mt["total_comp"], mt["total_ratio"]), ""]
    s = r["batch_summary"]
    L += ["## 分形态压缩比（落盘 .rle 实测）", "",
          "| 形态 | 分片数 | 原始 B | 压缩 B | 汇总比值 | 平均比值 | 最小 | 最大 |",
          "|---|---|---|---|---|---|---|---|"]
    cn = {"rand": "全不同", "same": "全相同", "seq": "0..255 循环",
          "runs": "随机短段", "shard": "服务混合分片"}
    for p in s["by_pattern"]:
        L.append("| %s (`%s`) | %d | %d | %d | %.4f | %.4f | %.4f | %.4f |"
                 % (cn.get(p["pattern"], p["pattern"]), p["pattern"],
                    p["files"], p["orig_bytes"], p["comp_bytes"],
                    p["total_ratio"], p["avg_ratio"], p["min_ratio"],
                    p["max_ratio"]))
    t = s["total"]
    L.append("| **合计** | **%d** | **%d** | **%d** | **%.4f** | — | — | — |"
             % (t["files"], t["orig_bytes"], t["comp_bytes"], t["total_ratio"]))
    L.append("")
    L += ["> 解读：全不同字节按 `[len][value]` 记录格式每字节一条 len=1 记录，"
          "输出为原长约 2 倍（题面所述“压出来比原长”）；全相同流每 255 字节"
          "一条记录，比值约 0.008；真实服务分片（shard/runs）比值 0.05–0.10。", ""]

    L += ["## 性能基准点（最近一次，公开 compress 入口 best）", "",
          "| 规模点 | 形态 | 实现 | n | best µs | median µs | 限 µs | 结果 | 对 py 加速 | 比值 |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for p in r["bench_points"]:
        limit = "%.0f" % p["limit_us"] if p["limit_us"] else "-"
        ok = "" if p["pass"] is None else ("PASS" if p["pass"] else "FAIL")
        su = ("%.0fx" % p["speedup_vs_py"]) if p.get("speedup_vs_py") else "-"
        L.append("| %s | %s | %s | %d | %.3f | %.3f | %s | %s | %s | %.3f |"
                 % (p["point"], p["pattern"], p["impl"], p["n"],
                    p["best_us"] or 0, p["med_us"] or 0, limit, ok, su,
                    p["ratio"] or 0))
    L.append("")

    if r["acceptance_db"]:
        L += ["## 六条判据最近记录（DB）", "",
              "| 判据 | 结果 | 说明 |", "|---|---|---|"]
        for c in r["acceptance_db"]:
            detail = (c["detail"] or "").replace("|", "\\|")
            if len(detail) > 220:
                detail = detail[:220] + "…"
            L.append("| %s | %s | %s |"
                      % (c["cid"], "PASS" if c["ok"] else "FAIL", detail))
        L.append("")
    if r["acceptance_all_pass"] is not None:
        L += ["完整验收报告：`%s`（all_pass=%s），由 "
              "`python3 bench/rle_acceptance.py` 生成。"
              % (os.path.relpath(r["acceptance_report"], ROOT),
                 r["acceptance_all_pass"]), ""]
    return "\n".join(L)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--md", default=DEFAULT_MD)
    args = ap.parse_args(argv)

    r = gather()
    md = render_markdown(r)
    os.makedirs(os.path.dirname(os.path.abspath(args.md)), exist_ok=True)
    with open(args.md, "w", encoding="utf-8") as f:
        f.write(md)
    print(md)
    print("\n[report] Markdown 已写入 %s" % os.path.relpath(args.md, ROOT))
    if args.json:
        print("\n[report-json]")
        print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
