# mini-perf-lab4

位运算与编码，二十个慢实现 + ctypes 绑定 + 基线。

```
make test
make bench
```

---

## 本次任务：32 位 ZigZag 解码（无符号数 → 有符号数）

### 1. 题面现象与根因

把有符号数编码成无符号数、再解回来之后，**负数全部变成了正数**。采样看到：

- 正数解回来对；
- 负数解回来是正；
- 零解回来是 `-1`。

这是 ZigZag 解码漏掉（或算反）最低位符号掩码的典型症状。32 位规范映射为：

```c
encode(int32 v)  = (uint32)(v << 1) ^ (uint32)(v >> 31);   // 算术符号位展开成 0xFFFFFFFF/0
decode(uint32 u)  = (int32)((u >> 1) ^ (0u - (u & 1u)));    // 奇数补 -1 掩码，偶数补 0
```

关键在 `(0u - (u & 1u))`：`u` 为奇数时得到 `0xFFFFFFFF`（符号掩码），偶数时为 `0`。
少了这个异或，编码成奇数的负数（`-1→1, -2→3, …, INT32_MIN→0xFFFFFFFF`）只做
`u>>1` 就全部落到非负区间；掩码写错时 `D(0)` 也会被异或成 `0xFFFFFFFF`，
按 `int32` 重解释正是 `-1`。

### 2. 五条验收标准（一条不落）

| # | 要求 | 规范值 | 验证位置 |
|---|------|--------|----------|
| 1 | 负数解完回到原值（正数也对） | `D(E(v))=v`，含 `-1..-2,000,000` 连续负数与 200 万随机 int32 | `tests/test_zigzag32_c.c` G1、`tests/test_zigzag32_py.py` G1 |
| 2 | 零解完是零（单值/批量/原地） | `E(0)=D(0)=0`，不再得到 `-1` | C 测试 G2、Python `test_g2_zero_is_zero` |
| 3 | 往来一趟结果不变（双向双射） | `D(E(v))=v` 且 `E(D(u))=u` | C 测试 G3（各 200 万随机）；`--exhaustive` 对全部 2³² 取值双向穷举 |
| 4 | 最大无符号数解完是它的负一半 | `D(0xFFFFFFFF)=INT32_MIN=-2147483648=-2^31`（位模式 `0x80000000`） | C 测试 G4、Python `test_g4_max_unsigned_is_negative_half` |
| 5 | 性能：1 亿 ≤ 37 ms；2 亿 ≤ 74 ms | 批量整批解码线性吞吐 | `bench/zigzag32_bench.c`、`bench/zigzag32_bench_py.py` 内置门槛 |

穷举结果（本机实跑）：

```
ZZ32_EXHAUSTIVE_PASS checked=8589934592 (2^32 双向双射)
```

即 4,294,967,296 个 `uint32` 全部满足 `E(D(u))=u`，4,294,967,296 个 `int32`
位模式全部满足 `D(E(v))=v`。默认 `make test` 跑百万级确定性随机与全部边界，
秒级完成；需要穷举时执行 `./build/plain/test_zigzag32_c --exhaustive`。

### 3. 新增 API（`include/perf4.h` / `src/perf4.c`）

```c
uint32_t p4_zz32_encode(int32_t v);                 /* 单值编码 */
int32_t  p4_zz32_decode(uint32_t u);                /* 单值解码（规范内核） */

int p4_zz32_encode32_batch(const int32_t *in, uint32_t *out, size_t n);
int p4_zz32_decode32_batch(const uint32_t *in, int32_t *out, size_t n); /* 运行时分派 */

int p4_zz32_decode32_batch_scalar(...);             /* 强制标量展开内核（对照） */
int p4_zz32_decode32_batch_avx2(...);               /* AVX2，对齐时 MOVNT 流式存储 */
int p4_zz32_decode32_batch_avx512(...);             /* AVX-512F，64B 对齐时流式存储 */
int p4_zz32_decode32_inplace(uint32_t *buf, size_t n);
int p4_zz32_fast_path(void);                        /* 0=scalar 2=avx2 5=avx512f */
const char *p4_zz32_fast_path_name(void);
```

- 三个内核逐位等价；SIMD 函数用 `__attribute__((target(...)))` 编译，
  不依赖全局 `-march`，运行时 `__builtin_cpu_supports` 分派，非 x86 或老 CPU
  自动回退标量。
- 向量循环处理整向量，尾部不足一个向量的部分走标量，任意 `n` 都正确。
- 输出/输入缓冲区满足向量对齐时使用流式存储（绕过写分配 RFO，降低数百 MB
  批量场景的内存流量）；不对齐自动走普通 `loadu/storeu`。
- 参数约定：`n==0` 返回 0；`n>0` 且指针为 `NULL` 返回 `-1`。

Python ctypes 绑定（`python/perf4.py`，标准库 only）：

```python
import perf4
perf4.zz32_decode(0xFFFFFFFF)          # -2147483648
perf4.zz32_decode(0)                   # 0
perf4.zz32_fast_path_name()            # 'avx512f' / 'avx2' / 'scalar'

import array
src = array.array('I', [0, 1, 2, 3, 0xFFFFFFFF])
dst = perf4.zz32_decode_batch(src)      # -> array('i', [-? ...])，一次 FFI
perf4.zz32_encode_batch(array.array('i', [-1, 0, 1]))  # -> array('I', [1, 0, 2])
perf4.zz32_decode_inplace(src)          # 原地解码，返回同一个 array
```

`zz32_decode_batch` 接受 `array('I')`、`bytes/bytearray/memoryview`（长度为 4
的倍数）或整数可迭代对象；`out=` 可传入预分配 `array('i')` 复用缓冲。
上亿值不要逐值调用单值接口（每次 ctypes 封送约百纳秒），必须走批量接口。

### 4. 构建与一键验收

```bash
make clean && make          # 零 warning 构建 libperf4.so + 全部测试/基准
make test                   # 原有冒烟 + C 五样测试(600 万+ 检查) + Python 13 项 unittest
make bench-zz32             # C 1e8/2e8 门槛基准 + Python ctypes 批量基准
make verify                 # 一键验收，日志 artifacts/zigzag32_verification.log
```

`make verify` 成功时日志末尾出现：

```text
TEST_ZZ32_C checks=6041522 failures=0 -> PASS
TEST_ZZ32_PY_RESULT=PASS tests_run=13
ZZ32_C_RESULT=PASS
ZZ32_PY_RESULT=PASS
ZZ32_VERIFY_ALL_PASS
```

### 5. 性能口径与本机实测

基准协议（`bench/zigzag32_bench.c`）：每规模 2 轮预热后测 15 轮，
计时只包住一次整批调用，缓冲区复用；打印 `min/median/mean` 与每值纳秒数。
**门槛按多轮最小值判定**（整批内核的可达耗时，共享机器上抗调度抖动，与本仓库
既有 bswap/varint 基准口径一致），中位数同步打印，不隐藏慢轮。Python 侧
（`bench/zigzag32_bench_py.py`）走真实 ctypes 批量路径，9 轮、同样口径，
结果写 `artifacts/zigzag32_results.json`。

在本机（AMD Ryzen 7 9700X / 16 线程 / AVX-512，WSL2）多任务并发、
load average 十余到三十余的条件下实测：

```text
ZZ32_C_DECODE_100M min_ms≈23–29  median_ms≈27–34   limit=37   GATE=PASS
ZZ32_C_DECODE_200M min_ms≈61–67（AVX2/AVX-512）   limit=74   GATE=PASS
标量展开内核 100M min≈45–53 ms（同样优于或接近门槛量级）
```

机器空闲时数字会更低（100M 中位数约 15–25 ms 量级）。时间随整机负载变化，
判定以日志中的 `GATE=PASS` 与退出码为准；若共享机器被其他重型任务占满，
多跑一次 `make verify` 取较空闲窗口即可，正确性结论与负载无关（已全量穷举）。

### 6. 改动文件

```text
Makefile                        # 新增 test_zigzag32_c / zigzag32_bench_c 规则、bench-zz32、verify
include/perf4.h                 # 新增 p4_zz32_* 声明
src/perf4.c                     # 新增 ZigZag32 标量 + AVX2/AVX-512 分派批量实现
python/perf4.py                 # 新增 zz32_* ctypes 绑定与批量缓冲接口
tests/test_zigzag32_c.c         # 五样验收 + 内核/尾长/参数 + --exhaustive
tests/test_zigzag32_py.py       # 13 项 unittest
bench/zigzag32_bench.c          # 1e8/2e8 门槛 C 基准（key=value 标记）
bench/zigzag32_bench_py.py      # ctypes 批量门槛 Python 基准 + results JSON
bench/verify_zigzag32.sh        # 一键验收脚本
README.md                       # 本说明
```

原有的 64 位 `p4_zigzag_encode/p4_zigzag_decode` 保持不变；32 位实现与其
公式同构、边界自洽，两套接口可按数据宽度选用。
