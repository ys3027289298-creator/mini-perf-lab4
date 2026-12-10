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

/* ---- perf5：批量 popcount（整批两次封送路径） ----
 * 单值快速内核：运行时分派硬件 POPCNT，不支持时回退 SWAR 位运算。
 * 批量入口：一次 C 调用处理 n 个 uint32，每词的置位数（0..32）写入 out，
 * 返回全批置位总数。输入按 32 位无符号词解释；Python 侧负数先 & 0xFFFFFFFF
 * 转成 32 位补码表示再入缓冲。 */
unsigned      p4_popcount_fast(uint32_t x);
const char   *p4_popcount_kernel(void);                 /* 实际生效的内核："popcnt" / "swar" */
uint64_t      p4_popcount_batch(const uint32_t *in, size_t n, uint8_t *out);

#endif
