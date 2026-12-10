# mini-perf-lab4

位运算与编码，慢实现 + ctypes 绑定 + 基线。

```
make test          # C 测试 + Python 正确性（对拍逐位参考）
make bench         # 旧基线 + clz 批量基准（自动构建 fast 库）
make MODE=fast ... # 硬件 lzcnt + O3 + -march=native（默认 fast 模式）
make MODE=plain .. # 可移植基线：O2，bsr 序列，不依赖 lzcnt
```

## 批量前导零 `clz_batch`

逐条 ctypes 调用每次都过一次封送：一百万个整数 = 一百万次封送，约 1.4 s，
单次耗时是硬件指令的上百倍，时间几乎全花在封送和返回值搬运上。

`clz_batch` 把整批压成**一次调用、两块连续内存**（输入/输出均为 `array('I')`），
整批只过一次封送（入站输入 + 出站输出），C 侧单遍写满输出缓冲，
Python 不搬运任何逐元素返回值；输出缓冲可预分配复用，适合服务端热路径。

```python
from array import array
import perf4

a   = array("I", build_u32_batch())   # 一批 32 位无符号整数
out = array("I", [0]) * len(a)        # 可选：预分配并复用
perf4.clz_batch(a, out)               # 整批一次封送；0 -> 32
```

语义与逐位判断完全一致：`clz(0)=32`、`clz(1)=31`、`clz(0x80000000)=0`。
C 端在 fast 模式下自动向量化为 AVX-512 `vplzcntd`（不可向量化平台退回标量 lzcnt/bsr）。

### 基准（AMD 9700X，fast 构建；artifacts/clz_bench.csv）

| n | 整批耗时 | 单元素 | 判定 |
|---|---------|--------|------|
| 1e4 | ~0.002 ms | ~0.2 ns | — |
| 1e5 | ~0.007 ms | ~0.07 ns | — |
| 1e6 | ~0.07 ms（目标 <2 ms） | ~0.07 ns（目标 <2 ns） | PASS |
| 1e7 | ~3–4 ms | ~0.4 ns | match |

对照：逐条封送的标量 `clz` 单次约 200–280 ns；批量把 1e6 的封送次数从
1,000,000 降到 1，端到端提速约四个数量级。plain（bsr）构建同样正确且 1e6 < 0.5 ms。
