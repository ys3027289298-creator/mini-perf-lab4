# mini-perf-lab4

位运算与编码，二十个慢实现 + ctypes 绑定 + 基线。

```
make test
make bench
```

## Base32 快路径

`p4_base32_encode`：RFC 4648 带填充，AVX2 主循环（20 字节 -> 32 字符）
+ 标量回退，运行时探测，`-DP4_NO_AVX2` 可强制标量。
Python 侧 `perf4.base32_encode` 优先走 C 扩展 `perf4ext`（`make ext`，
bench 自动构建），没有扩展时回退 ctypes；两种路径输出都只分配一次、
零拷贝。`make bench` 末尾对照系统 `base64.b32encode` 验收：
正确性、字母表、填充、速度（3200 B / 10 MB / 提速倍数）与峰值内存。
