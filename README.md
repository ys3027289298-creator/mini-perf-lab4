# mini-perf-lab4

位运算与编码，六十余个慢实现 + ctypes 绑定 + 基线。

## CRC32 校验值任务（八条判据）

慢的逐位实现是 `p4_crc32_slow`（每字节 8 次位迭代、含分支）；
线上路径是 `p4_crc32`：编译期 256 项常量查找表，与逐位实现
（以及 `zlib.crc32`）结果完全一致，空输入为 0，C 内核零堆分配。

Python 侧：

- `python/perf4.py` —— ctypes 绑定。`perf4.crc32(bytes)` 对整段
  数据只发一次调用、bytes 缓冲零拷贝，1 MiB 整批只有
  “输入交入 + 结果交回”两次封送；`perf4.crc32_blocks(data, bs)`
  一次调用返回每块的值；`crc32_stats()` 读 C 边界计数。
- `python/checksum_service.py` / `python/checksum.py` —— 服务层、
  封送账本、独立逐位参考。
- `python/checksum_db.py` —— SQLite 校验表（`checksum_record` /
  `checksum_block`）。
- `server/app.py` + `server/static/index.html` —— 编解码路径上的
  HTTP 接口与前端：`POST /api/checksum`、`POST /api/blocks`、
  `GET /api/blocks`、`GET /api/summary`、`GET /`。

```
make test        # C 冒烟测试（含 crc32 快/慢一致性）
make test-py     # Python 契约 + 服务端测试
make bench       # 既有 64KB 基线对比
make accept      # 八条判据验收：1/10/100 MiB 计时、封送计数、堆探针，
                 # 写 artifacts/checksum_acceptance.{json,md}
make serve       # 启动校验服务（默认 127.0.0.1:8765）
```

验收时限（线性预算 15 ms/MiB）：1 MiB ≤ 15 ms、10 MiB ≤ 150 ms、
100 MiB ≤ 1.5 s；长度 0 与长度 7 为显式边界用例。
