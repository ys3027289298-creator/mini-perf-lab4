# mini-perf-lab4

位运算与编码实验室：六十余个慢实现 + C 实现 + ctypes 绑定 + 基线。
其中**位图置位位数统计**是本仓库的性能验收主线：原逐位实现
（`p4_bitmap_count_slow`，每位一次索引/移位/测试）在 1 MiB 上约 2.4–3.5 ms、
100 MiB 约 240–410 ms；快速路径按 64 位字做 popcount 并在 x86 上运行时分派
AVX-512 VPOPCNTDQ / 硬件 POPCNT / 可移植 SWAR，最终 `make verify` 实测
1 MiB 中位 9.2 µs（最佳 8.4 µs）、100 MiB 中位 3.43 ms（最佳 3.20 ms；
本机并行任务较多时 p90 约 4–8 ms），相对原实现提速 110–414×、相对任务书
基线数字 70–260×，结果与逐字节计数完全一致，且不产生任何与位图同阶的额外内存。

## 位图统计的实现要点

- `src/perf4.c`
  - `p4_bitmap_count_slow`：原始逐位基线，保留作正确性/提速对照。
  - `p4_bitmap_count_fast`：`nbits/64` 个完整 64 位字 + 尾部 `nbits%64` 掩码；
    LSB-first 打包语义与基线一致，尾字节/尾字里的填充位不计。
  - 运行时分派：`__builtin_cpu_supports` 选择 AVX-512 VPOPCNTDQ
    （`target` 属性，无需全局 `-mavx512`）→ 4 累加器硬件 POPCNT
    （`target("popcnt")`）→ 无 ISA 依赖的 SWAR 位并行兜底。
  - 全程只读输入、`memcpy` 取字（无对齐/别名问题）、零堆分配；
    `p4_bitmap_count` 规范入口即快速路径，并累计 `p4_bitmap_count_calls`
    供封送审计。
- `python/perf4.py`：ctypes 绑定。`bitmap_count(bm, nbits)` 对 `bytes` 走
  `c_char_p` 直接传内部缓冲指针（**零拷贝**，整块图一次 FFI 调用）；
  `count_bits(bm)` 另支持 `bytearray / memoryview / ctypes 数组`
  （`from_buffer` 共享内存或 `c_void_p` 裸指针）。可用环境变量
  `PERF4_LIB` 指定 `.so`（如 ASan 构建）。

## 验收闸门

```sh
make test       # C 单测：0..4100 位 × 全零/全一/随机 与 64KiB 随机，
                # fast/入口/slow 三方逐位一致（ASan+UBSan 见下）
make verify     # 1/2/5/10/20/50/100 MiB 各档：正确性双对照、全零、
                # 20× 提速、≤200µs@1MiB、≤20ms@100MiB、封送预算、RSS 采样；
                # 写出 artifacts/bitmap_gate_report.json，任一不过退出码 1
make test-py    # 账目层 + HTTP 接口 unittest（12 项）
make bench      # 原有各算子快速基线（位图行给出 fast/slow 对照）
```

闸门门槛（任务书）与最终实测（2026-12-11 04:07，AMD Ryzen 7 9700X / WSL2，
报告见 `artifacts/bitmap_gate_report.json` 与 `.md`；多次运行数字随机器负载波动，
门槛均有数量级余量）：

| 门槛 | 要求 | 最终实测中位 |
|---|---|---|
| 1 MiB 计数 | ≤ 200 µs | **9.2 µs**（最佳 8.4 µs） |
| 100 MiB 计数 | ≤ 20 ms | **3.43 ms**（最佳 3.20 ms，p90 4.17 ms） |
| 较原逐位实现 | ≥ 20× | 1 MiB **414×** / 100 MiB **111×** |
| 对任务书基线（2.4 ms / 240 ms） | ≥ 20× | **260× / 70×** |
| 与逐字节计数 | 完全一致 | 426 组尾部扫描 + 7 档 × 3 模式全过 |
| 全零位图 | 返回 0 | 各档均为 0；100 MiB 计数 RSS 增量 0.03 MiB（采样噪声） |
| 封送 | 整张 ≤ 2 次 | 每次计数恰好 1 次 FFI 入口，bytes 路径整图复制 0 |

Sanitizer 验证：

```sh
make MODE=asan test                       # ASan+UBSan 下 C 测试全过
ASAN_LIB=$(gcc -print-file-name=libasan.so) UBSAN_LIB=$(gcc -print-file-name=libubsan.so) \
  LD_PRELOAD="$ASAN_LIB:$UBSAN_LIB" ASAN_OPTIONS=detect_leaks=0 \
  PERF4_LIB=$PWD/build/asan/libperf4.so python3 bench/bitmap_tiers.py
```

（ASan 假栈下曾暴露 AVX-512 水平求和数组的对齐存储隐患，已用
`_Alignas(64)` 修复。）

## 服务端内存账目路径（数据库账目表 + 接口 + 前端）

位统计跑在服务端账目路径上：`server/accounting.py` 调用同一 C 快速路径统计
每张位图的置位位数，upsert 进 SQLite 账目表 `bitmap_account`
（`image_id, nbytes, nbits, bit_count, density, source, 时间戳`；
只存用量，不存位图本体）；`server/app.py` 用标准库 `http.server` 提供接口，
`server/static/index.html` 是中文看板（汇总瓦片、每张图的位数/密度/比例条、
记账上传、演示数据、闸门状态卡，明暗双主题）。

```sh
make serve      # 构建并启动 http://127.0.0.1:8099 ，自动播种 6 张演示账目
```

接口：

- `GET  /api/health`：原生库路径与 FFI 入口计数；
- `GET  /api/images`：账目表全部行 + 汇总；`GET /api/images/<id>`：单行；
- `POST /api/images`：JSON `{"image_id","nbits"?,"bitmap_b64"}`，
  或原始字节流 + `X-Image-Id` / `X-Nbits` 头；
- `POST /api/demo/seed`：写入确定性演示数据；
- `GET  /api/gate-report`：读取 `artifacts/bitmap_gate_report.json`。

手工记账示例：

```sh
printf '\xff\x00\xaa\x00' | curl -X POST --data-binary @- \
  -H 'Content-Type: application/octet-stream' \
  -H 'X-Image-Id: demo-001' -H 'X-Nbits: 32' \
  http://127.0.0.1:8099/api/images
# -> {"ok": true, "image": {"image_id": "demo-001", "bit_count": 12, ...}}
```

## 目录

```
include/perf4.h          全部 C 接口声明
src/perf4.c              慢实现全集 + 位图快速统计/分派/基线
python/perf4.py          ctypes 绑定与零拷贝门面
bench/bench.py           原有算子基线
bench/bitmap_tiers.py    位图验收闸门（正确性/性能/封送/内存，出 JSON 报告）
tests/test_perf4.c       C 单测（含位图一致性扫描）
tests/test_accounting.py 账目层与 HTTP 接口测试
server/                  SQLite 账目层 + HTTP 服务 + 前端看板
artifacts/               闸门 JSON 报告（运行 make verify 生成）
```
