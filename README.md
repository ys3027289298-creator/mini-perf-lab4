# mini-perf-lab4

位运算与编码，二十个慢实现 + ctypes 绑定 + 基线。

```
make test
make bench
```

## 位图 PEXT 压缩 `p4_bitmap_pext`

把数据位图中、掩码为 1 的那些位按**原有先后顺序**抽出，压紧写入输出低位
（第 k 个被选中的位 → 输出第 k 位），返回掩码为 1 的位数；输出其余位清零，
支持 in-place（`out == data` 或与任一输入重叠时内部自动走安全副本）。

- BMI2 `pext` 硬件快路径 + 运行时 CPU 探测；无 BMI2 时回退到 64K 项字节查表。
- 验收（`tests/test_bitmap_pext.py`）：单位/三位顺序、400 组随机对拍、
  个数守恒、全零为空、全置一等于原来、in-place、非 8/64 倍数尾位。
- 性能（本机）：1 亿位约 5–7 ms（上限 19 ms），2 亿位约 10–14 ms（上限 38 ms）。

Python：`perf4.bitmap_pext(data: bytes, mask: bytes, nbits=None) -> (out_bytes, ones)`。

