# -*- coding: utf-8 -*-
"""服务端文件分片语料 + 批量压缩落盘管线（perf lab 5）。

叙述对应：
  - 压的是服务端产出的一批文件分片：generate() 用五种确定性形态造分片，
    含题面的 4800 字节头条点与 960000 / 1MiB 规模点；
  - 压完的落成文件：每个分片压成 data/rle_shards/<name>.rle（纯记录流，
    与 p4_rle_unbytes 兼容），源分片在 data/rle_corpus/<name>.bin；
  - 服务端按需读：server/app.py 从 rle_shards 读 .rle 并可即时解回；
  - 报表统计压缩比：本模块把每片原始/压缩大小、比值、耗时写入
    data/rle_manifest.json 与 bench/rle_report.db（rledb），
    bench/rle_report.py 与 server 共用。

CLI：
    python3 python/rle_batch.py             # 缺清单才构建
    python3 python/rle_batch.py --rebuild   # 重新生成语料并压缩
"""
import json
import os
import random
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _HERE)

import rle  # noqa: E402
import rledb  # noqa: E402

DATA_DIR = os.path.join(_ROOT, "data")
CORPUS_DIR = os.path.join(DATA_DIR, "rle_corpus")
SHARD_DIR = os.path.join(DATA_DIR, "rle_shards")
MANIFEST = os.path.join(DATA_DIR, "rle_manifest.json")

HEADLINE_N = 4800
SCALE_N = 960_000
MB_N = 1 << 20
SEED_BASE = 20261210

PATTERNS = ("rand", "same", "seq", "runs", "shard")
PATTERN_CN = {
    "rand": "全不同(LCG/随机)",
    "same": "全相同",
    "seq": "0..255 循环",
    "runs": "随机短段(1..40)",
    "shard": "服务分片混合段长",
}


def generate(n, pattern, seed=SEED_BASE):
    """按形态生成 n 字节确定性分片。

    rand 用独立随机源（与验收脚本同口径的 Mersenne），
    其余形态用确定性构造，保证可复现。
    """
    if pattern == "same":
        return b"\xAB" * n
    if pattern == "seq":
        return bytes(i & 0xFF for i in range(n))
    rng = random.Random(seed * 1000003 + n)
    if pattern == "rand":
        return bytes(rng.randrange(256) for _ in range(n))
    if pattern == "runs":
        out = bytearray()
        i = 0
        while i < n:
            c = rng.randrange(256)
            length = 1 + rng.randrange(40)
            length = min(length, n - i)
            out += bytes([c]) * length
            i += length
        return bytes(out)
    if pattern == "shard":
        # 贴近服务端产出：按“段”分类，60% 短段(1..3)、25% 中段(4..60)、
        # 15% 长段(61..255)，每段独立字节值；长段会在 255 处被编码器切分。
        out = bytearray()
        i = 0
        while i < n:
            cls = rng.randrange(100)
            c = rng.randrange(256)
            if cls < 60:
                length = 1 + rng.randrange(3)
            elif cls < 85:
                length = 4 + rng.randrange(57)
            else:
                length = 61 + rng.randrange(195)
            length = min(length, n - i)
            out += bytes([c]) * length
            i += length
        return bytes(out)
    raise ValueError("unknown pattern %r" % pattern)


def corpus_specs():
    """返回 [(name, pattern, n, seed, kind), ...] 的标准批次清单。"""
    specs = []
    # 30 个一批普通服务分片：尺寸围绕 4800，形态按权重轮转
    weights = ["shard"] * 12 + ["runs"] * 6 + ["seq"] * 5 + \
              ["rand"] * 5 + ["same"] * 2
    for i, pat in enumerate(weights):
        n = HEADLINE_N + ((i * 137) % 2400) - 1200  # 3600..6000
        n = max(1, n)
        specs.append(("batch_%02d_%s_%d" % (i, pat, n), pat, n,
                      SEED_BASE + i, "batch"))
    # 题面头条：4800 字节五种形态
    for j, pat in enumerate(PATTERNS):
        specs.append(("headline_%s_%d" % (pat, HEADLINE_N), pat, HEADLINE_N,
                      SEED_BASE + 100 + j, "headline"))
    # 题面规模点：4800 -> 960000（200 倍）
    for j, pat in enumerate(("rand", "same", "seq", "shard")):
        specs.append(("scale960k_%s_%d" % (pat, SCALE_N), pat, SCALE_N,
                      SEED_BASE + 200 + j, "scale"))
    # 1MiB 验收点
    for j, pat in enumerate(("rand", "shard")):
        specs.append(("mb1m_%s_%d" % (pat, MB_N), pat, MB_N,
                      SEED_BASE + 300 + j, "mb"))
    return specs


def _best_us(fn, repeats=9):
    fn()  # 预热
    best = float("inf")
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        dt = (time.perf_counter() - t0) * 1e6
        if dt < best:
            best = dt
    return best


def build_batch(rebuild=False, use_db=True, verbose=True):
    """生成/复用语料，逐片压缩落盘并校验，返回 manifest dict。

    rebuild=False 且清单已存在时直接复用（幂等，供 make server / 测试调用）；
    rebuild=True 强制重新生成。
    """
    if not rebuild and os.path.exists(MANIFEST):
        manifest = load_manifest()
        if verbose and manifest is not None:
            print("批次清单已存在（%d 片），跳过构建；加 --rebuild 可强制重建：%s"
                  % (manifest["count"], os.path.relpath(MANIFEST, _ROOT)))
        return manifest
    os.makedirs(CORPUS_DIR, exist_ok=True)
    os.makedirs(SHARD_DIR, exist_ok=True)
    if rebuild and os.path.exists(MANIFEST):
        os.remove(MANIFEST)

    conn = rledb.connect() if use_db else None
    shards = []
    try:
        for name, pat, n, seed, kind in corpus_specs():
            src = os.path.join(CORPUS_DIR, name + ".bin")
            dst = os.path.join(SHARD_DIR, name + ".rle")
            data = generate(n, pat, seed)
            with open(src, "wb") as f:
                f.write(data)

            # 生产路径：分块流式压缩落盘（有界内存）
            info = rle.compress_file(src, dst)

            # 公开 API 最佳耗时（报表/DB 的性能列；与验收同入口）
            best_us = _best_us(lambda: rle.compress(data),
                               repeats=15 if n <= HEADLINE_N else 5)

            # 回读校验：.rle 经同一套解回，必须与源分片逐字节一致
            verify_path = dst + ".verify"
            got_n = rle.decompress_file(dst, verify_path)
            with open(verify_path, "rb") as f:
                back = f.read()
            os.remove(verify_path)
            correct = (got_n == n and back == data)

            row = {
                "name": name, "pattern": pat, "pattern_cn": PATTERN_CN[pat],
                "seed": seed, "kind": kind,
                "src": os.path.relpath(src, _ROOT),
                "dst": os.path.relpath(dst, _ROOT),
                "orig_size": n, "comp_size": info["comp_size"],
                "ratio": info["ratio"], "chunks": info["chunks"],
                "kernel": rle.KERNEL, "compress_best_us": round(best_us, 4),
                "correct": correct,
            }
            shards.append(row)
            if conn is not None:
                rledb.insert_shard(
                    conn, name=name, pattern=pat, seed=seed, orig_size=n,
                    comp_size=info["comp_size"], ratio=info["ratio"],
                    chunks=info["chunks"], kernel=rle.KERNEL,
                    compress_best_us=row["compress_best_us"],
                    correct=1 if correct else 0, source="batch",
                    detail=json.dumps({"kind": kind}, ensure_ascii=False))
            if verbose:
                print("  %-28s %-5s n=%7d comp=%8d ratio=%7.4f "
                      "best=%9.3fus %s"
                      % (name, pat, n, info["comp_size"], info["ratio"],
                         best_us, "OK" if correct else "ROUNDTRIP-FAIL"))
            if not correct:
                raise RuntimeError("分片 %s 往返校验失败" % name)
    finally:
        if conn is not None:
            conn.close()

    manifest = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "kernel": rle.KERNEL,
        "library": rle.library_path(),
        "count": len(shards),
        "total_orig": sum(s["orig_size"] for s in shards),
        "total_comp": sum(s["comp_size"] for s in shards),
        "shards": shards,
    }
    manifest["total_ratio"] = (manifest["total_comp"] / manifest["total_orig"]
                                if manifest["total_orig"] else 0.0)
    with open(MANIFEST, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    if verbose:
        print("批次完成：%d 片，原始 %d B -> 压缩 %d B，总压缩比 %.4f"
              % (manifest["count"], manifest["total_orig"],
                 manifest["total_comp"], manifest["total_ratio"]))
        print("清单：%s" % os.path.relpath(MANIFEST, _ROOT))
    return manifest


def load_manifest():
    if not os.path.exists(MANIFEST):
        return None
    with open(MANIFEST, "r", encoding="utf-8") as f:
        return json.load(f)


def main(argv):
    rebuild = "--rebuild" in argv
    print("rle 批量管线（kernel=%s）" % rle.KERNEL)
    build_batch(rebuild=rebuild)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
