# mini-perf-lab4

位运算与编码实验仓库：二十余个“慢实现” + C 批量热路径 + ctypes 绑定 + 基线与验收基准。

```
make test      # C 断言测试 + Python 正确性（含 800 万逐个比对）
make bench     # 原有 lab 基准 + 格雷码还原验收基准（产出 artifacts/gray_bench.csv）
make MODE=fast # AVX2 + O3 -march=native（默认 plain：O2 可移植构建）
```

## 格雷码还原（本任务）

现象：八百万个格雷码还原后与原码对不上，第一个就差了七；采样记录里原码
1..7 都对、从 8 开始整体错开。这是**解码级联少做了一段**的典型特征：
正确解码要求 32 位全宽的 5 段右移异或（`>>1 >>2 >>4 >>8 >>16`）。
若只做到 `>>4`，低 3 位内部仍然正确（所以 0..7 全对），但第 3 位以上的
结果全错——第一个出错的格雷码 `Gray(8)=12` 会解成 15，正好差 7。

旧实现用 `while (x) { r ^= x; x >>= 1; }` 逐位循环：结果虽然正确，
但每个数的循环次数随其位宽变化，八百万个在本机约 35 ms，超过 19 ms 预算。

### 修法

| 层 | 文件 | 说明 |
|---|---|---|
| 标量单值 | `src/perf4.c` | `p4_gray_decode` 改成 5 段定长级联：无分支、移位次数与值无关；`p4_gray_to_bin` 复用同一实现 |
| 批量核心 | `src/gray_batch.c` | `p4_gray_decode_batch` / `p4_gray_encode_batch`：整段连续缓冲一次进出，8 路展开；运行时 CPUID 探测到 AVX2 时走向量内核（`vpsrld`+`vpxor`），否则标量，结果一致 |
| ctypes 绑定 | `python/perf4.py` | `gray_decode_batch(array('I'))` 整批只过一次封送，输出缓冲可预分配复用、支持原地 |
| C 测试 | `tests/test_perf4.c` | 0/1/7/8/全 1 边界 + 6.5 万连续值 + 20 万随机值与逐位参考对拍；100 万批量往返、原地、空指针 |
| Python 测试 | `tests/test_gray.py` | 五项验收逐项断言，含 800 万逐个比对与 20 万格雷码反向往返 |
| 验收基准 | `bench/bench_gray.py` | 判定 19 ms，输出 `artifacts/gray_bench.csv`，不达标 exit 1 |

五项成立条件与验证位置：

1. **还原结果与原码相等** — `bench_gray.py` ① / `test_gray.py` 800 万个逐个比对
2. **原码为零时还原为零** — ② / `test_gray.py`
3. **原码为一时还原为一** — ③ / `test_gray.py`
4. **来回一趟结果不变** — `decode(encode(x)) == x` 且 `encode(decode(g)) == g`，④
5. **还原八百万个不超过十九毫秒** — ⑤

### 用法

```python
import sys; sys.path.insert(0, "python")
from array import array
import perf4

gray = perf4.gray_encode_batch(array("I", range(8_000_000)))
orig = perf4.gray_decode_batch(gray)          # array('I')，0..7999999

gray = perf4.gray_decode(perf4.gray_encode(12345))   # 标量接口相同语义
```

`gray_decode_batch(a)` 与 `gray_encode_batch(a)` 整批只发生一次 C 调用；
`out` 可预分配复用（`gray_decode_batch(a, out)`），也支持原地
（`gray_decode_batch(a, a)`）。

### 实测（Ryzen 7 9700X / gcc 13 / Python 3.12，共享机器有并发负载）

| 构建 / 内核 | 800 万还原 best | 单元素 |
|---|---|---|
| fast（AVX2） | ~1.9–3.0 ms | ~0.23–0.37 ns |
| plain（运行时同样选 AVX2） | ~1.9 ms | ~0.23 ns |
| 强制标量（`-DP4_GRAY_NO_AVX2`） | ~3.1 ms | ~0.39 ns |
| 旧 while 逐位循环（对照） | ~35 ms | ~4.4 ns |

端到端（含 ctypes 封送、Python 侧一次调用）约 3 ms。三种内核在
800 万值上都与逐位参考逐项一致。

## 原 lab 内容

位运算（popcount/clz/ctz/位反转/位域/位矩阵）、校验（CRC32 逐位与查表、
Adler32、FNV、Murmur、DJB2、CRC16）、编码（Base64/Base32/Hex/Gray/
RLE/PackBits/varint）等的慢实现与对照；`bench/bench.py` 为原有基线。
