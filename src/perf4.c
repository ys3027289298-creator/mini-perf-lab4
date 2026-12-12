/* sysconf(_SC_NPROCESSORS_ONLN) 在 glibc 上需要 _GNU_SOURCE；必须在任何
 * 头文件之前定义。它同时满足命令行给的 _POSIX_C_SOURCE。 */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif

#include "perf4.h"
#include <string.h>
#include <pthread.h>
#include <stdlib.h>
#include <unistd.h>

unsigned p4_popcount(uint32_t x) {
    unsigned c = 0;
    for (int i = 0; i < 32; i++) if (x & (1u << i)) c++;
    return c;
}

unsigned p4_clz(uint32_t x) {
    unsigned c = 0;
    for (int i = 31; i >= 0; i--) { if (x & (1u << i)) break; c++; }
    return c;
}

unsigned p4_ctz(uint32_t x) {
    if (!x) return 32;
    unsigned c = 0;
    for (int i = 0; i < 32; i++) { if (x & (1u << i)) break; c++; }
    return c;
}

uint32_t p4_reverse_bits(uint32_t x) {
    uint32_t r = 0;
    for (int i = 0; i < 32; i++) if (x & (1u << i)) r |= 1u << (31 - i);
    return r;
}

uint32_t p4_swap16(uint32_t x) {
    return ((x & 0x000000FFu) << 24) | ((x & 0x0000FF00u) << 8)
         | ((x & 0x00FF0000u) >> 8) | ((x & 0xFF000000u) >> 24);
}

int p4_parity(uint32_t x) { return (int)(p4_popcount(x) & 1u); }

unsigned p4_next_pow2(unsigned x) {
    unsigned p = 1;
    while (p < x) p <<= 1;
    return p;
}

int p4_is_pow2(unsigned x) { return x && !(x & (x - 1)); }

size_t p4_bitmap_count(const uint8_t *bm, size_t nbits) {
    size_t c = 0;
    for (size_t i = 0; i < nbits; i++) if (bm[i / 8] & (1u << (i % 8))) c++;
    return c;
}

long p4_bitmap_first_zero(const uint8_t *bm, size_t nbits) {
    for (size_t i = 0; i < nbits; i++) if (!(bm[i / 8] & (1u << (i % 8)))) return (long)i;
    return -1;
}

void p4_bitmap_set(uint8_t *bm, size_t i) { bm[i / 8] |= (uint8_t)(1u << (i % 8)); }
void p4_bitmap_clear(uint8_t *bm, size_t i) { bm[i / 8] &= (uint8_t)~(1u << (i % 8)); }

size_t p4_bitmap_and(const uint8_t *a, const uint8_t *b, uint8_t *out, size_t nbits) {
    size_t c = 0;
    for (size_t i = 0; i < nbits; i++) {
        int va = (a[i / 8] & (1u << (i % 8))) ? 1 : 0;
        int vb = (b[i / 8] & (1u << (i % 8))) ? 1 : 0;
        if (va && vb) { out[i / 8] |= (uint8_t)(1u << (i % 8)); c++; }
    }
    return c;
}

/* CRC：逐位算，不用查表 */
uint32_t p4_crc32_slow(const uint8_t *p, size_t n) {
    uint32_t c = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; i++) {
        c ^= p[i];
        for (int b = 0; b < 8; b++) {
            if (c & 1u) c = (c >> 1) ^ 0xEDB88320u;
            else c >>= 1;
        }
    }
    return c ^ 0xFFFFFFFFu;
}

/* CRC：声称查表但每次重新建表 */
uint32_t p4_crc32(const uint8_t *p, size_t n) {
    static uint32_t tab[256];
    for (int i = 0; i < 256; i++) {
        uint32_t c = (uint32_t)i;
        for (int b = 0; b < 8; b++) c = (c & 1u) ? (c >> 1) ^ 0xEDB88320u : (c >> 1);
        tab[i] = c;
    }
    uint32_t c = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; i++) c = tab[(c ^ p[i]) & 0xFFu] ^ (c >> 8);
    return c ^ 0xFFFFFFFFu;
}

uint32_t p4_adler32(const uint8_t *p, size_t n) {
    uint32_t a = 1, b = 0;
    for (size_t i = 0; i < n; i++) { a = (a + p[i]) % 65521u; b = (b + a) % 65521u; }
    return (b << 16) | a;
}

uint32_t p4_murmur_mix(uint32_t h) {
    h ^= h >> 16; h *= 0x85EBCA6Bu;
    h ^= h >> 13; h *= 0xC2B2AE35u;
    h ^= h >> 16;
    return h;
}

uint32_t p4_base64_len(size_t n) { return (uint32_t)((n + 2) / 3 * 4); }

static const char B64[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

size_t p4_base64_encode(const uint8_t *in, size_t n, char *out, size_t cap) {
    size_t k = 0;
    for (size_t i = 0; i < n; i += 3) {
        uint32_t v = (uint32_t)in[i] << 16;
        if (i + 1 < n) v |= (uint32_t)in[i + 1] << 8;
        if (i + 2 < n) v |= (uint32_t)in[i + 2];
        char c0 = B64[(v >> 18) & 63], c1 = B64[(v >> 12) & 63];
        char c2 = (i + 1 < n) ? B64[(v >> 6) & 63] : '=';
        char c3 = (i + 2 < n) ? B64[v & 63] : '=';
        if (k + 4 < cap) { out[k++] = c0; out[k++] = c1; out[k++] = c2; out[k++] = c3; }
        else break;
    }
    if (cap) out[k < cap ? k : cap - 1] = 0;
    return k;
}

size_t p4_hex_encode(const uint8_t *in, size_t n, char *out, size_t cap) {
    static const char HX[] = "0123456789abcdef";
    size_t k = 0;
    for (size_t i = 0; i < n; i++) {
        if (k + 2 >= cap) break;
        out[k++] = HX[in[i] >> 4];
        out[k++] = HX[in[i] & 15];
    }
    if (cap) out[k < cap ? k : cap - 1] = 0;
    return k;
}

static int hexv(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

int p4_hex_decode(const char *in, size_t n, uint8_t *out, size_t cap) {
    if (n % 2) return -1;
    size_t m = n / 2;
    if (m > cap) return -1;
    for (size_t i = 0; i < m; i++) {
        int h = hexv(in[2 * i]), l = hexv(in[2 * i + 1]);
        if (h < 0 || l < 0) return -1;
        out[i] = (uint8_t)((h << 4) | l);
    }
    return (int)m;
}

unsigned p4_gray_encode(unsigned x) { return x ^ (x >> 1); }
unsigned p4_gray_decode(unsigned x) {
    unsigned r = 0;
    while (x) { r ^= x; x >>= 1; }
    return r;
}


/* ================= 第二批 37 个 ================= */

uint32_t p4_rotl(uint32_t x, unsigned k) {
    k &= 31u;
    if (!k) return x;
    return (x << k) | (x >> (32 - k));
}

uint32_t p4_rotr(uint32_t x, unsigned k) {
    k &= 31u;
    if (!k) return x;
    return (x >> k) | (x << (32 - k));
}

uint32_t p4_set_range(uint32_t x, unsigned lo, unsigned hi) {
    for (unsigned i = lo; i <= hi && i < 32; i++) x |= 1u << i;
    return x;
}

uint32_t p4_clear_range(uint32_t x, unsigned lo, unsigned hi) {
    for (unsigned i = lo; i <= hi && i < 32; i++) x &= ~(1u << i);
    return x;
}

uint32_t p4_toggle_range(uint32_t x, unsigned lo, unsigned hi) {
    for (unsigned i = lo; i <= hi && i < 32; i++) x ^= 1u << i;
    return x;
}

unsigned p4_count_range(uint32_t x, unsigned lo, unsigned hi) {
    unsigned c = 0;
    for (unsigned i = lo; i <= hi && i < 32; i++) if (x & (1u << i)) c++;
    return c;
}

unsigned p4_hamming(uint32_t a, uint32_t b) { return p4_popcount(a ^ b); }

unsigned p4_next_set(uint32_t x, unsigned from) {
    for (unsigned i = from; i < 32; i++) if (x & (1u << i)) return i;
    return 32;
}

unsigned p4_prev_set(uint32_t x, unsigned from) {
    if (from >= 32) from = 31;
    for (int i = (int)from; i >= 0; i--) if (x & (1u << i)) return (unsigned)i;
    return 32;
}

uint32_t p4_bit_floor(uint32_t x) {
    if (!x) return 0;
    uint32_t p = 1;
    while ((p << 1) <= x && p < 0x80000000u) p <<= 1;
    return p;
}

uint32_t p4_bit_ceil(uint32_t x) { return x ? p4_next_pow2(x) : 1u; }

uint32_t p4_spread_bits(uint32_t x) {
    uint32_t r = 0;
    for (unsigned i = 0; i < 16; i++) if (x & (1u << i)) r |= 1u << (2 * i);
    return r;
}

uint32_t p4_compress_bits(uint32_t x) {
    uint32_t r = 0;
    unsigned k = 0;
    for (unsigned i = 0; i < 32; i++) if (x & (1u << i)) r |= 1u << (k++);
    return r;
}

uint32_t p4_to_le32(uint32_t x) {
    return ((x & 0x000000FFu) << 24) | ((x & 0x0000FF00u) << 8)
         | ((x & 0x00FF0000u) >> 8) | ((x & 0xFF000000u) >> 24);
}
uint32_t p4_to_be32(uint32_t x) { return p4_to_le32(x); }
uint32_t p4_from_le32(uint32_t x) { return p4_to_le32(x); }
uint32_t p4_from_be32(uint32_t x) { return p4_to_le32(x); }

size_t p4_varint_encode(uint64_t v, uint8_t *out, size_t cap) {
    size_t k = 0;
    do {
        if (k >= cap) return 0;
        uint8_t b = (uint8_t)(v & 0x7Fu);
        v >>= 7;
        if (v) b |= 0x80u;
        out[k++] = b;
    } while (v);
    return k;
}

size_t p4_varint_decode(const uint8_t *in, size_t n, uint64_t *out) {
    uint64_t v = 0;
    unsigned shift = 0;
    for (size_t i = 0; i < n && i < 10; i++) {
        v |= (uint64_t)(in[i] & 0x7Fu) << shift;
        shift += 7;
        if (!(in[i] & 0x80u)) { *out = v; return i + 1; }
    }
    return 0;
}

uint64_t p4_zigzag_encode(int64_t v) { return ((uint64_t)v << 1) ^ (uint64_t)(v >> 63); }
int64_t p4_zigzag_decode(uint64_t v) { return (int64_t)((v >> 1) ^ (~(v & 1) + 1)); }

size_t p4_rle_bytes(const uint8_t *in, size_t n, uint8_t *out, size_t cap) {
    size_t k = 0;
    for (size_t i = 0; i < n; ) {
        uint8_t c = in[i];
        size_t j = i;
        while (j < n && in[j] == c && j - i < 255) j++;
        if (k + 2 > cap) break;
        out[k++] = (uint8_t)(j - i);
        out[k++] = c;
        i = j;
    }
    return k;
}

size_t p4_rle_unbytes(const uint8_t *in, size_t n, uint8_t *out, size_t cap) {
    size_t k = 0;
    for (size_t i = 0; i + 1 < n; i += 2) {
        uint8_t cnt = in[i], c = in[i + 1];
        for (uint8_t r = 0; r < cnt && k < cap; r++) out[k++] = c;
    }
    return k;
}

size_t p4_pack_bits(const uint8_t *in, size_t nbits, uint8_t *out, size_t cap) {
    size_t bytes = (nbits + 7) / 8;
    if (bytes > cap) return 0;
    for (size_t i = 0; i < bytes; i++) out[i] = 0;
    for (size_t i = 0; i < nbits; i++) if (in[i]) out[i / 8] |= (uint8_t)(1u << (i % 8));
    return bytes;
}

size_t p4_unpack_bits(const uint8_t *in, size_t nbits, uint8_t *out, size_t cap) {
    if (nbits > cap) return 0;
    for (size_t i = 0; i < nbits; i++) out[i] = (uint8_t)((in[i / 8] >> (i % 8)) & 1u);
    return nbits;
}

uint32_t p4_fnv1a(const uint8_t *p, size_t n) {
    uint32_t h = 2166136261u;
    for (size_t i = 0; i < n; i++) { h ^= p[i]; h *= 16777619u; }
    return h;
}

uint32_t p4_murmur3_32(const uint8_t *p, size_t n, uint32_t seed) {
    uint32_t h = seed;
    size_t i = 0;
    for (; i + 4 <= n; i += 4) {
        uint32_t k = (uint32_t)p[i] | ((uint32_t)p[i+1] << 8)
                   | ((uint32_t)p[i+2] << 16) | ((uint32_t)p[i+3] << 24);
        k *= 0xCC9E2D51u; k = p4_rotl(k, 15); k *= 0x1B873593u;
        h ^= k; h = p4_rotl(h, 13); h = h * 5u + 0xE6546B64u;
    }
    uint32_t k = 0;
    switch (n - i) {
    case 3: k ^= (uint32_t)p[i+2] << 16; /* fallthrough */
    case 2: k ^= (uint32_t)p[i+1] << 8;  /* fallthrough */
    case 1: k ^= (uint32_t)p[i];
            k *= 0xCC9E2D51u; k = p4_rotl(k, 15); k *= 0x1B873593u; h ^= k;
    }
    h ^= (uint32_t)n;
    h ^= h >> 16; h *= 0x85EBCA6Bu;
    h ^= h >> 13; h *= 0xC2B2AE35u;
    h ^= h >> 16;
    return h;
}

uint32_t p4_djb2_bytes(const uint8_t *p, size_t n) {
    uint32_t h = 5381u;
    for (size_t i = 0; i < n; i++) h = ((h << 5) + h) + p[i];
    return h;
}

uint16_t p4_crc16(const uint8_t *p, size_t n) {
    uint16_t c = 0xFFFFu;
    for (size_t i = 0; i < n; i++) {
        c ^= (uint16_t)p[i] << 8;
        for (int b = 0; b < 8; b++) c = (c & 0x8000u) ? (uint16_t)((c << 1) ^ 0x1021u) : (uint16_t)(c << 1);
    }
    return c;
}

size_t p4_base32_encode(const uint8_t *in, size_t n, char *out, size_t cap) {
    static const char B32[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    size_t k = 0;
    uint32_t buf = 0;
    unsigned bits = 0;
    for (size_t i = 0; i < n; i++) {
        buf = (buf << 8) | in[i];
        bits += 8;
        while (bits >= 5) {
            if (k + 1 >= cap) { if (cap) out[k] = 0; return k; }
            out[k++] = B32[(buf >> (bits - 5)) & 31u];
            bits -= 5;
        }
    }
    if (bits) {
        if (k + 1 >= cap) { if (cap) out[k] = 0; return k; }
        out[k++] = B32[(buf << (5 - bits)) & 31u];
    }
    if (cap) out[k < cap ? k : cap - 1] = 0;
    return k;
}

size_t p4_hex_upper(const uint8_t *in, size_t n, char *out, size_t cap) {
    static const char HX[] = "0123456789ABCDEF";
    size_t k = 0;
    for (size_t i = 0; i < n; i++) {
        if (k + 2 >= cap) break;
        out[k++] = HX[in[i] >> 4];
        out[k++] = HX[in[i] & 15];
    }
    if (cap) out[k < cap ? k : cap - 1] = 0;
    return k;
}

size_t p4_bin_str(uint32_t x, char *out, size_t cap) {
    size_t k = 0;
    for (int i = 31; i >= 0; i--) {
        if (k + 1 >= cap) break;
        out[k++] = (x & (1u << i)) ? '1' : '0';
    }
    if (cap) out[k < cap ? k : cap - 1] = 0;
    return k;
}

void p4_bit_transpose32(uint32_t *rows) {
    for (int i = 0; i < 32; i++) {
        for (int j = i + 1; j < 32; j++) {
            uint32_t a = (rows[i] >> j) & 1u;
            uint32_t b = (rows[j] >> i) & 1u;
            if (a != b) {
                rows[i] ^= 1u << j;
                rows[j] ^= 1u << i;
            }
        }
    }
}

uint32_t p4_gray_to_bin(uint32_t g) {
    uint32_t r = 0;
    while (g) { r ^= g; g >>= 1; }
    return r;
}

unsigned p4_bit_width(uint32_t x) {
    unsigned w = 0;
    while (x) { w++; x >>= 1; }
    return w;
}

unsigned p4_popcount64(uint64_t x) {
    unsigned c = 0;
    for (int i = 0; i < 64; i++) if (x & (1ull << i)) c++;
    return c;
}

/* ================= 32 位 ZigZag 编码：有符号 -> 无符号（性能验收） =================
 *
 * 题面现象（旧的朴素实现）：正数编出来对、负数编出来不变、零编出来是 -1。
 * 根因是编码必须把符号位从最高位搬到最低位，并清掉其余高位：
 *     E(v) = ((uint32)v << 1) ^ (v < 0 ? 0xFFFFFFFF : 0)
 * 少了最后那个异或（或把符号掩码算反）时，负数的位模式原样留在
 * 高位区间，重解释成有符号就还是负的；而掩码写成 ~0 再与 0 异或，
 * 零就被编成了 0xFFFFFFFF（有符号即 -1）。
 *
 * 规范锚点：E(0)=0、E(-1)=1、E(1)=2、E(INT32_MIN)=0xFFFFFFFF。
 * 所有负数的编码结果都落在 [1, 2^31-1]，最高位为 0，因此“编成无符号
 * 数”之后不会再出现负值；E/D 互为双射。64 位的 p4_zigzag_* 是这个
 * 映射的宽度放大版，两者逐位同构。
 *
 * 性能：一亿/两亿个值要压进 36/72 ms，内存带宽是瓶颈。实现分三层：
 *   1. AVX-512 / AVX2 向量内核，按运行时 CPUID 分派；
 *   2. 大数组用非临时（NT）存储，避免写分配把输入/输出挤进缓存；
 *   3. 大数组按 CPU 数分片并行，每片一个线程。
 * 小数组（不触及内存带宽）走单线程普通存储，避免线程启动开销。
 */

static inline uint32_t zz32_encode_kernel(int32_t v) {
    uint32_t u = (uint32_t)v;
    /* u>>31 对负数为 1、非负为 0；0u - 该值即 0xFFFFFFFF / 0 符号掩码 */
    return (u << 1) ^ (0u - (u >> 31));
}

static inline int32_t zz32_decode_kernel(uint32_t u) {
    return (int32_t)((u >> 1) ^ (0u - (u & 1u)));
}

uint32_t p4_zz32_encode(int32_t v) { return zz32_encode_kernel(v); }
int32_t  p4_zz32_decode(uint32_t u) { return zz32_decode_kernel(u); }

/* 每片执行 (in[lo,hi) -> out[lo,hi))；允许 in == out（逐元素先读后写）。
 * nt 非零表示输出已按 64 字节对齐、且数据量足够大，可用 NT 存储。 */
typedef void (*zz32_range_fn)(const int32_t *in, uint32_t *out,
                              size_t lo, size_t hi, int nt);

static void zz32_encode_scalar_range(const int32_t *in, uint32_t *out,
                                     size_t lo, size_t hi, int nt) {
    (void)nt;
    for (size_t i = lo; i < hi; i++) out[i] = zz32_encode_kernel(in[i]);
}

#if defined(__GNUC__) && (defined(__x86_64__) || defined(__i386__))
#include <immintrin.h>

#define P4_ZZ32_X86 1

/* 8 个 int32/轮：逻辑右移一位 ^ 算术右移 31 位的符号掩码，
 * 与标量内核逐位一致。 */
__attribute__((target("avx2")))
static void zz32_encode_avx2_range(const int32_t *in, uint32_t *out,
                                   size_t lo, size_t hi, int nt) {
    size_t i = lo;
    if (nt) {
        /* NT 存储要求目标地址 64 字节对齐；头部不足一个对齐块的先标量做 */
        while (i < hi && ((uintptr_t)(const void *)(out + i) & 63u) != 0) {
            out[i] = zz32_encode_kernel(in[i]);
            i++;
        }
        for (; i + 8 <= hi; i += 8) {
            __m256i v = _mm256_loadu_si256((const __m256i *)(const void *)(in + i));
            __m256i r = _mm256_xor_si256(_mm256_slli_epi32(v, 1),
                                         _mm256_srai_epi32(v, 31));
            _mm256_stream_si256((__m256i *)(void *)(out + i), r);
        }
        _mm_sfence();
    } else {
        for (; i + 8 <= hi; i += 8) {
            __m256i v = _mm256_loadu_si256((const __m256i *)(const void *)(in + i));
            __m256i r = _mm256_xor_si256(_mm256_slli_epi32(v, 1),
                                         _mm256_srai_epi32(v, 31));
            _mm256_storeu_si256((__m256i *)(void *)(out + i), r);
        }
    }
    for (; i < hi; i++) out[i] = zz32_encode_kernel(in[i]);
}

/* 16 个 int32/轮，逻辑同 AVX2 版本。 */
__attribute__((target("avx512f")))
static void zz32_encode_avx512_range(const int32_t *in, uint32_t *out,
                                     size_t lo, size_t hi, int nt) {
    size_t i = lo;
    if (nt) {
        while (i < hi && ((uintptr_t)(const void *)(out + i) & 63u) != 0) {
            out[i] = zz32_encode_kernel(in[i]);
            i++;
        }
        for (; i + 16 <= hi; i += 16) {
            __m512i v = _mm512_loadu_si512((const void *)(in + i));
            __m512i r = _mm512_xor_si512(_mm512_slli_epi32(v, 1),
                                         _mm512_srai_epi32(v, 31));
            _mm512_stream_si512((__m512i *)(void *)(out + i), r);
        }
        _mm_sfence();
    } else {
        for (; i + 16 <= hi; i += 16) {
            __m512i v = _mm512_loadu_si512((const void *)(in + i));
            __m512i r = _mm512_xor_si512(_mm512_slli_epi32(v, 1),
                                         _mm512_srai_epi32(v, 31));
            _mm512_storeu_si512((void *)(out + i), r);
        }
    }
    for (; i < hi; i++) out[i] = zz32_encode_kernel(in[i]);
}

static int zz32_cpu_level(void) {
    __builtin_cpu_init();
    if (__builtin_cpu_supports("avx512f")) return 5;
    if (__builtin_cpu_supports("avx2")) return 2;
    return 0;
}
#else
static int zz32_cpu_level(void) { return 0; }
#endif

int p4_zz32_fast_path(void) { return zz32_cpu_level(); }

const char *p4_zz32_fast_path_name(void) {
    switch (zz32_cpu_level()) {
    case 5: return "avx512f";
    case 2: return "avx2";
    default: return "scalar";
    }
}

/* ---- 并行：大数组按片分给多个线程 ---- */

/* 低于这个值规模就单线程：线程启动（约 0.2–0.5 ms）比省下的时间还贵，
 * 而且小数组本来就在缓存里。 */
#define ZZ32_THREAD_MIN_VALUES (4u * 1024u * 1024u)
/* NT 存储的启用门槛：输出不足 16 MiB 时数据还在缓存附近，普通存储更快。 */
#define ZZ32_NT_MIN_BYTES (16u * 1024u * 1024u)
#define ZZ32_MAX_THREADS 8

typedef struct {
    const int32_t *in;
    uint32_t *out;
    size_t lo, hi;
    zz32_range_fn fn;
    int nt;
} zz32_job;

static void *zz32_worker(void *arg) {
    zz32_job *j = (zz32_job *)arg;
    j->fn(j->in, j->out, j->lo, j->hi, j->nt);
    return NULL;
}

/* 线程数：CPU 数封顶 ZZ32_MAX_THREADS，且每片至少 1M 个值。
 * 可用环境变量 P4_ZZ32_THREADS 覆盖（1 表示强制单线程）。 */
static unsigned zz32_threads_for(size_t n) {
    const char *env = getenv("P4_ZZ32_THREADS");
    if (env && env[0]) {
        long v = strtol(env, NULL, 10);
        if (v >= 1 && v <= ZZ32_MAX_THREADS) return (unsigned)v;
    }
    if (n < ZZ32_THREAD_MIN_VALUES) return 1;
    long c = sysconf(_SC_NPROCESSORS_ONLN);
    if (c < 1) c = 1;
    if (c > ZZ32_MAX_THREADS) c = ZZ32_MAX_THREADS;
    size_t max_by_chunk = n / (1024u * 1024u);
    if (max_by_chunk < 1) max_by_chunk = 1;
    if ((size_t)c > max_by_chunk) c = (long)max_by_chunk;
    return (unsigned)c;
}

/* 大数组并行编码：按 nt_threads 切片，每片一个线程；建线程失败的片由
 * 当前线程补完，语义不变。 */
static void zz32_encode_parallel(const int32_t *in, uint32_t *out, size_t n,
                                 zz32_range_fn fn, int nt, unsigned nt_threads) {
    pthread_t th[ZZ32_MAX_THREADS];
    zz32_job job[ZZ32_MAX_THREADS];
    int live[ZZ32_MAX_THREADS];
    size_t chunk = (n + nt_threads - 1) / nt_threads;
    chunk = (chunk + 15u) & ~(size_t)15u;

    unsigned slots = 0;
    for (unsigned k = 0; k < nt_threads; k++) {
        size_t lo = (size_t)k * chunk;
        if (lo >= n) break;
        size_t hi = lo + chunk;
        if (hi > n) hi = n;
        job[k] = (zz32_job){in, out, lo, hi, fn, nt};
        if (pthread_create(&th[k], NULL, zz32_worker, &job[k]) == 0) {
            live[k] = 1;
        } else {
            live[k] = 0;
            fn(in, out, lo, hi, nt);   /* 建线程失败：本线程补完这一片 */
        }
        slots++;
    }
    for (unsigned k = 0; k < slots; k++)
        if (live[k]) pthread_join(th[k], NULL);
}

int p4_zz32_encode32_batch(const int32_t *in, uint32_t *out, size_t n) {
    if (n == 0) return 0;
    if (in == NULL || out == NULL) return -1;
    int level = zz32_cpu_level();
    zz32_range_fn fn = zz32_encode_scalar_range;
#if defined(P4_ZZ32_X86)
    if (level >= 5) fn = zz32_encode_avx512_range;
    else if (level >= 2) fn = zz32_encode_avx2_range;
#else
    (void)level;
#endif
    int nt = (level >= 2) && (n >= ZZ32_NT_MIN_BYTES / sizeof(uint32_t));
    unsigned nt_threads = zz32_threads_for(n);
    if (nt_threads <= 1 || n < nt_threads) {
        fn(in, out, 0, n, nt);
    } else {
        zz32_encode_parallel(in, out, n, fn, nt, nt_threads);
    }
    return 0;
}

int p4_zz32_encode32_inplace(uint32_t *buf, size_t n) {
    if (n == 0) return 0;
    if (buf == NULL) return -1;
    return p4_zz32_encode32_batch((const int32_t *)buf, buf, n);
}

int p4_zz32_encode32_batch_scalar(const int32_t *in, uint32_t *out, size_t n) {
    if (n == 0) return 0;
    if (in == NULL || out == NULL) return -1;
    zz32_encode_scalar_range(in, out, 0, n, 0);
    return 0;
}

int p4_zz32_encode32_inplace_scalar(uint32_t *buf, size_t n) {
    if (n == 0) return 0;
    if (buf == NULL) return -1;
    zz32_encode_scalar_range((const int32_t *)buf, buf, 0, n, 0);
    return 0;
}

#if defined(P4_ZZ32_X86)
int p4_zz32_encode32_batch_avx2(const int32_t *in, uint32_t *out, size_t n) {
    if (n == 0) return 0;
    if (in == NULL || out == NULL) return -1;
    zz32_encode_avx2_range(in, out, 0, n, 0);
    return 0;
}

int p4_zz32_encode32_batch_avx512(const int32_t *in, uint32_t *out, size_t n) {
    if (n == 0) return 0;
    if (in == NULL || out == NULL) return -1;
    zz32_encode_avx512_range(in, out, 0, n, 0);
    return 0;
}
#else
int p4_zz32_encode32_batch_avx2(const int32_t *in, uint32_t *out, size_t n) {
    return p4_zz32_encode32_batch_scalar(in, out, n);
}

int p4_zz32_encode32_batch_avx512(const int32_t *in, uint32_t *out, size_t n) {
    return p4_zz32_encode32_batch_scalar(in, out, n);
}
#endif

/* 解码批量接口与 32 位 ZigZag 映射一起放在这里：编码任务的验收要求
 * “解码之后回到原值”，绑定层和测试都直接用它。 */
int p4_zz32_decode32_batch(const uint32_t *in, int32_t *out, size_t n) {
    if (n == 0) return 0;
    if (in == NULL || out == NULL) return -1;
    for (size_t i = 0; i < n; i++) out[i] = zz32_decode_kernel(in[i]);
    return 0;
}
