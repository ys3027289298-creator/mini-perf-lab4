# mini-perf-lab4

位运算与编码，六十余个慢实现模板 + ctypes 绑定 + 基线。

```
make test      # C 冒烟（test_perf4）+ rlefast C 测试（test_rle，含双向兼容）
make test-py   # Python 契约/往返/文件管线测试 + 服务端 HTTP 测试
make bench     # lab4 原有位运算/校验基线
make check     # test + test-py + 六条判据验收（写 artifacts/rle_acceptance.{json,md}）
```

## perf lab 5：高速 RLE 分片压缩（rlefast）

任务背景：服务端产出一批约 4800 B 的文件分片，旧的逐字节 RLE 压一份
4800 B 要约 19 µs，流涨到 960000 B（200 倍）耗时同步涨约 200 倍，
峰值内存约为输入的 1.5 倍；压缩结果落成文件，服务端按需读取，
报表统计压缩比。要求：单次 4800 B ≤ 2 µs、1 MiB ≤ 400 µs、比旧实现
快 ≥ 20×、同一套编解码原样往返、连续段长 ≤ 255、峰值内存 ≤ 输入 1.5×。

### 线格式（与 `p4_rle_bytes` / `p4_rle_unbytes` 完全相同）

一串记录，每条 `[uint8 run_len(1..255)][uint8 value]`：

- 长度 1..255 的连续段一条记录；超过 255 在 255 处切分；
- 全不同字节 → 每字节一条 `[1][b]`，输出约 2n（题面“压出来比原长”）；
- 全相同字节 → 每 255 B 一条 `[255][c]`，4800 B 仅 19 条共 38 B。

因此新内核与仓库旧内核**字节级同构、双向互解**（`tests/test_rle.c`、
`tests/test_rle.py`、验收 C4 均有断言）。

### 实现与性能要点

- `src/rlefast.c` + `include/rlefast.h`：三档运行时分发
  `avx2`（32 B 块，`__attribute__((target("avx2")))` +
  `__builtin_cpu_supports`）/ `sse2`（16 B 块，x86-64 基线）/ 纯 C 标量回退。
- 高熵单段流：SIMD 相邻字节相等掩码一次定位整块等邻接边；
  全异块用 `unpack` + `permute` 直接交错成 `[1][b0][1][b1]…`，
  每 16/32 输入字节仅数次向量操作。
- 真实连续段：向量/64 位字按“与重复字节异或 + ctz 找首个差异”扫描，
  段长在 255 切分；解码对 `cnt==1` 直写、其余 `memset`。
- 内核不 malloc；Python 绑定 `python/rle.py` 缓存 ctypes 数组类型、
  `compress()` 走线程局部复用 scratch（避免每次动态建数组类型触发 GC
  抖动——该坑曾让 1 MiB 公开入口从 ~100 µs 劣化到 ~1.5 ms）。
- 生产文件路径 `compress_file()` 分块流式（默认 64 KiB，输出缓冲按本文件
  最大块长分配），工作集 O(chunk) 与文件总长无关。

本机（AMD Ryzen 7 9700X / Ubuntu 24.04 WSL2 / gcc 13 -O2，
验收脚本最佳样本口径）实测：

| 规模 | 形态 | 公开 compress best | 时限 |
|---|---|---|---|
| 4800 B | 五形态最差（随机短段） | ~1.8 µs | ≤ 2 µs ✅ |
| 1 MiB | 五形态最差（随机短段） | ~270 µs | ≤ 400 µs ✅ |
| 4800 B | 对纯 Python 朴素 RLE | 80–253× | ≥ 20× ✅ |
| 960k/1MiB 高熵 | 对仓库旧 C 朴素 `p4_rle_bytes` 同形状包装 | 18–47× | — |
| 流式内存探针 | 4800 / 960k / 1MiB tracemalloc 峰值/n | 1.16 / 0.41 / 0.38 | ≤ 1.5 ✅ |

数字随机器负载与采样次数波动，权威结果以
`python3 bench/rle_acceptance.py` 写出的
`artifacts/rle_acceptance.{json,md}` 为准（退出码 0 = 六条全过）。

### 批处理 / 报表 / 服务

```
make batch        # 确保 41 个确定性服务分片就绪（已存在则幂等跳过；
                  # make batch-rebuild 强制重建），压到 data/rle_shards/*.rle，
                  # 回读校验，写 data/rle_manifest.json 与 bench/rle_report.db
make bench-rle    # fast / 旧 C / 纯 Python 三组同口径对比，写 rle_bench 表
make report       # 读 DB+清单，生成 artifacts/rle_report.md（压缩比报表）
make server       # 标准库 HTTP 服务（自动确保批次就绪）：127.0.0.1:8771
```

服务路由（仅标准库）：

- `GET /` 离线中文仪表盘（`server/static/index.html`，内联 SVG 发散图 +
  压缩比表 + 基准表 + 分片列表 + 在线压缩）；
- `GET /api/health`、`GET /api/summary`（分形态压缩比/基准点/验收状态）；
- `GET /api/shards[?pattern=]`、`GET /api/shard/<name>/compressed`
  （取 .rle 记录流）、`GET /api/shard/<name>/raw`（服务端按需解回原样）；
- `POST /api/compress`（原始字节入，回压缩元数据；`?raw=1` 回 .rle 流）。

`tests/test_server.py` 在随机端口起真服务覆盖上述路由与往返。

### 目录

```
include/rlefast.h      高速 RLE 内核接口
src/rlefast.c          AVX2/SSE2/scalar 三档编码 + 严格解码 + 自检
python/rle.py          ctypes 绑定、compress/decompress、流式文件 API
python/rle_batch.py    分片语料生成 + 批量压缩落盘 + 清单
python/rledb.py        批次/基准/验收 SQLite 台账
bench/bench_rle.py     三组实现对比基准
bench/rle_acceptance.py 六条判据验收（产物 artifacts/rle_acceptance.*）
bench/rle_report.py    压缩比报表生成
server/app.py          按需读取/解回的 HTTP 服务
server/static/index.html  仪表盘
tests/test_rle.c       C 侧固定向量/双向兼容/畸形流/计时
tests/test_rle.py      Python 契约与正确性（22 项）
tests/test_server.py   HTTP 集成测试（10 项）
```

`data/`（语料与 .rle 产物）与 `bench/rle_report.db` 为生成数据，已在
`.gitignore` 忽略；验收报告 JSON/MD 落在 `artifacts/`。

## lab4 原有内容

`src/perf4.c` / `include/perf4.h` 保留六十余个朴素位运算、校验、编码
慢实现（popcount 逐位、CRC 逐位/重建表、RLE、base64/32、varint、
位矩阵等），`python/perf4.py` 是 ctypes 绑定，`bench/bench.py` 是基线。
