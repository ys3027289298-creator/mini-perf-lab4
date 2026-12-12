#ifndef PERF4_H
#define PERF4_H
#include <stddef.h>
#include <stdint.h>

unsigned p4_popcount(uint32_t x);
unsigned p4_clz(uint32_t x);
unsigned p4_ctz(uint32_t x);
uint32_t p4_reverse_bits(uint32_t x);
uint32_t p4_swap16(uint32_t x);
int      p4_parity(uint32_t x);
unsigned p4_next_pow2(unsigned x);
int      p4_is_pow2(unsigned x);

size_t p4_bitmap_count(const uint8_t *bm, size_t nbits);
long   p4_bitmap_first_zero(const uint8_t *bm, size_t nbits);
void   p4_bitmap_set(uint8_t *bm, size_t i);
void   p4_bitmap_clear(uint8_t *bm, size_t i);
size_t p4_bitmap_and(const uint8_t *a, const uint8_t *b, uint8_t *out, size_t nbits);

uint32_t p4_crc32(const uint8_t *p, size_t n);
uint32_t p4_crc32_slow(const uint8_t *p, size_t n);
uint32_t p4_adler32(const uint8_t *p, size_t n);
uint32_t p4_murmur_mix(uint32_t h);

uint32_t p4_base64_len(size_t n);
size_t   p4_base64_encode(const uint8_t *in, size_t n, char *out, size_t cap);
size_t   p4_hex_encode(const uint8_t *in, size_t n, char *out, size_t cap);
int      p4_hex_decode(const char *in, size_t n, uint8_t *out, size_t cap);
unsigned p4_gray_encode(unsigned x);
unsigned p4_gray_decode(unsigned x);


/* ---- 第二批：位域操作 ---- */
uint32_t p4_rotl(uint32_t x, unsigned k);
uint32_t p4_rotr(uint32_t x, unsigned k);
uint32_t p4_set_range(uint32_t x, unsigned lo, unsigned hi);
uint32_t p4_clear_range(uint32_t x, unsigned lo, unsigned hi);
uint32_t p4_toggle_range(uint32_t x, unsigned lo, unsigned hi);
unsigned p4_count_range(uint32_t x, unsigned lo, unsigned hi);
unsigned p4_hamming(uint32_t a, uint32_t b);
unsigned p4_next_set(uint32_t x, unsigned from);
unsigned p4_prev_set(uint32_t x, unsigned from);
uint32_t p4_bit_floor(uint32_t x);
uint32_t p4_bit_ceil(uint32_t x);
uint32_t p4_spread_bits(uint32_t x);
uint32_t p4_compress_bits(uint32_t x);

/* ---- 第二批：字节序 ---- */
uint32_t p4_to_le32(uint32_t x);
uint32_t p4_to_be32(uint32_t x);
uint32_t p4_from_le32(uint32_t x);
uint32_t p4_from_be32(uint32_t x);

/* ---- 第二批：可变长编码 ---- */
size_t p4_varint_encode(uint64_t v, uint8_t *out, size_t cap);
size_t p4_varint_decode(const uint8_t *in, size_t n, uint64_t *out);
uint64_t p4_zigzag_encode(int64_t v);
int64_t  p4_zigzag_decode(uint64_t v);

/* ---- 第二批：字节级 RLE 与打包 ---- */
size_t p4_rle_bytes(const uint8_t *in, size_t n, uint8_t *out, size_t cap);
size_t p4_rle_unbytes(const uint8_t *in, size_t n, uint8_t *out, size_t cap);
size_t p4_pack_bits(const uint8_t *in, size_t nbits, uint8_t *out, size_t cap);
size_t p4_unpack_bits(const uint8_t *in, size_t nbits, uint8_t *out, size_t cap);

/* ---- 第二批：更多校验 ---- */
uint32_t p4_fnv1a(const uint8_t *p, size_t n);
uint32_t p4_murmur3_32(const uint8_t *p, size_t n, uint32_t seed);
uint32_t p4_djb2_bytes(const uint8_t *p, size_t n);
uint16_t p4_crc16(const uint8_t *p, size_t n);

/* ---- 第二批：更多编码 ---- */
size_t p4_base32_encode(const uint8_t *in, size_t n, char *out, size_t cap);
size_t p4_hex_upper(const uint8_t *in, size_t n, char *out, size_t cap);
size_t p4_bin_str(uint32_t x, char *out, size_t cap);

/* ---- 第二批：位矩阵 ---- */
void p4_bit_transpose32(uint32_t *rows);
uint32_t p4_gray_to_bin(uint32_t g);
unsigned p4_bit_width(uint32_t x);
unsigned p4_popcount64(uint64_t x);

/* ---- 批量循环右转（任务书任务，源文件 src/rotr_batch.c） ----
 *
 * 任务原文的位接线约定：“右转 k 位之后，最低 k 位是原来最高 k 位”，
 * 即结果第 b 位 = 输入第 (b-k) mod 32 位，输入第 i 位搬到 (i+k) mod 32：
 *     y = (x << k) | (x >> (32 - k))
 * 其中 k 先 & 31：k==0（含 k==32）为恒等，原值不动。
 * 这条接线在 C 的位下标约定下与本文件早先的 p4_rotl 公式相同；
 * 注意它与 perf4.c 中按 C 位移习惯命名的标量 p4_rotr
 * （(x>>k)|(x<<(32-k))，其最高 k 位接原最低 k 位）方向相反。
 * 批量任务一律以任务书给定的“最低 k 位接原最高 k 位”为准。
 */

/* 单值导出版：任务书口径，k 任意，内部 &31；k=0/32 返回原值。 */
uint32_t p4_rotr_task_u32(uint32_t x, unsigned k);

/* 整批原地旋转 n 个 uint32（任务书口径）。k&31==0 时不写内存。
 * 运行时分派 AVX-512 rolv -> AVX2 shift-or -> 标量；大缓冲按块多线程，
 * 线程数取 min(在线核数, 8)，可用环境变量 P4_ROTR_WORKERS=1 关闭多线程。 */
void p4_rotr_parallel(uint32_t *p, size_t n, unsigned k);

/* 导出 ABI 批量异址版：out[i] = 任务书口径 rotr(in[i], k)。
 * in 可与 out 同址。返回 0 成功，-1 空指针。 */
int p4_rotr_batch(const uint32_t *in, size_t n, uint32_t *out, unsigned k);

/* 强制走标量循环（基准/可移植性对照用）。 */
void p4_rotr_array_scalar(uint32_t *p, size_t n, unsigned k);

/* 当前分派级别：2 = AVX-512, 1 = AVX2, 0 = 标量。
 * 可用 P4_ROTR_FORCE=scalar|avx2|avx512 覆盖。 */
int p4_rotr_dispatch(void);

/* 当前生效的批处理线程数。 */
unsigned p4_rotr_workers(void);

#endif
