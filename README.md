# mini-perf-lab4

位运算与编码，二十个慢实现 + ctypes 绑定 + 基线。本仓库在原有基础上交付了一条
**快速十六进制解码路径**（AVX2 / SSSE3 / 标量表查找，运行时分发），并把它接到
服务端编解码路径、数据库编码表和前端接口上。

## 快速十六进制解码

| 层 | 文件 | 说明 |
|----|------|------|
| C 内核 | `src/hex_fast.c` | AVX2（32 字符/轮）、SSSE3（16 字符/轮）、标量 256 项查表，`cpuid` 运行时分发 |
| 头文件 | `include/perf4.h` | `p4_hex_decode_fast` / `p4_hex_decode_forced` / `p4_hex_fast_path` / `..._timed` |
| Python 绑定 | `python/perf4.py` | 整批一次封送、零拷贝复用缓冲 `ReuseDecoder` |
| 纯 Python 基线 | `python/baseline.py` | 逐字符基线 + 复现「多占一倍内存」的朴素 ctypes 写法 |
| 验收基准 | `bench/bench_hex.py` | 逐条对照验收线 |
| 服务端 | `server/codec.py` `server/db.py` `server/api.py` | 批处理计时、写编码表、HTTP API |
| 前端 | `server/static/index.html` | 按接口看每批解完多长 |

### 三条 C 路径

- **AVX2**：每轮载入 32 个 ASCII 字符，向量内做三段区间校验（`0-9 A-F a-f`），
  取低 4 位 + 字母掩码加 9 得到半字节，移位合并后用 `vpshufb` + `vpermd` 压缩成
  16 个输出字节。
- **SSSE3**：同样思路，每轮 16 字符产出 8 字节。
- **scalar**：256 项半字节查找表（非法项为 `0xFF`），每轮 4 组展开，无函数调用。
- 向量轮之后不足整段的尾部走标量收尾；分发器经 `cpuid` + `xgetbv` 确认 OS 已启用
  AVX 状态，不会在不支持的机器上执行向量指令。

### 语义（与慢实现 `p4_hex_decode` 一致）

- 奇数个字符 → 失败（返回 -1 / Python 返回 `None`）
- 含任何非十六进制字符 → 失败
- 输出容量不足 → 失败
- 成功 → 返回输出字节数，结果与原始字节逐字节一致

## 用法

```bash
make test          # C 测试：dispatch + scalar + ssse3 + avx2 四条自测
make asan          # 同样四条自测，过 AddressSanitizer + UBSan
make test-py       # Python 单测（绑定、错误语义、封送次数、内存、服务落库）
make bench-hex     # 逐条验收线基准
make serve         # 起 HTTP API（默认 127.0.0.1:8000），浏览器打开看每批耗时
```

```python
from python import perf4

perf4.hex_decode_fast("616263")          # b'abc'，整批一次封送
perf4.hex_decode_fast(b"abc")            # None（奇长）
perf4.hex_decode_fast(b"0g")             # None（非十六进制）
perf4.fast_path()                        # 'avx2' / 'ssse3' / 'scalar'

dec = perf4.ReuseDecoder()               # 服务端：输出缓冲跨批复用
view, n = dec.decode(b"616263")          # 额外内存 <= 输出的 10%
```

## 验收线（`make bench-hex`，AMD Ryzen 9700X，命中 AVX2）

| 验收线 | 结果（典型） |
|--------|--------------|
| 9600 字符（4800 字节输出）解一次 | ~1.4 µs（任务描述 10µs 量级，实测更快） |
| 解一次固定开销 ≤ 1µs | ~0.7 µs |
| 输入 ×200，耗时近线性（非平方） | 大规模点时间倍数 ≈ 规模倍数；内核计时 ~200× |
| 十兆输入（10MB 字符）≤ 2ms | ~1.0ms，约 10 GB/s 输入吞吐 |
| 相对纯 Python 基线快 ≥ 20 倍 | 数千倍（慢 C 绑定再快约 7–11 倍） |
| 整批封送 ≤ 2 次 | 实测 1 次 ctypes 外呼 |
| 额外内存 ≤ 输出的 10% | 复用缓冲路径 ~0.4% |
| 结果与原始字节逐字节一致 | 随机往返 + 三路径对拍通过 |
| 奇长 / 非十六进制字符 | 均返回失败 |

> 关于内存：每次返回独立 `bytes` 的写法（含最初采样的朴素 ctypes 写法）会让
> ctypes 输出数组与返回对象两块同尺寸缓冲并存，峰值多占约一倍输出。服务端改用
> `ReuseDecoder` 跨批复用同一块输出缓冲后，新增存活分配降到输出的 1% 以内。

## HTTP API

```
POST /api/decode     {"data": "<hex>"}        -> 单批解码结果（含 elapsed_us）
GET  /api/batches                                最近批次，每批的规模/耗时/状态
GET  /api/stats                                 批次数、累计规模、平均耗时
GET  /                                           前端页面
```

每批结果写入 SQLite 编码表 `hex_batches`（默认 `build/hex.db`），字段含
`n_chars / n_bytes / elapsed_us / path / status / sha256 / error`。
