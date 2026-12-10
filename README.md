# mini-perf-lab4

位运算与编码实验仓库：二十余个“慢实现” + C 批量热路径 + ctypes / CPython 绑定 + 基线与验收基准。

```
make test      # C 断言测试 + Python unittest（含归档往返/模糊/错误路径）
make bench     # 原有 lab 基准 + 流水表 varint 验收基准（产出 artifacts/varint-bench.json）
```

## 流水表批量变长整数编码（第三批，本任务）

数据库流水表的整数要编成变长字节落盘归档：现状是纯 Python 逐值循环、
每字节分配一个 `bytes` 小块再拼大列表，**100 万整数约 3.2 秒**，堆峰值
约为输入的十几倍，规模从 1 万涨到 1000 万耗时线性放大上千倍。

本仓库新增一条“C 批量核心 + 扩展/ctypes 绑定 + 分块归档”的管线：

| 层 | 文件 | 作用 |
|---|---|---|
| C 批量编解码核心 | `src/varint_batch.c`，声明在 `include/perf4.h` | 一次调用编/解整段 `uint64`；LEB128 线格式与单值 `p4_varint_encode` 完全一致；zigzag 批量；严格校验 |
| CPython 扩展 | `src/py_varint.c` → `build/plain/pvarint.<suffix>.so` | `list/tuple[int]` 在一次 C 遍历里完成 `PyLong→u64` 转换 + 编码，消除 Python 层转换开销 |
| ctypes 绑定 | `python/perf4.py` | 批量接口与单值/zigzag 绑定（`make` 构建 `libperf4.so`） |
| 高层 API | `python/varint.py` | `encode(values)` / `decode(buf)`：扩展优先，`array/numpy/memoryview` 零拷贝 ctypes 兜底 |
| 慢基线 | `python/legacy_varint.py` | 复刻现状实现（小块列表 join / 反复拼接 / 普通 bytearray） |
| 归档与报表 | `python/archive.py` | PV4A 分块容器、索引、`pread` 按需读、CRC、压缩比报表与 CLI |
| 验收基准 | `bench/varint_bench.py` | 阈值判定 + 逐次耗时 + 内存峰值 + 归档 E2E，写 `artifacts/varint-bench.json` |
| 测试 | `tests/test_varint_batch.c`、`tests/test_varint.py` | 边界/110 万次模糊/错误路径/zigzag/归档区间读 |

### 线格式与硬性条款

- 无符号 LEB128：低 7 位在前，每字节最高位为续位；
- **`0` 编成单字节 `0x00`**；
- **每个 `uint64` 最多 10 字节**（`UINT64_MAX` → `FF FF FF FF FF FF FF FF FF 01`）；
- 批量输出与单值 `p4_varint_encode` 逐字节相同，同一套 C/Python 解码器可来回解；
- `signed=True` 走 zigzag+LEB128，覆盖 `int64`（含负数金额），同样最多 10 字节。

### 用法

```python
import sys; sys.path.insert(0, "python")
import varint

blob = varint.encode([0, 1, 127, 128, 2**64 - 1])   # list 走 pvarint 扩展
vals = varint.decode(blob)                           # array('Q')，无逐值对象
assert vals.tolist() == [0, 1, 127, 128, 2**64 - 1]

# 连续缓冲（array / numpy uint64 / memoryview）走 ctypes 零拷贝
import array
blob = varint.encode(array.array("Q", range(10_000_000)))
```

归档（编完写文件，服务端按块按需读）：

```bash
python3 python/archive.py demo --n 10000000 \
    --out artifacts/varint/flow-10m.pv4a \
    --json artifacts/varint/compression-report.json
python3 python/archive.py report artifacts/varint/flow-10m.pv4a
python3 python/archive.py verify artifacts/varint/flow-10m.pv4a
```

```python
from python import archive  # 或 sys.path 加 python/ 后 import archive
with archive.ArchiveReader("artifacts/varint/flow-10m.pv4a") as r:
    block = r.read_block(3, verify_crc=True)   # pread 单个块并校验 CRC
    part  = r.read_range(5_000_000, 10_000)    # 只触碰覆盖区间的块
    print(r.stats()["compression_ratio_vs_u64"])
```

PV4A 布局：64 字节头（magic `PV4A`、版本、总数、块长、codec、索引偏移/长度、
原始/编码字节数）+ 各块 LEB128 流 + 24 字节/项的索引表
（`offset, length, count, crc32`）。默认每 100 万值一块，服务端无需整文件载入。

### 验收指标（本机 Ryzen 7 9700X / gcc 13 / Python 3.12，共享机器有并发负载）

以 `python3 bench/varint_bench.py` 的 best-of 为准（完整数字见
`artifacts/varint-bench.json`）：

| 指标 | 要求 | 实测（list 端到端，best） | 纯 C/array 零拷贝 |
|---|---|---|---|
| 100 万整数编码 | ≤ 20 ms | ≈ 9–12 ms | ≈ 2–3 ms |
| 1000 万整数编码 | ≤ 200 ms | ≈ 120 ms（多次运行 118–150） | ≈ 13–35 ms |
| 相对现状加速 | ≥ 150× | 数百–上千倍（现状基线 1M 约 2.5–15 s，随机器负载） | — |
| 每整数字节上限 | ≤ 10 | 混合流水数据均 ≈ 4.9 B；全 `UINT64_MAX` 严格 10 B | 同 |
| 零 | 1 字节 | `00` | `00` |
| 往返 | 同一套解回 | 1000 万逐值一致 | 同 |

内存（`tracemalloc` 100 万）：现状小块列表峰值约 **584 MB**，新管线约 **15 MB**；
归档按块流式写入，任意时刻只驻留一个块（默认 100 万值 ≈ 8 MB 输入 + ≤10 MB 输出）。

1000 万流水风格数据（自增 ID/秒级时间戳/金额/48 位大 ID，均 4.94 B/值）：
编码载荷约 49.4 MB，相对 uint64 定长压缩比约 **1.62×**（省 ~38%），
归档文件约 49.4 MB（含索引/头）。

> 说明：基准在一台多任务并行的共享 WSL2 机器上运行，数值会随并发负载波动；
> 脚本对大样本取多次最佳并记录每次耗时，硬门槛判定使用最佳值。

## 原 lab 内容

位运算（popcount/clz/ctz/位反转/位域/位矩阵）、校验（CRC32 逐位与查表、
Adler32、FNV、Murmur、DJB2、CRC16）、编码（Base64/Base32/Hex/Gray/
RLE/PackBits/varint）等的慢实现与对照；`bench/bench.py` 为原有基线。
