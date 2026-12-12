# mini-perf-lab4

位运算与编码，慢实现 + ctypes 绑定 + 基线。

```
make test                 # C 契约测试（含 floor_pow2 五项断言）
python3 -I tests/test_floor_pow2.py   # Python/ctypes 五项契约对拍
make bench                # 旧基线 bench/bench.py
make bench-floor          # floor_pow2 的 C 性能闸门（默认 plain -O2）
make MODE=fast bench-floor            # -O3 -march=native 对照档
bash bench/verify_floor_pow2.sh       # 一键全量验收，产物在 artifacts/
```

## 不大于给定值的最大二次幂 `floor_pow2`

需求是 floor power of two：`floor_pow2(63) == 32`、`floor_pow2(64) == 64`。
采样里“63 得到 64、64 得到 64”是向上取整路径 `p4_next_pow2`（src/perf4.c）的行为，
它和 floor 是两个函数，不能混用。线上给定值来自上游配置，还会出现负数档位：
旧的无符号 ABI（`unsigned`/`c_uint`）把负数回绕成大无符号数，例如 `-1` 变成
`0xFFFFFFFF` 后 floor 结果恒为 `0x80000000`，与输入大小无关；`p4_next_pow2`
在高位为 1 时左移溢出归 0，还会在 `while (p < x) p <<= 1` 里死循环。

本次交付把契约分成两层：

- C 热核心 `p4_floor_pow2_u32`（include/perf4.h 里的 `static inline`）：
  前导零硬件指令，`x == 0 -> 0`，其余 `1 << (31 - clz(x))`，O(1)、无分支循环；
  导出符号 `p4_bit_floor` 是它的 ABI 包装，签名与既有代码完全兼容。
- 有符号失败入口 `p4_floor_pow2(int64_t x, uint64_t *out)`（src/perf4.c）：
  `x >= 0` 返回 0 并写结果（支持整个 int64 非负域，最大 `2^62`）；
  `x < 0` 返回 `-1` 表示失败且不改写 `*out`；`out == NULL` 返回 `-2`。
- 批量路径 `p4_bit_floor_batch(const uint32_t *in, uint32_t *out, size_t n)`，
  一次调用处理整段连续内存。

Python 绑定在 python/perf4.py：

```python
import perf4

perf4.floor_pow2(63)    # 32   —— 题目回归点
perf4.floor_pow2(64)    # 64   —— 二次幂返回自身
perf4.floor_pow2(0)     # 0
perf4.floor_pow2(1)     # 1
perf4.floor_pow2(-1)    # 抛 ValueError：负数按契约返回失败
perf4.bit_floor(63)     # 32   —— 裸 u32 标量，带 0..2^32-1 范围守卫
```

`floor_pow2` 只接受 `int`；负数在 Python 侧直接抛 `ValueError`（对应 C 的 `-1`），
`0 <= x <= 2^63-1` 走 C 实现，更大的 Python 整数用任意精度位长兜底，数学契约不变。
整批用 `array('I')` 走 `perf4.floor_pow2_batch(a, out)`，一千万个值只过一次 ctypes 封送；
逐条标量 ctypes 调用每次都有封送成本（本机约数百 ns/次，见验收 CSV），不是 1 ns
预算的目标路径。

### 五条契约与性能预算

五条正确性要求由 tests/test_perf4.c 与 tests/test_floor_pow2.py 双重锁定：
结果不大于输入（0..200000 全量 + 数十万随机对拍独立循环/位长参考）、
二次幂恒等（2^0..2^62）、零 -> 零、一 -> 一、负数失败（C 返回 -1 且 out 不变，
Python 抛 ValueError）。

性能口径：N = 10,000,000，45 轮 best-of、5 轮预热、C 进程单核绑定，
预算 best 总时长 ≤ 10 ms（折合单次 ≤ 1 ns，两者是同一条线）。
AMD Ryzen 7 9700X / WSL2、最终一键验收那一轮（当时整机 load 四十余，
几十个并行任务在抢 16 个核）的实测，全部路径仍 PASS
（artifacts/floor_pow2_acceptance.md 与 floor_pow2_cbench_*.json 是原始数字）：

| 路径（plain `-O2`） | best 1e7 耗时 | 单次 |
|---|---|---|
| 内联核心 `p4_floor_pow2_u32`（硬闸门，题目口径） | 5.65 ms | 0.565 ns |
| 导出标量 `p4_bit_floor` 逐条调用 | 7.64 ms | 0.764 ns |
| 批量 `p4_bit_floor_batch`（含 80MB 读写） | 3.95 ms | 0.395 ns |
| 有符号契约入口 `p4_floor_pow2` 逐条 | 7.68 ms | 0.767 ns |
| fast（`-O3 -march=native`）内联核心 | 0.62 ms | 0.062 ns |
| Python 一次封送批量（ctypes，fast 库） | 3.39 ms | 0.339 ns |

机器上同时跑着几十个并行任务，中位数会被调度和内存带宽抢占抬高，
所以基准用多轮 best-of 判定（轮数加到 45 以保证高负载下也能捕到安静切片）；
`bench/bench_floor_pow2.c` 的退出码只绑定题目真正对应的内联核心硬闸门，
其余三条路径的同预算标志原样写进 JSON/CSV，不掩饰抖动。
`bash bench/verify_floor_pow2.sh` 在最终一轮退出码为 0、验收 JSON `all_pass=true`。
完整原始数据在 artifacts/floor_pow2_cbench_{plain,fast}.json、
artifacts/floor_pow2_bench.csv 与 artifacts/floor_pow2_acceptance.json。
