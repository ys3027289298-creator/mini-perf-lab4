#ifndef RLEFAST_H
#define RLEFAST_H

#include <stddef.h>
#include <stdint.h>

/*
 * rlefast —— 高速字节流 RLE 编解码内核（perf lab 5）。
 *
 * 线格式与仓库里的 p4_rle_bytes / p4_rle_unbytes 完全相同：
 *
 *   一串记录，每条 = [uint8 run_len][uint8 value]
 *     - run_len 取值 1..255，是该连续段的长度；
 *     - 长度超过 255 的连续段被切成多条记录（255 + 余数）；
 *     - 解码端逐字节把 value 重复 run_len 次即可还原。
 *
 * 因此本内核压出的流可以直接用 p4_rle_unbytes 解回，
 * 旧的 p4_rle_bytes 压出的流也可以用 rle_decode 解回（双向兼容）。
 *
 * 最坏情况下（每个字节都与后继不同）记录数 == 输入字节数，
 * 编码输出长度 == 2 * n；调用方按 rle_max_encoded(n) 分配缓冲即可。
 *
 * 返回值：
 *   rle_encode / rle_decode 成功时返回写出的字节数；
 *   参数为空、输出容量不足或解码遇到畸形流时返回 (size_t)-1。
 * 内核本身不调用 malloc，所有工作都在调用方提供的缓冲上完成。
 */

#define RLE_RUN_MAX 255u

/* 给定输入长度 n，编码输出缓冲至少需要的字节数（= 2n，n==0 时为 0）。 */
static inline size_t rle_max_encoded(size_t n) { return n * 2; }

/* 高速编码：单次 C 调用扫完整个输入。返回编码字节数或 (size_t)-1。 */
size_t rle_encode(const uint8_t *in, size_t n, uint8_t *out, size_t cap);

/* 高速解码：把 [len][value] 记录流还原为原始字节。返回还原长度或 (size_t)-1。 */
size_t rle_decode(const uint8_t *in, size_t n, uint8_t *out, size_t cap);

/* 只扫描记录流求还原长度 = 各 count 之和（并校验偶数长度、count>=1），
 * 不写输出。供 Python 侧精确分配解码缓冲。失败返回 (size_t)-1。 */
size_t rle_decoded_length(const uint8_t *in, size_t n);

/* 当前实际选用的内核名："avx2" / "sse2" / "scalar"。 */
const char *rle_kernel_name(void);

/* 编解码自检：用内置参考实现做一次往返（供 C 测试与绑定启动检查）。
 * 成功返回 1，失败返回 0。 */
int rle_selfcheck(void);

#endif /* RLEFAST_H */
