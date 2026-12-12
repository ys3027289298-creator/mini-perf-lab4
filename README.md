# mini-perf-lab4

位运算与编码，二十个慢实现 + ctypes 绑定 + 基线。

```
make test
make bench
```

## next_pow2：不小于给定值的最小二的幂

题目五样（缺一不可）：

1. 结果是不小于给定值的最小二次幂：`65 -> 128`（错误实现会给 `64`），
   采样档 `64 -> 64`、`65 -> 128`、`127 -> 128`；
2. `1 -> 1`；
3. 给定二次幂返回它本身（`64 -> 64`）；
4. `0 -> 1`；
5. 性能：单次 <= 1 ns，一千万次 <= 10 ms（同一条预算：1 ns × 1e7 = 10 ms）。

实现：`include/perf4.h` 的内联热核心 `p4_next_pow2_u32` 用
`32 - __builtin_clz(x-1)` 一条前导零序列 O(1) 取 ceil；`src/perf4.c` 的
`p4_next_pow2` 是它的 ABI 包装，另有 64 位入口 `p4_next_pow2_i64` 与
批量 `p4_next_pow2_batch`；`python/perf4.py` 提供 `next_pow2` /
`next_pow2_batch` ctypes 绑定。

一键验收（C 断言 + Python 契约 + plain/fast 两档一千万次 best-of-45 绑核闸门
+ 验收报告）：

```
bash bench/verify_next_pow2.sh
```

产物：`artifacts/next_pow2_acceptance.{json,md}`、`artifacts/next_pow2_bench.csv`、
`artifacts/next_pow2_cbench_{plain,fast}.json`。

单独运行：

```
make test                         # C 五项契约断言（退出码即结果）
python3 -I tests/test_next_pow2.py
make bench-next                   # plain -O2 硬闸门
make MODE=fast bench-next         # -O3 -march=native 对照
python3 -I bench/bench_next_pow2.py
```
