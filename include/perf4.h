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

/* ---- 32 位 ZigZag：有符号数编成无符号数 ----
 * 映射与 64 位 p4_zigzag_* 同构，只是宽度收窄到 32 位：
 *   E(int32 v) = (uint32)v << 1 ^ (uint32)(v >> 31 算术符号)
 *   D(uint32 u) = (int32)((u >> 1) ^ (0u - (u & 1u)))
 * 规范锚点：E(0)=0、E(-1)=1、E(1)=2、E(INT32_MIN)=0xFFFFFFFF；
 * 负数编完落在正区间（符号位被搬到最低位），因此“编成无符号数”后
 * 最高位恒为 0，不会出现编完还是负的现象。E/D 互为双射。 */
uint32_t p4_zz32_encode(int32_t v);
int32_t  p4_zz32_decode(uint32_t u);

/* 批量接口，n 是值的个数（不是字节数）。n==0 直接返回 0；
 * n>0 且 in/out 为 NULL 返回 -1。成功返回 0。
 * 编码输出缓冲元素类型为 uint32_t，原地编码请用 p4_zz32_encode32_inplace。 */
int p4_zz32_encode32_batch(const int32_t *in, uint32_t *out, size_t n);
int p4_zz32_decode32_batch(const uint32_t *in, int32_t *out, size_t n);

/* 原地编码：把 int32 缓冲里的每个值就地换成编码后的位模式
 * （int32_t 与 uint32_t 位表示相同，缓冲需按 uint32_t 对齐解释）。 */
int p4_zz32_encode32_inplace(uint32_t *buf, size_t n);

/* 强制标量内核（参照实现 / 性能对照），语义与分派版本逐值一致。 */
int p4_zz32_encode32_batch_scalar(const int32_t *in, uint32_t *out, size_t n);
int p4_zz32_encode32_inplace_scalar(uint32_t *buf, size_t n);

/* 显式 SIMD 内核（仅在 CPU 支持时由分派器调用；直接调用前先查
 * p4_zz32_fast_path()）。尾部不足一个向量的部分走标量。 */
int p4_zz32_encode32_batch_avx2(const int32_t *in, uint32_t *out, size_t n);
int p4_zz32_encode32_batch_avx512(const int32_t *in, uint32_t *out, size_t n);

/* 运行时快路径等级：0=scalar，2=AVX2，5=AVX-512F */
int p4_zz32_fast_path(void);
const char *p4_zz32_fast_path_name(void);

#endif
