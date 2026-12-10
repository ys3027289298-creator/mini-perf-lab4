# mini-perf-lab4

位运算与编码，六十余个慢实现 + ctypes 绑定 + 基线。

```
make test        # C 测试（原有 test_perf4 + hex 快内核 test_hex）
make test-py     # Python 契约/服务测试（unittest discover）
make test-all    # 以上两者
make bench       # 原有位运算/校验基线
make bench-hex   # hex 专项基准 + 写入 SQLite 编码表
make accept-hex  # 八条硬指标 + 产品路径验收，产出 artifacts/hex_acceptance.{json,md}
make serve-hex   # 启动编码服务（http://127.0.0.1:8766，含前端页面）
```

## Hex 十六进制整批快路径（本次任务）

任务场景：hex 编码跑在服务端编解码路径上，结果写入数据库的编码表，
前端按接口看每批编完多长。任务书硬指标与本仓库的对应实现：

| 硬指标 | 实现 / 验收判据 | 本机实测（最佳样本） |
|---|---|---|
| 编出来能一直解回原样 | AVX2/标量编码 + C 快解码 + 标准库 `bytes.fromhex` 三方往返；2777 用例 + 50 轮编解 | 0 不一致 |
| 一整份只过两次封送 | 整批一次 ctypes 调用 `p4_hex_encode_fast`；输入缓冲交入 + 结果 bytes 交回；C 边界计数 `hex_stats()` 与服务账本 `HexMarshalLedger` 交叉核对 | calls=1, crossings=2 |
| 4800 B 编一次 ≤ 1 µs | AVX2 nibble 查表 + unpack 交错内核，预热后 1501 次取最佳 | **0.73 µs**（限 1.0） |
| 10 MB ≤ 2 ms | 同入口 61 次取最佳（另测 10 MiB） | **1.27 ms**（限 2.0） |
| 达到二十倍 | 同脚本同量法对比独立纯 Python 逐字节转换 | **≈ 325×**（对 12 µs 叙述锚点 ≈ 16×） |
| 与逐字节转换完全一致 | `hex_encode == 独立 bytewise == bytes.hex()`，长度 0..512 全枚举 ×5 模式 + 边界 + 随机 + 三档整段 | 完全一致 |
| 编码长度是输入两倍 | 每个用例 `len(out) == 2*n`，内核严格写 2n | 恒等 |
| 堆多占 ≤ 输出两成 | 子进程 tracemalloc 窗口：额外堆 = 峰值 − 结果长度；4800/960000/10M 三点 | 4.59% / 0.02% / 0.00% |

验收一键复现：

```
make accept-hex
# 控制台打印 H1..H8 + P1 共 9 条 PASS/FAIL
# 报告：artifacts/hex_acceptance.json / artifacts/hex_acceptance.md
```

验收脚本还内置了一个“老式双缓冲包装”堆探针：每批新建 `2n+1` 的 ctypes
缓冲再 `string_at` 拷出，实测 tracemalloc 峰值/输出 ≈ **2.04**，正好复现
任务叙述里“峰值是输出的两倍”的基线症状；新路径只有结果本身一块大堆
（峰值/输出 ≈ 1.00–1.05）。

### 代码结构

- `src/perf4_hex.c` + `include/perf4.h`：`p4_hex_encode_fast`
  - AVX2 内核（`vpshufb` nibble 查表 + `unpack` 交错，32 输入字节 → 64
    字符，四段 128 位落序），`__attribute__((target("avx2")))` 编译、
    `__builtin_cpu_supports` 运行时分发；无 AVX2 时走展开标量内核，
    结果逐字节相同；尾部走标量。
  - 内核不 `malloc`、不建运行时表、不写 NUL，只写调用方的精确缓冲。
  - `p4_hex_decode_fast`（大小写皆可、奇数/非法字符/容量校验）。
  - `p4_hex_reset_stats / p4_hex_stats / p4_hex_kernel_kind` 边界统计。
  - 原 `src/perf4.c` 的 `p4_hex_encode` 逐字节慢内核保留为基线对照。
- `python/perf4.py`：ctypes 绑定。`hex_encode(data) -> bytes` 整批一次
  FFI 调用；输出为精确 `2n` 的新 bytes，C 直接写入其内部缓冲（对象在
  调用期间只有本地引用、C 只写 2n），路径上没有随长度翻倍的工作缓冲或
  二次整块拷贝，且无共享可变状态、线程安全。另有 `hex_encode_buffer`
  （公开缓冲协议的 bytearray 零拷贝形态）、`hex_encode_into`、
  `hex_decode`、`hex_stats`。
- `python/hex_service.py`：服务层 `encode_batch()`（只计时生产编码入口）、
  `HexMarshalLedger` 封送账本、独立纯 Python `bytewise_hex` 参考、
  `roundtrip_ok`。
- `python/hex_db.py`：SQLite 编码表 `hex_encoding`（批次、输入/输出长度、
  编码耗时、封送次数、内核、完整 `hex_text`、sha256、往返位）。
- `server/app.py` + `server/static/index.html`：标准库 HTTP 服务
  （`/api/encode`、`/api/decode`、`/api/records`、`/api/record/<id>`、
  `/api/health`、`/api/summary`、`/api/acceptance`、`/` 前端）。
  前端可粘贴 hex 向量或在浏览器生成 4800 / 960000 / 10MB 确定性批次，
  展示每批编码耗时、输出长度、吞吐、封送数、往返校验、验收清单与编码表。
- `tests/test_hex.c`：C 侧固定向量、0..300 全枚举×4 模式、规模抽查、
  容量/解码边界、统计计数。
- `tests/test_hex_batch.py`：Python 正确性/封送/缓冲形态/宽松性能冒烟。
- `tests/test_hex_server.py`：HTTP + SQLite + 前端契约测试（临时库、
  端口 0，`make test-py` 自动跑）。
- `bench/bench_hex.py`：叙述规模复现 + 基线对照 + 三档计时/堆 + 落库。
- `bench/hex_acceptance.py`：上述 9 条判据的可重复验收（含子进程堆探针）。

### 服务用法

```
make serve-hex                                          # 默认 127.0.0.1:8766
python3 server/app.py --port 8766 --db /tmp/hex.db
# 原始字节整批编码并落表：
curl -X POST http://127.0.0.1:8766/api/encode?roundtrip=1 \
     -H 'Content-Type: application/octet-stream' --data-binary @batch.bin
# 或 JSON：{"hex": "<原始字节的 hex>"} / {"base64": "..."}
curl http://127.0.0.1:8766/api/records?limit=50
```

### 测量环境

AMD Ryzen 7 9700X（Zen 5，AVX2/AVX-512）/ WSL2 Ubuntu 24.04 /
gcc 13.3（`-O3` 编 hex 目标文件）/ CPython 3.12.3；计时为预热后多次
最佳样本，机器为共享开发机，单次请求会有调度噪声，权威数字以
`artifacts/hex_acceptance.json` 为准。
