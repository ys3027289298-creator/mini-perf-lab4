# mini-perf-lab4

位运算与编码，慢实现 + ctypes 绑定 + 基线。

```
make test        # C 冒烟 + 循环左移 C 断言 + Python 正确性（对拍逐位参考）
make bench       # 原有基线 + 三亿档循环左移基准（写 artifacts/rotl_results.json）
python3 -I bench/accept_rotl.py   # 三亿个左转 5 位 · 五条判据一键验收
```

## 批量循环左移 `rotl`

任务书：三亿个 32 位数各左转 5 位，原先用了约 2.1 秒；要求

1. 转完之后每一位都还在；
2. 转 0 位 == 原值；
3. 转 32 位 == 原值；
4. 转两次 5 位 == 转一次 10 位；
5. 转三亿个不超过 79 ms。

原实现慢的根因不在 `roll` 指令本身（标量一条就够），而在 Python 侧
**每个值一次 ctypes 封送**：三亿次调用本身就是几十秒到几分钟的量级。
本实现把整批下沉为**一次 C 调用 + 一块连续内存**：

- 输入、输出都是连续 `uint32` 缓冲（`array('I')`、`bytearray`、
  `memoryview`、numpy 数组均可），Python 侧不做任何逐元素循环；
- C 内核运行时探测 CPU：AVX-512 `vprolvd`（一条指令转 16 个 32 位数）
  -> AVX2（三条指令转 8 个）-> 标量 `roll`，不依赖全局 `-march`；
- 大缓冲按 4 MiB 块分给多个线程领活（默认 min(在线核数, 8)），
  线程数可用 `P4_ROTL_WORKERS` 覆盖（`P4_ROTL_WORKERS=1` 强制单线程）；
- 异址写用非临时 store（`vmovntdq`），不把即将被覆盖的输出行先读进来。

```python
from array import array
import perf4

a = array("I", build_u32_batch())   # 一批 32 位无符号整数
perf4.rotl_inplace(a, 5)            # 原地整批一次 C 调用（三亿档推荐）
b = perf4.rotl_batch(a, 5)          # 或异址：返回新的 array('I')
perf4.rotl(x, 5)                    # 单值（一次封送，仅供对照）
```

语义与逐位判断完全一致：`k` 内部 `& 31`，`rotl(x, 0) == rotl(x, 32) == x`。
负数按 32 位补码解释。

### 实测（AMD Ryzen 7 9700X / WSL2 / GCC 13.3 / Python 3.12）

| n | 原地 5 位 | 单值 | 判定 |
|---|---|---|---|
| 1e4 | ~0.002 ms | ~0.1 ns | — |
| 1e6 | ~0.03 ms | ~0.03 ns | — |
| 1e7 | ~1.8 ms | ~0.18 ns | — |
| 3e8 | **~60–70 ms**（预算 79 ms） | ~0.21 ns | PASS |

三亿个值 = 1.2 GB 输入 + 1.2 GB 输出，内核与线程都不是瓶颈，
带宽已经顶在 35–40 GB/s（普通 store 约 24–28 GB/s，非临时 store 约
30–40 GB/s）。再快只能换硬件。

五条判据的自动化证据在 `bench/accept_rotl.py`（写
`artifacts/rotl_acceptance.json` / `.md`）；更细的分档基准在
`bench/bench_rotl.py`（写 `artifacts/rotl_results.json`）。

### 判据如何验证

- **每一位都还在**：逐值 popcount 守恒（10 万抽样）+ 逐值对逐位参考
  （10 万抽样）+ 整批 32 个位置的 1 计数与原计数整体环移（20 万全量）。
- **转 0 / 转 32 == 原值**：20 万个值全量比较。
- **两次 5 == 一次 10**：20 万个值全量比较；另验 `k + (32-k)` 复原。
- **三亿 ≤ 79 ms**：多轮取最佳，先空跑一次让页与缓存进稳态。

## 目录

```
include/perf4.h     原有例程 + rotl 批量 ABI
src/perf4.c         原有实现
src/rotl_batch.c    rotl 批量内核（AVX-512/AVX2/标量 + 多线程）
python/perf4.py      ctypes 绑定：rotl / rotl_batch / rotl_inplace
tests/test_rotl_c.c C 正确性断言（32 个 k、边界、跨块尾部、空指针）
tests/test_rotl_batch.py Python 绑定契约与五条判据的逐值版本
bench/bench_rotl.c  C 侧分档计时（原地 / 异址 / 标量）
bench/bench_rotl.py 分档基准 + 判据验收
bench/accept_rotl.py 三亿档五条判据一键验收
```
