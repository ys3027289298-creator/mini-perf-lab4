# mini-perf-lab4

位运算与编码，二十个慢实现 + ctypes 绑定 + 基线。

```
make test
make bench
```

## FNV-1a 并行校验（perf4_fnv）

`p4_fnv1a_fast`：结果与逐字节 `p4_fnv1a` 完全一致的多线程实现。
依据是 FNV-1a 的分块转移可以写成仿射形式
`T_B(s) = s·P^n + C_B[s & 0xFF]`（非线性只经过状态低字节），
于是每块用 AVX-512 同时跑 256 条车道求出表 `C_B`，再顺序合并。
无 AVX-512 时退回标量。空输入返回偏移基值 2166136261。

```
make test        # 含 tests/test_fnv.c 正确性对照
make bench-fnv   # 1.6MB / 160MB 性能 + 堆占用 + 端到端校验演示
```

`python/fnv_service.py`：读文件（mmap，堆占用不随长度增长）→ 算哈希 →
跟 sqlite 里的校验记录比对 → 导出 CSV 报告。

```
python3 python/fnv_service.py register DB FILE...   # 写入校验记录
python3 python/fnv_service.py verify   DB FILE...   # 比对（exit code 反映结果）
python3 python/fnv_service.py report   DB FILE... -o report.csv
python3 python/fnv_service.py serve    DB --port 8000   # GET /verify?path=...
```
