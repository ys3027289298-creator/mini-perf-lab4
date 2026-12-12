# mini-perf-lab4

位运算与编码，六十余个慢实现模板 + ctypes 绑定 + 基线；本仓库在模板库之上
完成一道「C/C++/Rust 极限性能优化」任务：**三亿个 32 位数各右转 5 位**。

## 任务口径（以任务书原文为准）

> 把三亿个三十二位数各右转五位，转完之后最低五位是原来最高五位。

即对每个 `uint32_t x`、移位 `k`（`k & 31`，`k=0/32` 为恒等）：

```
结果第 b 位 = 输入第 (b-k) mod 32 位
y = (x << k) | (x >> (32 - k))     # k=5 时 (y & 31) == (x >> 27)
```

> 注：这条接线在 C 的位下标约定下与模板里早先的标量 `p4_rotl` 同公式；
> 模板中按 C 位移习惯命名的 `p4_rotr` 是相反方向。批量任务一律以任务书
> 给定的「最低 k 位接原最高 k 位」为准，`src/rotr_batch.c` 与
> `tests/test_rotr_c.c` 用逐位参考锁死该映射。

五条验收（`bench/accept_rotr.py` 全部硬检查）：

1. 转完之后每一位都还在（popcount 守恒 + 逐值对拍 + 全局按位计数环移）；
2. 转 0 位等于原值；
3. 转 32 位等于原值；
4. 转两次 5 位等于转一次 10 位；另含「转 1 位也对」与头条接线；
5. 性能（连续缓冲、一次 ctypes → C 调用、best-of 多轮）：
   三亿个 ≤ **82 ms**，六亿个 ≤ **164 ms**。

## 构建与验证

```
make test      # 原有冒烟 + 右转 C 断言（scalar/avx2/avx512 三条分派）+ Python 对拍
make accept    # 一键跑三亿/六亿五条判据，写 artifacts/rotr_acceptance.{json,md}
make bench     # 原有基线 bench/bench.py + 三亿档 C 内核基准（artifacts/rotr_results.json）
```

也可单独运行：

```
python3 -I tests/test_rotr_batch.py          # Python 正确性（可用 P4_ROTR_FORCE 覆盖分派）
python3 -I bench/accept_rotr.py              # 完整验收（约 1–3 分钟，含 3.6 GB 缓冲）
./build/plain/bench_rotr 300000000 0 7        # C 内核 inplace/copy/scalar 对照
```

## 实现要点（`src/rotr_batch.c` + `python/perf4.py`）

- 整批下沉为**一次 C 调用 + 一块连续 uint32 内存**，Python 侧无逐元素循环；
  接受 `array('I')` / `bytearray` / `memoryview` / numpy uint32 连续缓冲，零拷贝。
- 运行时分派（不依赖全局 `-march`）：AVX-512 `vprolvd`/`vprord` 等价的
  `_mm512_rolv_epi32`（一条指令 16 个）→ AVX2 `sllv+srlv+or`（8 个）→ 标量。
- 大缓冲按 4 MiB 块由最多 8 个线程共享游标领活；主线程也领活；
  `P4_ROTR_WORKERS=1` 可关多线程，`P4_ROTR_FORCE=scalar|avx2|avx512` 可强制路径。
- 异址路径用非临时 store（`_mm512_stream_si512`），刮头对齐后写主循环。
- 语义边界：`k &= 31`；`k=0/32` 原地路径完全不碰内存；尾部标量逐值收尾。
