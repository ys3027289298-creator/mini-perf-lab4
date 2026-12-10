# mini-perf-lab4 · 字节序翻转（bswap32）序列化批量验收

位运算与编码实验室：仓库原有六十余个慢实现 + ctypes 绑定 + 基线。
本分支围绕任务书的**字节序翻转（32 位 bswap）**做了一条完整的
「C/SIMD 批量内核 → ctypes 整批两次封送 → SQLite 序列化表 → 服务端接口 →
前端逐值核对」链路，所有判定条件都有可复跑的自动化证据。

```bash
make test        # 原有冒烟 + bswap C 40 万+ 断言 + Python 4.2 万项契约
make test-py     # 再加序列化库/双表测试与 HTTP 接口/前端测试（17 个 unittest）
make bench       # 原 bench.py 基线 + bswap C 门槛基准
make bench-bswap # C 门槛基准 + 九组判据权威验收（写 artifacts 报告与库表）
make verify      # 一键全量：clean 重建 → 全部测试 → 基准 → 验收，日志落 artifacts/
python3 server/app.py            # 前端 + API，默认 127.0.0.1:18766
```

## 任务判据与结果（本机 AMD Ryzen 7 9700X / Ubuntu 24.04 WSL / GCC 13.3 / Python 3.12）

任务书给定现状：最内层一次翻转约 **88 ns**，翻一百万个就是**一百万次封送**。
判定条件与本次实测（多轮取最佳，机器有并发负载，数值会随负载波动，门槛余量极大；
权威数字以 `artifacts/bswap_acceptance.json` 为准）：

| 判据 | 门槛 | 实测 | 证据 |
|---|---|---|---|
| 100 万整批封送次数 | 只过 **2 次**（1 进 1 出） | 钩子统计 `{in:1, out:1, c:1}`；旧逐条路径计数恰为 `1,000,000` | `bench/bswap_acceptance.py` G1/G1b、`tests/test_bswap_py.py` |
| 翻 100 万个时延 | ≤ **3 ms** | 端到端 best ≈ **0.06–0.08 ms**（余量 35–50×） | G2、`artifacts/bswap_results.json` |
| 单个翻转 | ≤ **3 ns** | 导出 ABI 紧循环 ≈ **0.85–1.2 ns/次**；内联内核 ≈ 0.2 ns；`bswap` 依赖链 0.7–0.8 周期 | `bench/bswap_bench.c` G3 |
| 提速 | ≥ **30×** | 对本机实测逐条 ctypes 旧路径（≈300 ns/次）约 **3.6k–5.4k×**；对 88 ns 场景锚点约 **1.0k–1.5k×** | G4 |
| 与逐字节搬移一致 | 完全一致、0 差异 | 四档（1万/10万/100万/1000万）全量 `memcmp`/字节比对，且与 `array.byteswap` 一致 | G5、C/Python 测试 |
| 翻两次回原值；0 与全一 | 对得上 | 四档整缓冲双翻复原；`0x0→0x0`、`0xFFFFFFFF→0xFFFFFFFF` 每档注入核验；**4×256 字节位置矩阵**全过 | G6、`tests/test_bswap_c.c`、`tests/test_bswap_py.py` |
| 规模放大 | 1 万→1000 万逐档达标 | 四档每值 0.06–0.48 ns（均 ≪ 3 ns）；1000 万端到端 best ≈ 3–5 ms（预算 30 ms） | G7 |
| 峰值占用为零 | 不随长度增长 | 子进程 tracemalloc 调用窗口峰值恒为 **0.234 KB**，`mallinfo2` 堆块增量三点均 **0 B**，极差 0；C 内核零 malloc | G8 |
| 服务端序列化路径 + 库表 + 前端 | 端到端可用 | `server/app.py` + `server/static/index.html`；主库 `serialization`/`serialization_value` 与库侧 `serialization` 双表落库；11 个 HTTP 测试 + 19 项真实浏览器式 JS 逻辑检查通过 | G9、`tests/test_server.py`、`artifacts/server_smoke.log` |

最新一次一键验收结论：`BSWAP_VERIFY_ALL_PASS` / `BSWAP_ACCEPT_ALL_PASS`，
完整日志 `artifacts/bswap_verification.log`，人类可读报告
`artifacts/bswap_acceptance.md`。

## 瓶颈判断与实现

88 ns 量级的“一次”不在翻转内核：C 里的四路掩码在 `-O2` 下本就会被 GCC
识别成一条 `bswap`（实测内联内核 ~0.2 ns、ABI 紧循环 ~1 ns）。真正的成本是
**每个值一次 Python ↔ ctypes 封送 + Python 循环**（本机逐条 ctypes 约
200–320 ns/次，纯 Python 掩码约 200–530 ns/次，随负载变化）。逐值方案在
Python 层不可能达到单值 3 ns / 百万 3 ms。

做法是把整段缓冲区下沉到**一次原生调用**：

1. **C 内核（`src/perf4.c`、`include/perf4.h`）**
   - `p4_bswap32_kernel()` 头文件 `static inline` 走 `__builtin_bswap32`，
     x86-64 生成单条 `bswap`；导出 ABI `p4_bswap32()` 供 ctypes。
   - `p4_bswap32_batch_words(in,n,out)` / `p4_bswap32_bytes_copy(in,len,out)`
     做**融合拷贝翻转**：一遍读、一遍写，每个 4 字节组按 `[3,2,1,0]` 搬移。
   - x86 运行时分派 **SSSE3 `pshufb`**（一条指令翻 16 字节，`target("ssse3")`
     保证指令落地，`__builtin_cpu_supports` 缓存探测）；无 SSSE3 时回退
     `memcpy` 取词 + `bswap` 的展开标量路径（对齐安全、可移植）。
   - 另有原地 `p4_bswap32_array` / `p4_bswap32_bytes_inplace` 与错误码
     （空指针 `-1`、长度非 4 倍数 `-2`）。热路径无堆分配。
   - 仓库原有的序列化例程 `p4_to_le32/p4_to_be32/p4_from_le32/p4_from_be32`
     保留并在 Python 侧绑定为 `to_le32/...`（本实现中语义同为 32 位字节反转）。

2. **ctypes 绑定与两次封送契约（`python/perf4.py`）**
   - `bswap_batch(values, out=None)` 是验收主入口：`_marshal_in` 把
     list/tuple（负数 `& 0xFFFFFFFF` 取补码）、`array('I')`（零拷贝复用）、
     bytes-like（按小端 uint32 线格式解包）统一成一块连续 `uint32` 缓冲；
     `_marshal_out` 交接等长输出缓冲；中间只有一次
     `p4_bswap32_batch_words` 调用。
   - `_marshal_in / _marshal_out / _batch_call` 都是模块级名字，验收与测试
     monkeypatch 它们计数，核实整批恰好 `{in:1, out:1, c:1}`。
   - 线格式便利接口：`bswap32_bytes`（返回新 bytes）、`bswap32_inplace`
     （bytearray / 可写 memoryview / array('I')）、`bswap32_copy_into`
     （复用输出缓冲）、`bswap32(x)` 单值、`bswap32_slow_py(x)` 纯 Python 参考、
     `hex_decode`。

3. **三套独立正确性口径（`python/bswap_ref.py`）**
   - `bytewise_move_flip`：任务书点名的**逐字节搬移**，只用字节赋值；
   - `mask_bswap32`：四路掩码整数参考（同 C 既有 `p4_to_le32` 表达式）；
   - `array_byteswap`：标准库 `array.byteswap`（C 级第三方口径）。
   - 数据生成（确定性 xorshift + 边界注入）、阈值常量、字节位置明细表也在此。

## 服务端序列化路径与两张「序列化表」

`server/app.py` 仅用标准库 `http.server`（HTTP/1.1、线程模型）：

- `GET /`：`server/static/index.html` 单文件中文控制台（无外部依赖）——
  判据卡片、四档规模柱状图（3 ns 门槛线 + hover 提示 + 表格兜底）、
  逐值翻转表（四个字节按原位置着色，可直观核对字节去向）、
  hex 线序翻转与 raw 下载、最近批次表与点击查看每值留痕、双翻复验按钮。
- `POST /api/serialization/flip`：JSON `{"values":[...]}` 或
  `{"n":..,"pattern":"mixed|zero|ones|alt|boundary|negative"}`；
  整批翻转 + 全量逐字节校验 + 计时，逐值写表。
- `POST /api/serialization/wire?enc=le32|hex&format=json|raw`：
  面向打包字节的序列化线序翻转（LE ⇄ BE），raw 模式直接回字节流并带
  `X-Bswap-N/X-Correct/X-Kernel` 响应头。
- `GET /api/health|summary|batches|values`：内核、阈值、封送账本、
  四档验收点、批次与逐值记录。

持久化（`python/serialization_db.py` + `python/serialization_service.py`）：

- **数据库的序列化表**：`data/serialization.db`（可用 `P4_SERIALIZATION_DB`
  覆盖）中表 `serialization`（每批汇总：规模/耗时/ns每值/封送数/提速/判定/
  JSON 明细）与 `serialization_value`（每个值的 `in_hex/out_hex`、
  `in_le_hex/moved_hex` 字节位置）。验收脚本、服务端、前端共用。
- **库的序列化表**：库服务层每次整批调用另写 `data/lib_serialization.db`
  的表 `serialization`（可用 `P4_LIB_LEDGER_DB` 覆盖），并在进程内
  `MarshalLedger` 累计 C 调用与封送次数（`/api/health` 可见）。
- 测试全部使用 `tempfile` 临时库 + 随机端口，不污染真实库。

## 测试与验收怎么读

- `tests/test_bswap_c.c`：固定向量、**4×256 字节位置全矩阵**、20 万随机
  标量对拍、四档规模全量对逐字节参考与掩码参考、双翻复原、错误码、
  单值 ABI 计时；输出 `TEST_BSWAP_C checks=402097 failures=0 -> PASS`。
- `bench/bswap_bench.c`：C 侧门槛基准，输出稳定 `BSWAP_C_*` 标记，
  任一硬门槛失败退出码非 0。
- `tests/test_bswap_py.py`：42,103 项检查，含两次封送钩子计数、百万全量
  三 oracle 一致、各缓冲路径、错误类型、文件→大端线序→翻回链路。
- `tests/test_serialization.py`：两张表命名/写入/查询、服务层双落库与账本、
  wire 字面口令、奇数长度拒绝（6 个 unittest）。
- `tests/test_server.py`：随机端口起服务 + 临时库，11 个用例覆盖健康检查、
  页面、JSON 逐值（边界/负数）、生成批次、LE/hex/raw 线格式、逐值接口、
  落库来源、400/404。
- `bench/bswap_acceptance.py`：九组判据（G1–G9）的唯一权威入口，
  子进程堆探针、解析 C 基准、四档计时与全量正确性、旧基线复现与提速、
  落库与服务导入，写 `artifacts/bswap_acceptance.{json,md}` 与
  `artifacts/bswap_results.json`，全过退出 0。
- `bench/verify_bswap.sh`：评估方一键复跑入口，完整日志
  `artifacts/bswap_verification.log`，末尾 `BSWAP_VERIFY_ALL_PASS`。
- `artifacts/server_smoke.log`：对活服务的 curl 全接口转录
  （含 `11223344 → 44332211` raw 字节核对与错误路径）。

## 目录

```
include/perf4.h          原有 60+ 例程声明 + bswap32 批量 ABI/内联内核
src/perf4.c              原有实现 + bswap SSSE3/标量批量内核
python/perf4.py          ctypes 绑定、两次封送 bswap_batch、线格式接口
python/bswap_ref.py      逐字节/掩码/array 三套参考、数据生成、阈值
python/serialization_db.py      SQLite serialization / serialization_value
python/serialization_service.py 库服务层、封送账本、库侧 serialization 表
bench/bswap_bench.c      C 3ns/3ms 门槛基准
bench/bswap_acceptance.py 九组判据权威验收 + JSON/MD 报告
bench/bswap_report.py    序列化表 CLI/接口取数
bench/verify_bswap.sh    一键全量验收
tests/test_bswap_c.c     C 40 万+ 断言
tests/test_bswap_py.py   Python 4.2 万项契约
tests/test_serialization.py  双表/服务/账本测试
tests/test_server.py     HTTP 接口与前端契约测试
server/app.py            标准库序列化服务
server/static/index.html 无依赖中文前端控制台
artifacts/               验收报告、结果 JSON、验证/冒烟日志（运行产物）
data/                    运行期 SQLite 库（gitignore）
build/plain/             构建产物（gitignore）
```
