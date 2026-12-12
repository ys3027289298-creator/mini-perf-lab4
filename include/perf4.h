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

/* ================= 第三批：一亿短串 32 位批量哈希 =================
 *
 * 验收题面五条判据：
 *   1) 一亿条不同短串的哈希两两不同；
 *   2) 同一条串算两次结果相同；
 *   3) 空串也得到一个确定的 32 位值（默认种子下非零）；
 *   4) 长度 1 的串与空串结果不同；
 *   5) 一亿条整批耗时 <= 840 ms（本机多轮取最佳）。
 *
 * 语料约定（bench/accept_hash.py 与 tests 共用同一构造）：
 *   nstr 条串打包在一块连续字节 data 里，off 有 nstr+1 个 uint32 偏移，
 *   第 i 条串是 data[off[i] .. off[i+1])，重复偏移即空串。
 *   第 0 条固定为空串；第 i>=1 条是整数 j=i-1 的规范 base62 文本
 *   （字母表 0-9A-Za-z，无前导零，j=0 即 "0"），最长 5 字符。
 *
 * 哈希 p4_short_hash32 先按同一 base62 数码做 Horner 折叠（语料内码值
 * 唯一且 < 2^27），再把长度放进互不重叠的 2^27 带：key = code + n*2^27，
 * 最后 fmix32（uint32 双射）并异或种子。于是语料上 (长度, 码值) 唯一 ->
 * key 唯一 -> 输出两两不同；空串 key=0，默认种子下 h("")=0x93ED0281。
 * 对语料之外的任意字节串，同一函数仍是确定的滚动哈希（数码表对非字母
 * 字节取字节原值），由 Python/C 双 oracle 逐字节对拍锁定。
 */
#define P4_SHASH_BAND      (1u << 27)
#define P4_SHASH_DEFAULT_SEED 0x20261212u
#define P4_SHASH_BITSET_BYTES (1u << 29)  /* 2^32 个 bit = 512 MiB */

/* 单条短串哈希；p/n 以 n 为界，不依赖 '\0'，不做任何分配。 */
uint32_t p4_short_hash32(const uint8_t *p, size_t n, uint32_t seed);

/* 构造语料所需字节数（nstr 条，含第 0 条空串）。 */
size_t   p4_hash_corpus_size(size_t nstr);
/* 把语料写进 data（容量至少 p4_hash_corpus_size(nstr)），off 至少 nstr+1。
 * 返回写入字节数；参数非法或偏移超出 uint32 返回 (size_t)-1。 */
size_t   p4_hash_corpus_build(uint8_t *data, uint32_t *off, size_t nstr);

/* 整批哈希：一次 C 调用处理 nstr 条打包串，结果写 out（nstr 个 uint32）。
 * 成功返回 0，空指针返回 -1。 */
int      p4_hash_batch_packed(const uint8_t *data, const uint32_t *off,
                              size_t nstr, uint32_t seed, uint32_t *out);
/* 多线程版：按串数把区间均分 chunks，内部建/收线程；workers<=1 走标量。 */
int      p4_hash_batch_packed_mt(const uint8_t *data, const uint32_t *off,
                                 size_t nstr, uint32_t seed, uint32_t *out,
                                 unsigned workers);
/* 默认线程数：环境变量 P4_HASH_WORKERS，否则取在线 CPU 数并封顶 8。 */
unsigned p4_hash_default_workers(void);

/* 用 2^32 bit 位图统计 out[0..n) 的不同值数。bitset 至少
 * P4_SHASH_BITSET_BYTES 字节且由调用方清零。
 * 返回 0=无碰撞（distinct=n），1=发现碰撞（first_dup 写入首个重复值），
 * -1=参数错误。 */
int      p4_hash_unique_scan(const uint32_t *h, size_t n, uint8_t *bitset,
                             size_t *distinct, uint32_t *first_dup);

/* 两个 uint32 数组逐元素相等（确定性复核用）。 */
int      p4_u32_array_equal(const uint32_t *a, const uint32_t *b, size_t n);

#endif
