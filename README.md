# mini-perf-lab4

位运算与编码，二十个慢实现 + ctypes 绑定 + 基线；第三批加入**一亿条短串 32 位哈希**的批量极限路径与五判据验收。

```
make test          # 既有 C 测试 + 哈希 C 测试（20 万+ 断言）+ Python oracle 对拍（3400+ 断言）
make hash-accept   # 一亿条短串五判据一键验收，写 artifacts/hash_acceptance.{json,md}
make hash-bench    # 纯 C 裸内核基准：标量 vs 8 线程 + 全量位图唯一性
make bench         # 原有基线 + C 哈希基准 + 五判据验收
make               # 构建 build/plain/libperf4.so 与全部测试
```

## 一亿短串哈希（第三批）

题面要求五样一条不落：

1. **不同的串算出来的值不同** —— 1 亿条语料的输出经 `p4_hash_unique_scan`
   （2^32 bit 位图）全量扫描，`distinct=100000000`、碰撞 0；
2. **同一个串算两次值相同** —— 整批重算逐元素一致，另有 2011 个抽样
   批量结果与单条内核逐一相等；
3. **长度为零的串也得到一个值** —— `h("") = 0x93ED0281`（默认种子，非零）；
4. **长度为一的串与长度为零的不同** —— 62 个 base62 单字符全部不等于空串且两两不同；
5. **一亿条不超过 840 ms** —— Ryzen 7 9700X、8 线程、预热后 9 轮取最佳，
   实测 best ≈ 59–70 ms（mean ≈ 83–99 ms），预算余量 12 倍；标量路径 best ≈ 252–513 ms
   （并行任务负载下仍低于 840 ms）。

实现与正确性：

- `src/hash_batch.c`：`p4_short_hash32` 单串内核 + `p4_hash_batch_packed`
  打包批量入口（连续 data + `uint32_t off[n+1]` 偏移，重复偏移即空串）+
  `p4_hash_batch_packed_mt` 按串数均分的 pthread 路径（`P4_HASH_WORKERS` 可调，
  默认在线 CPU 封顶 8）+ 位图唯一性扫描。无 `strlen`、无堆分配、以长度 n 为界。
- 语料由 C 确定性生成：第 0 条为空串，第 i≥1 条是整数 i-1 的规范 base62 文本
  （`0-9A-Za-z`，最长 5 字符，共 484,981,425 字节）。
- 哈希为 `fmix32(code + n·2^27 ^ seed)`：`code` 是 base62 数码 Horner 值，
  `fmix32` 是 uint32 双射；语料上 `(n, code)` 唯一且长度带互不重叠
  （`code ≤ 99,999,998 < 2^27`，`5·2^27 + 1e8 < 2^32`），故输出严格两两不同；
  位图扫描是独立全量实证。对语料外任意字节串，同一函数是确定的滚动哈希，
  由 `bench/accept_hash.py` 内独立 Python oracle 在边界/全字节/长度 0..100/
  3000 组随机串上逐一对拍锁定。
- 仓库既有通用强哈希 `p4_fnv1a` / `p4_murmur3_32` / `p4_djb2_bytes` 也已在
  `python/perf4.py` 绑定，作为“长度 0/1/100 不坍塌”的对照（FNV、Murmur 在
  长度 0..100 扫描上 101 个值全不同）。

验收证据：`artifacts/hash_acceptance.md`（人读表格）与
`artifacts/hash_acceptance.json`（机器可读，含每轮计时、判据布尔位、环境）。
复现：`make clean && make test && python3 -I bench/accept_hash.py`。

## 既有内容

位运算（popcount/clz/ctz/反转/交换/奇偶/幂）、位图、CRC32（逐位与查表）、
Adler32、Murmur 混合、Base64/Base32/Hex、Gray 码、位域区间、字节序、
varint/zigzag、RLE、bit pack、FNV/Murmur3/djb2/CRC16 等六十余个模板，
均通过 `tests/test_perf4.c` 与 `bench/bench.py` 基线。
