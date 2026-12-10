# mini-perf-lab4

位运算与编码实验室：六十余个慢实现 + ctypes 绑定 + 基线；
perf5 在同一仓库上新增**批量 popcount 高速路径**（C 硬件 POPCNT + 整批两次封送）、
验收基准、SQLite 基准表、HTTP 服务与前端看板。

```bash
make check      # 一键验收：C 测试 + Python 契约/接口测试 + 阈值基准（写基准表）
make test       # 两个 C 测试二进制（冒烟 + 批量 popcount 正确性/性能证据）
make bench      # 原有逐例基线 bench/bench.py
make bench-batch# perf5 批量验收 bench/bench_popcount.py（阈值不达标退出码 1）
python3 bench/report.py          # 从基准表读四档结果，输出 JSON（命令行取数接口）
python3 server/app.py --port 8765# 服务端 + 前端：http://127.0.0.1:8765/
```

## perf5：批量数 32 位里的置位位

### 问题与目标

旧路径 `p4_popcount` 是 32 次逐位循环的慢实现，Python 侧每个整数一次 ctypes
调用——一百万个数 = 一百万次封送（本机复现约 0.38–1.5 s，随负载）。
目标（任务书条款，`make check` 全部机器校验）：

| 条款 | 阈值 | 本机实测（Ryzen 7 9700X / WSL2，`make check` 中位数） |
|---|---|---|
| 整批封送 | 100 万整数只过 **2 次**（进/出各一块缓冲），底层 1 次 C 调用 | 钩子计数 `{in:1, out:1, c:1}` ✓ |
| 100 万批量耗时 | **≤ 2 ms** | 端到端 **0.323 ms**（约 6× 余量） |
| 单个 32 位词内核 | **≤ 2 ns/词** | C 批量内核 **0.28 ns/词**；单值调用含分派/调用约 1.0–1.3 ns |
| 一致性 | 与逐位判断完全一致 | C 四档全量逐词对 `p4_popcount`；Python 全量对 `int.bit_count` + 边界/抽样对 32 步循环 |
| 边界 | `0` 与 `0xFFFFFFFF` 正确 | 每档注入并逐词核验；另有全部单 bit / 反码单 bit |
| 规模档位 | 1 万 → 10 万 → 100 万 → 1000 万逐档达标 | 见下表，每词 0.21–0.55 ns |
| 负数 | 按 32 位补码表示计数，同样满足性能条款 | `-1→32`、`-2→31`、`INT_MIN→1`；100 万补码词 0.22 ms |

四档实测（端到端 Python 批量 API，连续 `array('I')` 输入 + `bytearray` 输出，
中位数；预算 = n × 2 ns）：

| n | C 内核 | 端到端 | 预算 | 总置位数（混合种子） |
|---:|---:|---:|---:|---:|
| 10,000 | 0.445 ns/词 | 5.5 µs（0.553 ns/词） | 20 µs | 160,216 |
| 100,000 | 0.211 ns/词 | 25.1 µs（0.251 ns/词） | 200 µs | 1,598,262 |
| 1,000,000 | 0.284 ns/词 | **0.323 ms（0.323 ns/词）** | **2 ms** | 16,001,302 |
| 10,000,000 | 0.248 ns/词 | 3.62 ms（0.362 ns/词） | 20 ms | 160,013,425 |
| 1,000,000（负数补码） | 0.267 ns/词 | 0.218 ms | 2 ms | 20,300,000 |

对照旧逐条路径：100 万次 ctypes 封送 = **0.375 s（375 ns/次）**，
新批量端到端 0.323 ms，同口径加速约 **1160×**（任务书叙述的 150× 是
含更重 Python 逐位实现/不同负载的采样；架构收益一致）。
数值随机器负载与频率波动，但阈值有 5–10× 余量；基准取多次中位数。

### 设计：为什么是两次封送

- C 入口 `p4_popcount_batch(const uint32_t *in, size_t n, uint8_t *out)`
  一次调用扫完整批：每词置位数（0..32，恰好一个字节）写入 `out`，
  返回 `uint64_t` 全批总数。Python 侧不再逐值调用。
- 封送① `perf4._marshal_in(values)`：整批归一为一块 `array('I')`
  （`list/tuple` 逐值 `x & 0xFFFFFFFF`，负数即 32 位补码；
  `bytes/bytearray/memoryview` 按小端 uint32 线格式解包；
  已经是 `array('I')` 时零拷贝复用）。
- 封送② `perf4._marshal_out(out)`：`bytearray(n)` 结果缓冲，
  经 `ctypes` 缓冲区视图直接交给 C 写入，不逐元素回传。
- 热循环用 GCC `__attribute__((target("popcnt")))` 编译出真实
  `popcnt` 指令（通用 `-O2` 下 `__builtin_popcount` 会退化成
  `call __popcountdi2`，已用 objdump 核实），4 路展开；
  运行时 `__builtin_cpu_supports("popcnt")` 分派，无 POPCNT 的机器
  自动回退等价的 SWAR 分治内核（`p4_popcount_kernel()` 报告实际内核）。
- 单值快速绑定 `perf4.popcount_fast(x)` 保留；注意 Python 单次 ctypes
  调用本身是百纳秒量级，“单个 ≤ 2 ns”的口径是 C 内核每词成本，
  由 C 测试的整环计时与基准的 ns/elem 佐证。

### 文件

| 文件 | 作用 |
|---|---|
| `src/perf4.c`（末尾 perf5 段） | SWAR/POPCNT 内核、运行时分派、`p4_popcount_batch` |
| `include/perf4.h` | 新入口声明 |
| `tests/test_popcount_batch.c` | C 正确性（边界/补码/全单 bit/四档全量逐词）+ 原生计时；`make test` 运行 |
| `python/perf4.py` | ctypes 绑定：`popcount_batch`、`popcount_fast`、`popcount_kernel`、`hex_decode`、`_marshal_in/out` |
| `python/benchdb.py` | 基准表 `bench/benchmark.db` 的 schema 与读写（bench/report/server 共用，`P4_DB` 可覆盖路径） |
| `tests/test_batch.py` | Python 契约/正确性/封送计数/DB 共 13 个用例 |
| `tests/test_server.py` | HTTP 接口 11 个用例（随机端口 + 临时库，含 raw/hex 编解码） |
| `bench/bench_popcount.py` | 四档阈值验收、双 oracle 比对、封送计数、基线对照、写库、JSON 摘要、退出码 |
| `bench/report.py` | 命令行取数接口：四档最近验收点 + 最近批次 JSON |
| `server/app.py` | 标准库 HTTP 服务：编解码路径 + 落库 + JSON API |
| `server/static/index.html` | 中文看板：指标卡、运行控件、SVG 柱状图（2 ns 预算线 + 悬停）、基准表 |

### 数据库与接口

SQLite 表 `benchmark_batch`（`bench/benchmark.db`，已 gitignore）：
`id, ts, algo, source(bench/server/codec), pattern, kernel, n, total_bits,
c_seconds, e2e_seconds, budget_seconds, ns_per_elem, marshals, correct, ok,
detail(JSON，含 0..32 分布直方图等)`。

- `GET /api/health` — 内核、库路径、阈值、档位
- `GET /api/summary` — 四档 `source=bench, pattern=mixed` 最近验收点（画图）
- `GET /api/batches?limit=100` — 最近批次（前端表格，每批总置位数）
- `POST /api/popcount` — `{"n":1000000,"pattern":"mixed|zero|ones|alt|boundary|negative","seed":...}`
  或 `{"values":[0,-1,0xFFFFFFFF,...]}`；返回总数、每词计数（≤2 万词带全量）、
  33 桶直方图、中位耗时、正确性与达标标志，并落库
- `POST /api/codec/popcount` — 编解码路径：请求体为打包 uint32 小端字节
  （`?enc=le32`，默认）或 hex 文本（`?enc=hex`，经仓库自带 `p4_hex_decode`）；
  `?format=raw` 直接回 uint8 计数流（`X-Total-Bits` 等响应头）

前端页面 `GET /` 由 `server/static/index.html` 提供，纯原生 JS + 内联 SVG，
无外部依赖；支持浅/深色（跟随系统或右上角切换，`?theme=dark|light` 可指定），
表格每 5 秒自动刷新。

## 原有实验室内容

`src/perf4.c` 保留第一批 20 个慢实现与第二批三十余个位运算/字节序/可变长编码/
RLE/打包/校验/Base32/Base64/Hex/位矩阵例程；`python/perf4.py` 保留既有
逐条 ctypes 绑定（`popcount/crc32/crc32_slow/adler32/bitmap_count/reverse/swap16`）。
`make test` 仍运行 `tests/test_perf4.c` 冒烟程序，`make bench` 仍运行
`bench/bench.py` 的原有基线。
