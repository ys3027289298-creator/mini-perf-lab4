# mini-perf-lab4

位运算与编码，二十个慢实现 + ctypes 绑定 + 基线。

```
make test      # 原有冒烟 + bswap32 C 断言测试 + Python 绑定/往返测试
make bench     # 原基线 + bswap32 C/Python 性能基准（带 3ns / 3ms / 30× 门槛）
make verify    # 一键验收，完整日志落 artifacts/bswap_verification.log
```

## 32 位字节序快路径（bswap32）

题目场景：逐个翻转 32 位数的字节序，旧的逐条调用约 **90 ns/值**；批处理
100 万个整体约 **86 ms**。验收要求：100 万个 ≤ **3 ms**、单值 ≤ **3 ns**、
比现状快 **30 倍**、调两次回到原值、`0` 与 `0xFFFFFFFF` 翻转后对得上。

### 瓶颈判断

- C 里的四路掩码写法在 `-O2` 下本就会被 gcc 识别成一条 `bswap`；真正的
  90 ns 花在“每个值一次 Python ↔ ctypes 封送 + Python 循环”上。
- Python 空循环一轮就约 40 ns，任何逐值 Python/ctypes 方案都不可能达到
  单值 3 ns 或百万 3 ms。**正确做法是把整段缓冲区放进一次原生调用**，
  循环下沉到 C，并用硬件字节反转指令 / SIMD。

### 实现（`src/perf4.c`、`include/perf4.h`、`python/perf4.py`）

1. `p4_bswap32_kernel()`（头文件 `static inline`）走 `__builtin_bswap32`，
   x86-64 编译为单条 `bswap`，依赖链延迟约 1 拍；导出 ABI 函数
   `p4_bswap32()` 供 ctypes/外部调用，紧循环实测约 1.2 ns/次（门槛 3 ns）。
2. 批量接口一次处理整段：
   - `p4_bswap32_array(uint32_t *p, size_t n)`：运行时检测 SSSE3，
     用 `pshufb` 每轮翻转 16 字节；无 SSSE3 时走 4 路展开的标量 `bswap`
     （`p4_bswap32_array_scalar` 始终走标量）。
   - `p4_bswap32_bytes_inplace(buf, len)` / `p4_bswap32_bytes_copy(in,len,out)`
     面向文件读入的字节缓冲，长度须为 4 的倍数，返回码区分空指针/长度错误。
   - 标量路径用 `memcpy` 取词/写回，天然对齐安全。
3. Python 绑定只做**一次**调用：
   - `perf4.bswap32_bytes(data)`：`bytes/bytearray/memoryview/array` → 新 `bytes`；
   - `perf4.bswap32_inplace(buf)`：原地操作 `bytearray`、可写 `memoryview`、
     `array('I')`（通过 ctypes buffer 共享内存，无逐值封送、无拷贝）；
   - `perf4.bswap32(x)` 保留单值 ABI 调用；`perf4.bswap32_slow_py(x)` 是
     纯 Python 参考/慢基线。
4. 链路契合：文件读入的原始字流经批量翻转后，字节布局就是大端/网络序，
   **转换与序列化合一**，可直接发给服务端；基准里用 `perf4.crc32` 模拟
   回执校验阶段并单独计时。

### 正确性证据

- `tests/test_bswap_c.c`：边界 `0`/`0xFFFFFFFF`、7 组固定向量、20 万随机值
  对拍独立参考、256 种字节模式、百万批量逐字对拍 + 两次复原、字节拷贝/
  原地 API 与错误码。
- `tests/test_bswap_py.py`（`python3 -I` 可跑）：ctypes 单值、两万随机
  对拍、百万 `bytearray` 与标准库 `array.byteswap()` 逐字节一致、
  `memoryview`/`array('I')` 路径、奇数长度/错误类型、临时文件
  “读文件 → 转换 → `struct.pack('>I')` 核对大端线序 → 再翻回原文件”。
- 代数性质：bswap 是对合（`bswap(bswap(x)) == x`）；`0` 与全 `1` 不动。

### 基准怎么读

`make bench-bswap` 输出稳定的验收行，例如（本机 AMD Ryzen 7 9700X）：

```
BSWAP_C_ABI_CALL_NS=1.2   limit=3.0 PASS
BSWAP_C_BATCH_SCALAR_1M_MS=0.44   limit=3.0 PASS
BSWAP_C_BATCH_SIMD_1M_MS=0.09     limit=3.0 PASS
BSWAP_PY_CTYPES_BATCH_1M_MS=~200  （逐条架构，对照现状 86ms 量级）
BSWAP_PY_BULK_INPLACE_1M_MS=0.1~0.5  limit=3.0 PASS
BSWAP_PY_GATE_SPEEDUP_30X=PASS
BSWAP_C_RESULT=PASS / BSWAP_PY_RESULT=PASS
```

多轮取最小值，避免并行任务抢占造成的抖动；机器可读结果在
`artifacts/bswap_results.json`，完整日志在 `artifacts/bswap_verification.log`。
