# -*- coding: utf-8 -*-
"""流水表整数的变长编码归档：PV4A 容器 + 分块索引 + 服务端按需读 + 压缩比报表。

文件布局（小端）::

    [ 64B 文件头 ][ 块0 LEB128 流 ][ 块1 流 ] ... [ 索引表 ]

文件头 ``<4sHHQQIIIIQQQQ``（恰好 64 字节）：
    magic="PV4A" version=1 header_size=64
    total_count, block_values, block_count, codec, flags
    index_offset, index_bytes, raw_bytes(=8*total), payload_bytes(=各块编码和)

索引每项 ``<QQII``（24 字节）：
    offset(u64 块在文件中的绝对偏移), length(u64 块字节数),
    count(u32 块内值个数), crc32(u32 块载荷 CRC，复用 libperf4)。

分块的意义：服务端不必整文件载入，按索引 ``pread`` 单个块即可解码；
``read_range(start, count)`` 只触碰覆盖目标区间的块。归档是“编完写文件”
的落盘形态，编码热路径本身在 python/varint.py + C 核心。
"""
import argparse
import array
import json
import os
import struct
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import varint  # noqa: E402

MAGIC = b"PV4A"
VERSION = 1
HEADER_FMT = "<4sHHQIIIIQQQQ"
HEADER_SIZE = struct.calcsize(HEADER_FMT)
INDEX_FMT = "<QQII"
INDEX_ENTRY_SIZE = struct.calcsize(INDEX_FMT)

CODEC_ULEB128 = 1   # 无符号 LEB128（默认，非负流水整数）
CODEC_ZIGZAG = 2    # zigzag + LEB128（可含负数金额）

CODEC_NAMES = {CODEC_ULEB128: "uleb128", CODEC_ZIGZAG: "zigzag+uleb128"}


class ArchiveError(ValueError):
    pass


class ArchiveWriter:
    """分块写 PV4A 归档。用法::

        with ArchiveWriter("flow.pv4a", block_values=1_000_000) as w:
            for block in blocks:
                w.add_block(block)
    """

    def __init__(self, path, block_values=1_000_000, codec=CODEC_ULEB128):
        if codec not in CODEC_NAMES:
            raise ArchiveError(f"未知 codec: {codec}")
        if block_values < 1:
            raise ArchiveError("block_values 必须 >= 1")
        self.path = path
        self.block_values = int(block_values)
        self.codec = codec
        self._f = open(path, "wb")
        self._entries = []
        self._total = 0
        self._payload = 0
        self._closed = False
        # 先占一个空头，close 时回填。
        self._f.write(struct.pack(
            HEADER_FMT, MAGIC, VERSION, HEADER_SIZE,
            0, self.block_values, 0, codec, 0,
            0, 0, 0, 0))

    @property
    def signed(self):
        return self.codec == CODEC_ZIGZAG

    def add_block(self, values):
        """编码并写入一个定长整数块，返回该块编码字节数。"""
        blob = varint.encode(values, signed=self.signed)
        count = len(values)
        offset = self._f.tell()
        crc = varint.crc32(blob)
        self._f.write(blob)
        self._entries.append((offset, len(blob), count, crc))
        self._total += count
        self._payload += len(blob)
        return len(blob)

    def close(self):
        if self._closed:
            return
        index_offset = self._f.tell()
        for offset, length, count, crc in self._entries:
            self._f.write(struct.pack(INDEX_FMT, offset, length, count, crc))
        index_bytes = INDEX_ENTRY_SIZE * len(self._entries)
        self._f.seek(0)
        self._f.write(struct.pack(
            HEADER_FMT, MAGIC, VERSION, HEADER_SIZE,
            self._total, self.block_values, len(self._entries),
            self.codec, 0, index_offset, index_bytes,
            self._total * 8, self._payload))
        self._f.close()
        self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.close()
        else:
            self._f.close()
            self._closed = True
        return False


def write_archive(path, values, block_size=1_000_000, signed=False):
    """把整数序列写成归档。

    list/tuple/array 按切片分块（C 级切片，无逐元素 Python 循环）；
    生成器/游标则边迭代边攒块，任意时刻只保留一个块的内存。
    返回 :class:`ArchiveReader`（已打开，调用方负责 close）。
    """
    codec = CODEC_ZIGZAG if signed else CODEC_ULEB128
    with ArchiveWriter(path, block_values=block_size, codec=codec) as w:
        if isinstance(values, (list, tuple, array.array)):
            n = len(values)
            for start in range(0, n, block_size):
                w.add_block(values[start:start + block_size])
        else:
            typecode = "q" if signed else "Q"
            buf = array.array(typecode)
            for v in values:
                buf.append(v)
                if len(buf) >= block_size:
                    w.add_block(buf)
                    buf = array.array(typecode)
            if buf:
                w.add_block(buf)
    return ArchiveReader(path)


class ArchiveReader:
    """按索引按需读取 PV4A 归档（用 pread，不整文件载入）。"""

    def __init__(self, path):
        self.path = path
        self.fd = os.open(path, os.O_RDONLY)
        try:
            hdr = os.pread(self.fd, HEADER_SIZE, 0)
            if len(hdr) != HEADER_SIZE or hdr[:4] != MAGIC:
                raise ArchiveError(f"不是 PV4A 归档: {path}")
            (magic, version, header_size, total_count, block_values,
             block_count, codec, _flags, index_offset, index_bytes,
             raw_bytes, payload_bytes) = struct.unpack(HEADER_FMT, hdr)
            if version != VERSION or header_size != HEADER_SIZE:
                raise ArchiveError("不支持的归档版本/头长")
            if codec not in CODEC_NAMES:
                raise ArchiveError(f"未知 codec: {codec}")
            self.version = version
            self.total_count = total_count
            self.block_values = block_values
            self.block_count = block_count
            self.codec = codec
            self.signed = codec == CODEC_ZIGZAG
            self.index_offset = index_offset
            self.index_bytes = index_bytes
            self.raw_bytes = raw_bytes
            self.payload_bytes = payload_bytes

            idx = os.pread(self.fd, index_bytes, index_offset)
            if len(idx) != index_bytes:
                raise ArchiveError("索引表读取不完整")
            self.entries = [
                struct.unpack(INDEX_FMT, idx[i:i + INDEX_ENTRY_SIZE])
                for i in range(0, index_bytes, INDEX_ENTRY_SIZE)
            ]
            if len(self.entries) != block_count:
                raise ArchiveError("索引块数与文件头不一致")
        except BaseException:
            os.close(self.fd)
            raise

    def close(self):
        if getattr(self, "fd", -1) >= 0:
            os.close(self.fd)
            self.fd = -1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __len__(self):
        return self.total_count

    def block_entry(self, i):
        return self.entries[i]

    def read_block_bytes(self, i):
        """直接 pread 第 i 块的编码字节（不解码）。"""
        offset, length, _count, _crc = self.entries[i]
        return os.pread(self.fd, length, offset)

    def read_block(self, i, verify_crc=False):
        """读取并解码第 i 块，返回 array('Q'/'q')。"""
        offset, length, count, crc = self.entries[i]
        blob = os.pread(self.fd, length, offset)
        if len(blob) != length:
            raise ArchiveError(f"块 {i} 读取不完整")
        if verify_crc and varint.crc32(blob) != crc:
            raise ArchiveError(f"块 {i} CRC32 校验失败")
        out = varint.decode(blob, signed=self.signed)
        if len(out) != count:
            raise ArchiveError(
                f"块 {i} 值个数不符: 索引 {count} / 解出 {len(out)}")
        return out

    def read_range(self, start, count, verify_crc=False):
        """读取全局下标 [start, start+count) 的整数，只触碰相关块。"""
        if start < 0 or count < 0 or start + count > self.total_count:
            raise IndexError(
                f"区间 [{start}, {start + count}) 超出 总数 {self.total_count}")
        if count == 0:
            return array.array("q" if self.signed else "Q")
        b0 = start // self.block_values
        b1 = (start + count - 1) // self.block_values
        result = array.array("q" if self.signed else "Q")
        for bi in range(b0, b1 + 1):
            block = self.read_block(bi, verify_crc=verify_crc)
            g0 = bi * self.block_values
            lo = max(start, g0) - g0
            hi = min(start + count, g0 + len(block)) - g0
            result.extend(block[lo:hi])
        return result

    def iter_blocks(self, verify_crc=False):
        for i in range(self.block_count):
            yield self.read_block(i, verify_crc=verify_crc)

    def iter_values(self, verify_crc=False):
        """逐块、块内逐值迭代，任意时刻只驻留一个块。"""
        for block in self.iter_blocks(verify_crc=verify_crc):
            for v in block:
                yield v

    def stats(self):
        """压缩比报表数据。压缩比 = 原始定长字节 / 编码字节。"""
        file_bytes = os.path.getsize(self.path)
        n = self.total_count
        enc = self.payload_bytes
        raw_u64 = 8 * n
        raw_u32 = 4 * n
        per_block = []
        for i, (off, length, cnt, crc) in enumerate(self.entries):
            per_block.append({
                "block": i, "values": cnt, "encoded_bytes": length,
                "avg_bytes_per_int": round(length / cnt, 4) if cnt else 0,
            })
        return {
            "file": os.path.abspath(self.path),
            "codec": CODEC_NAMES[self.codec],
            "values": n,
            "blocks": self.block_count,
            "block_values_target": self.block_values,
            "raw_u64_bytes": raw_u64,
            "raw_u32_bytes": raw_u32,
            "encoded_payload_bytes": enc,
            "archive_file_bytes": file_bytes,
            "header_index_bytes": HEADER_SIZE + self.index_bytes,
            "avg_bytes_per_int": round(enc / n, 4) if n else 0,
            "max_bytes_per_int_limit": 10,
            "compression_ratio_vs_u64": round(raw_u64 / enc, 3) if enc else 0,
            "compression_ratio_vs_u32": round(raw_u32 / enc, 3) if enc else 0,
            "space_saving_vs_u64_pct": round((1 - enc / raw_u64) * 100, 2) if raw_u64 else 0,
            "space_saving_vs_u32_pct": round((1 - enc / raw_u32) * 100, 2) if raw_u32 else 0,
            "per_block": per_block,
        }


def format_report(stats):
    lines = []
    lines.append(f"归档压缩比报表  {stats['file']}")
    lines.append("=" * 72)
    lines.append(f"编码格式            : {stats['codec']}（LEB128，每值上限 10 字节）")
    lines.append(f"整数个数            : {stats['values']:,}，分块 {stats['blocks']} 个"
                 f"（目标块长 {stats['block_values_target']:,}）")
    lines.append(f"原始体积 uint64     : {stats['raw_u64_bytes']:>14,} B"
                 f"  ({stats['raw_u64_bytes']/1e6:8.2f} MB)")
    lines.append(f"原始体积 uint32     : {stats['raw_u32_bytes']:>14,} B"
                 f"  ({stats['raw_u32_bytes']/1e6:8.2f} MB)")
    lines.append(f"编码载荷            : {stats['encoded_payload_bytes']:>14,} B"
                 f"  ({stats['encoded_payload_bytes']/1e6:8.2f} MB)")
    lines.append(f"归档文件（含索引）  : {stats['archive_file_bytes']:>14,} B"
                 f"  ({stats['archive_file_bytes']/1e6:8.2f} MB)")
    lines.append(f"平均每整数字节      : {stats['avg_bytes_per_int']:.3f} B"
                 f"（上限 {stats['max_bytes_per_int_limit']} B）")
    lines.append(f"压缩比 vs uint64    : {stats['compression_ratio_vs_u64']:.2f}x"
                 f"（省 {stats['space_saving_vs_u64_pct']:.1f}%）")
    lines.append(f"压缩比 vs uint32    : {stats['compression_ratio_vs_u32']:.2f}x"
                 f"（省 {stats['space_saving_vs_u32_pct']:.1f}%）")
    if len(stats["per_block"]) <= 12:
        lines.append("-" * 72)
        lines.append(f"{'块':>4} {'值数':>12} {'编码字节':>14} {'均字节/值':>10}")
        for b in stats["per_block"]:
            lines.append(f"{b['block']:>4} {b['values']:>12,} "
                         f"{b['encoded_bytes']:>14,} {b['avg_bytes_per_int']:>10.3f}")
    return "\n".join(lines)


# ---------------- 演示数据（确定性，流水表风格） ----------------

def make_flow_values(n, seed=20261211, signed=False):
    """生成确定性的流水表风格整数：自增ID + 秒级时间戳 + 金额 + 大ID。

    用 LCG 而不是 random，保证千万级生成也很快且可复现。
    """
    out = array.array("q" if signed else "Q")
    state = seed & 0xFFFFFFFFFFFFFFFF
    for i in range(n):
        kind = i & 3
        if kind == 0:
            v = i + 1                                   # 自增主键
        elif kind == 1:
            v = 1_700_000_000 + i                        # unix 秒时间戳
        elif kind == 2:
            state = (state * 6364136223846793005 + 1442695040888963407) & 0xFFFFFFFFFFFFFFFF
            v = state % 100_000_000                      # 金额（分）
        else:
            state = (state * 6364136223846793005 + 1442695040888963407) & 0xFFFFFFFFFFFFFFFF
            v = state % (1 << 48)                        # 48 位大 ID
        if signed and kind == 2 and (i & 8):
            v = -v                                       # 部分借贷金额为负
        out.append(v)
    return out


def _cmd_demo(args):
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    values = make_flow_values(args.n, signed=args.signed)
    t0 = time.perf_counter()
    reader = write_archive(args.out, values, block_size=args.block_size,
                           signed=args.signed)
    write_ms = (time.perf_counter() - t0) * 1e3
    t0 = time.perf_counter()
    checked = 0
    for i in range(reader.block_count):
        block = reader.read_block(i, verify_crc=True)
        lo = i * reader.block_values
        hi = min(lo + len(block), len(values))
        if block != values[lo:hi]:
            raise ArchiveError(f"块 {i} 往返不一致")
        checked += len(block)
    read_ms = (time.perf_counter() - t0) * 1e3
    stats = reader.stats()
    reader.close()
    stats["write_encode_ms"] = round(write_ms, 2)
    stats["read_decode_verify_ms"] = round(read_ms, 2)
    print(format_report(stats))
    print(f"\n写归档+编码 {args.n:,} 值: {write_ms:.2f} ms；"
          f"全量读回+CRC+比对: {read_ms:.2f} ms（校验 {checked:,} 值）")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
        print("报表 JSON ->", args.json)
    return 0


def _cmd_report(args):
    with ArchiveReader(args.archive) as r:
        stats = r.stats()
    print(format_report(stats))
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
        print("\n报表 JSON ->", args.json)
    return 0


def _cmd_verify(args):
    with ArchiveReader(args.archive) as r:
        for i in range(r.block_count):
            r.read_block(i, verify_crc=True)
        print(f"OK: {args.archive}  {r.total_count:,} 值 / {r.block_count} 块，CRC 全部通过")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="PV4A 流水整数归档工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_demo = sub.add_parser("demo", help="生成演示数据并写归档、读回校验、出报表")
    p_demo.add_argument("--n", type=int, default=1_000_000)
    p_demo.add_argument("--out", default="artifacts/varint/flow.pv4a")
    p_demo.add_argument("--block-size", type=int, default=1_000_000)
    p_demo.add_argument("--signed", action="store_true", help="使用 zigzag 编码有符号金额")
    p_demo.add_argument("--json", default=None)
    p_demo.set_defaults(fn=_cmd_demo)

    p_rep = sub.add_parser("report", help="打印归档压缩比报表")
    p_rep.add_argument("archive")
    p_rep.add_argument("--json", default=None)
    p_rep.set_defaults(fn=_cmd_report)

    p_ver = sub.add_parser("verify", help="校验全部块 CRC 与可解码性")
    p_ver.add_argument("archive")
    p_ver.set_defaults(fn=_cmd_verify)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
