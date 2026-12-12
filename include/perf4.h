#ifndef PERF4_H
#define PERF4_H
#include <stddef.h>
#include <stdint.h>

/*
 * 不小于 x 的最小二次幂（ceil power of two）热核心，O(1)。
 * 题目五项契约：x == 0 -> 1；x == 1 -> 1；x 本身是二次幂 -> x
 * （64 -> 64）；其余 -> 比 x 大的最近二次幂（65 -> 128、127 -> 128，
 * 采样到的“65/127 都给 64”是向下取整的错误）。
 * 走前导零硬件指令（gcc/clang 的 __builtin_clz，无 -march 时编译器落成
 * bsr）；x <= 1 直接返回，避免 clz(0) 未定义。
 * 域说明：返回类型是 uint32，x <= 2^31 时答案均可表示；x > 2^31 的非二次幂
 * 真解为 2^32（超出 u32），本核心返回 0 作溢出标记（旧的逐档循环在该域
 * 会因 unsigned 回绕死循环）；完整 64 位域请用 p4_next_pow2_i64。
 * 放在头文件里是为了让紧循环里的每次求值内联成几条指令，满足
 * “单次 <= 1 ns、一千万次 <= 10 ms”的吞吐预算；导出的 p4_next_pow2
 * 是同一核心的 ABI 包装。
 */
static inline uint32_t p4_next_pow2_u32(uint32_t x) {
    if (x <= 1u) return 1u;
    /* y = x-1 >= 1；k = 32 - clz(y) 即 ceil(log2 x)，x<=2^31 时 k<=31 */
    unsigned k = 32u - (unsigned)__builtin_clz(x - 1u);
    if (k >= 32u) return 0u; /* x > 2^31：真解 2^32 超出 uint32 域 */
    return 1u << k;
}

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

/*
 * 带失败约定的 64 位入口（题目函数 p4_next_pow2 的宽域版本）：
 * x >= 0 时返回 0，并把不小于 x 的最小二次幂写入 *out：
 *   0 -> 1、1 -> 1、二次幂 -> 自身（支持到结果 2^63）；
 * x < 0 返回 -1 且不改写 *out；out == NULL 返回 -2。
 */
int      p4_next_pow2_i64(int64_t x, uint64_t *out);

/* 批量 ceil：对 n 个连续 uint32 输入单遍写满 out（in/out 不得别名），返回 n。
 * 语义同 p4_next_pow2_u32；x > 2^31 的非二次幂输出 0（u32 域溢出标记）。 */
size_t   p4_next_pow2_batch(const uint32_t *restrict in, uint32_t *restrict out, size_t n);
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

#endif
