# 三亿个 32 位数左转 5 位 · 验收结果

- 库：`/home/ys/feedback/uidreczz28k8WjDC8e2/build/plain/libperf4.so`
- 分派：`avx512`，线程：8
- 规模：300000000 个值（1.20 GB）

| 判据 | 结果 | 实测 |
|---|---|---|
| 每一位都还在 | PASS | 逐值 popcount + 逐值参考 + 全局按位计数环移 |
| 转 0 位 == 原值 | PASS | 20 万值全量 |
| 转 32 位 == 原值 | PASS | 20 万值全量 |
| 转两次 5 == 转一次 10 | PASS | 20 万值全量 |
| 三亿 ≤ 79 ms | PASS | best 60.21 ms（mean 63.39 ms，39.9 GB/s） |

结论：**五条全部通过**
