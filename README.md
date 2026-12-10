# mini-perf-lab4

位运算与编码，二十个慢实现 + ctypes 绑定 + 基线。

```
make test     # C 单元测试（含批量 varint、边界、损坏流）
make pytest   # Python 验收测试（七条验收，python -I 隔离运行）
make bench    # 基线 + 慢路径/批量对照，字节数落 SQLite 基准表
make check    # test + pytest
```

## 批量 varint：消除逐条封送

原问题：Python 侧一次传一个整数进 C，100 万个整数 = 100 万次 ctypes 封送，
编码约 1 秒（含解码约 3 秒）。

修法：C 层提供整批编解码，整批整数放进一块连续缓冲，一次 FFI 调用进出。

### C 接口（`include/perf4.h`，实现 `src/perf4.c`）

| 函数 | 作用 |
| --- | --- |
| `p4_varint_encode_batch(in, n, out, cap)` | 整批编码，返回字节数，cap 不足返回 0 |
| `p4_varint_decode_batch(in, nb, out, cap, *nout)` | 整批解码，截断/越界/超 uint64 返回 -1 |
| `p4_varint_count(in, nb)` | 数一条流里的值个数（终止字节计数） |

单值 `p4_varint_encode` / `p4_varint_decode` 保留，供边界单测和慢路径对照。

### Python 接口（`python/perf4.py`）

```python
import perf4
stream = perf4.varint_encode_batch(values)          # 一次封送，values 可为 list/array('Q')/字节缓冲
back   = perf4.varint_decode_batch(stream, n=len)   # 再一次封送，零拷贝返回 ctypes uint64 数组
back   = perf4.varint_decode_batch(stream, as_array=True)  # 需要标准 array('Q') 时
n      = perf4.varint_count(stream)                 # 前端按接口看每批编了多少个值
perf4.marshals            # 累计封送次数；reset_marshals() 清零
```

工作缓冲用 libc `malloc`（不清零，避免大块清零开销）并按容量缓存复用，
`atexit` 统一释放，malloc/free 已验证完全配对。

## 验收对照

| # | 验收项 | 落点 |
| --- | --- | --- |
| 1 | 1e6 整数整批往返只过两次封送 | `test_marshal_count_two_for_full_batch`，`perf4.marshals == 2` |
| 2 | 1e6 编码 ≤ 20ms | `test_all_four_sizes`（预热后多次取最佳，实测约 5–9ms） |
| 3 | 解回来与原值完全一致 | 原生字节比对 + 独立纯 Python 参考解码器双重核对 |
| 4 | 每个整数 ≤ 10 字节 | `test_max_ten_bytes_each` 按终止字节切流逐值核对 |
| 5 | 字节流能被同一套接口重复解回 | `test_roundtrip_and_repeatable` 解两次 |
| 6 | 0 与 UINT64_MAX 边界都对 | `test_boundaries_zero_and_max`（0→1 字节，UINT64_MAX→10 字节） |
| 7 | 1万/10万/100万/1000万 四点全达标 | `test_all_four_sizes` 遍历 `SIZES` |

实测（满 64 位随机值，最坏 9.5 字节/值）：

| 规模 | 批量编码 | 批量解码 | 封送 |
| --- | --- | --- | --- |
| 10,000 | ~0.05 ms | ~0.1 ms | 2 |
| 100,000 | ~0.5 ms | ~0.7 ms | 2 |
| 1,000,000 | ~5–9 ms | ~7 ms | 2 |
| 10,000,000 | ~100 ms | ~75 ms | 2 |

慢路径对照（同数据）：1e6 整数逐条编码约 1.05 秒、100 万次封送；批量约 6–18ms、
1 次封送，加速约 60 倍，产出字节数完全一致。

## 基准表

`make bench` 把每个规模点的字节数落进 `build/bench/varint_baseline.sqlite`
表 `varint_batch_baseline`（`n_values, n_bytes, bytes_per, encode_ms,
decode_ms, marshals, measured_at`），每次重跑刷新整表。前端按 `n_values`
查询某一批编了多长：

```sql
SELECT n_values, n_bytes, bytes_per FROM varint_batch_baseline
WHERE n_values = 1000000;
```
