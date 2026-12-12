# mini-perf-lab4

位运算与编码，二十个慢实现 + ctypes 绑定 + 基线。

```
make test
make bench
```

---

## 本次任务：32 位 ZigZag 编码（有符号数 → 无符号数）

### 1. 题面现象与根因

把有符号数编成无符号数时，**负数编出来还是负的**。采样看到：

- 正数编出来对；
- 负数编出来不变；
- 零编出来是 `-1`。

这属于 ZigZag 编码要把符号位从最高位搬到最低位，并清掉其余高位；漏掉
最后那一步（或把符号掩码算反）就会出现上面的现象。32 位规范映射为：

```c
encode(int32 v) = (uint32)v << 1 ^ (uint32)(0u - (uint32)(v >> 31));  // 负则 ^0xFFFFFFFF
decode(uint32 u) = (int32)((u >> 1) ^ (0u - (u & 1u)));            // 奇数补 -1 掩码
```

- 负数：`E(-1)=1`、`E(-2)=3`、`E(-100)=199`，全部落进正区间；
- 零：`E(0)=0`（掩码写反成 `~0u` 时零会被编成 `0xFFFFFFFF`，即有符号 `-1`）；
- 一：`E(1)=2`；
- 端点：`E(INT32_MIN)=0xFFFFFFFF`（作为 uint32 是 4294967295，仍是正）。

编码后最高位为 0（除 `INT32_MIN` 这个宽度决定的端点），所以“编成无符号数”
后重解释成有符号不会再是负值。完整实现见 `src/perf4.c` 里的
“32 位 ZigZag 编码”一节。

### 2. 五条验收标准（一条不落）

| # | 要求 | 规范值 | 验证位置 |
|---|------|--------|----------|
| 1 | 负数编完变成正数 | `E(v)=-2v-1`（v<0），`-1..-2,000,000` 连续负数 | C G1、Python `test_g1_negatives_become_positive` |
| 2 | 零编完是零 | `E(0)=0`（单值/批量/原地） | C G2、Python `test_g2_zero_is_zero` |
| 3 | 一编完是二 | `E(1)=2` | C G3、Python `test_g3_one_is_two` |
| 4 | 解码之后回到原值 | `D(E(v))=v`，200 万随机（含一半负数）；反方向 `E(D(u))=u` | C G4、Python `test_g4_batch_roundtrip` |
| 5 | 编 1e8 ≤ 36 ms、2e8 ≤ 72 ms | `bench/zigzag32_encode_bench.c` / `_py.py` 多轮基准 | `make bench-zz32enc` |

基础正确性另含批量分派（标量/AVX2/AVX-512）、向量尾长、原地编码、同址
编码、参数校验；`./build/plain/test_zigzag32_encode_c --exhaustive` 对全部
2³² 个 int32 做编码 + 往返穷举（约数分钟，发布前跑一次即可）。

### 3. 实现要点

- **映射内核**：`zz32_encode_kernel` 一条移位 + 一条算术右移 + 一条异或，
  无分支；解码同样无分支。64 位的 `p4_zigzag_*` 是这个映射的宽度放大版。
- **SIMD**：AVX-512 一次 16 个、AVX2 一次 8 个，运行时 `__builtin_cpu_supports`
  分派；非 x86 平台自动退回标量内核，接口不变。
- **非临时存储**：输出 ≥16 MiB 时用 NT 存储，避免写分配把输入/输出挤进缓存；
  小数组仍用普通存储（缓存内更快）。
- **并行**：数组 ≥4M 个值时按 CPU 数（封顶 8）切片，每片一个线程；
  线程建不起来就在当前线程补完该片，语义不变。可用 `P4_ZZ32_THREADS`
  覆盖线程数（1 = 强制单线程）。
- **批量接口**：整段一次 ctypes 调用，Python 逐条封送（每次约 0.45 µs）
  在百万级数据上是纯开销——batch 接口把这部分彻底去掉了。

### 4. C 接口（`include/perf4.h`）

| 函数 | 作用 |
|------|------|
| `p4_zz32_encode(int32)` / `p4_zz32_decode(uint32)` | 单值规范内核 |
| `p4_zz32_encode32_batch(in, out, n)` | 整批编码，`in==out` 允许（原地） |
| `p4_zz32_encode32_inplace(buf, n)` | 原地编码（uint32 缓冲） |
| `p4_zz32_decode32_batch(in, out, n)` | 整批解码（测试/对拍用） |
| `p4_zz32_encode32_batch_scalar/_avx2/_avx512` | 显式内核（对照/测试） |
| `p4_zz32_fast_path()` / `_name()` | 运行时快路径等级 / 名称 |

错误约定：`n==0` 返回 0；`n>0` 且入参为 NULL 返回 `-1`。

### 5. Python 接口（`python/perf4.py`）

```python
from array import array
import perf4

perf4.zz32_encode(-100)                 # 199
perf4.zz32_decode(199)                  # -100
enc = perf4.zz32_encode_batch(array("i", [0, 1, -1, -2**31]))
back = perf4.zz32_decode_batch(enc)      # array('i')，往返一致
perf4.zz32_encode_inplace(buf)           # array('I') 原地编码，返回同一对象
perf4.zz32_fast_path_name()              # 'scalar' / 'avx2' / 'avx512f'
```

输入可为 `array('i')`、`bytes`/`bytearray`/`memoryview`（长度 4 的倍数）
或整数可迭代对象；`out` 可传入预分配缓冲复用，不修改输入。

### 6. 基准（本机 Ryzen 7 9700X / gcc13 -O2 基线 + 运行时 AVX-512 分派）

| 规模 | 中位数 | 最小值 | 门槛 | 判定 |
|------|--------|--------|------|------|
| 1e8 | ~21–29 ms | ~19–23 ms | 36 ms | PASS（约 1.3–1.9x 余量） |
| 2e8 | ~42–47 ms | ~37–42 ms | 72 ms | PASS（约 1.5–1.9x 余量） |

门槛按多轮最小值判定，median 同列打印（共享 VM 上邻居负载会拖慢典型轮），
每个规模另有 `MEDIAN_GATE` 行显示典型轮是否也达标。逐条 ctypes 对照：
单值调用约 0.45 µs，全部换成整批一次封送。

### 7. 一键验收

```
make test             # C 冒烟 + ZigZag 编码 C 五样 + Python unittest
make bench-zz32enc    # C/Python 1e8/2e8 性能门槛
make verify           # 以上全部，日志落 artifacts/zigzag32_encode_verification.log
```
