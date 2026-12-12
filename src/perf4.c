#include "perf4.h"
#include <string.h>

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

/* ================= 32 位 ZigZag：无符号解码回有符号（性能验收） =================
 *
 * 题面现象（旧的朴素解码）：正数解回来对、负数解回来是正、0 解回来是 -1。
 * 根因是 ZigZag 解码必须按最低位补上“符号掩码”：
 *     D(u) = (u >> 1) ^ (0 - (u & 1))
 * 漏掉最后那个异或掩码（或把掩码算反）时，偶数值分支近似 u>>1，
 * 于是编码成奇数的负数全部落到非负区间；而掩码写错时 u=0 也会被
 * 异或成 0xFFFFFFFF，经 int32 重解释就是 -1。
 *
 * 本实现给出与 64 位 p4_zigzag_* 同构的 32 位规范映射，并提供
 * 标量展开内核与 x86 AVX2 / AVX-512 运行时分派的整批解码，
 * 一次 C 调用处理上亿个值，避免逐条 ctypes 封送。
 */

static inline uint32_t zz32_encode_kernel(int32_t v) {
    uint32_t u = (uint32_t)v;
    /* u>>31 对负数为 1、正数为 0；0u - 该值即 0xFFFFFFFF / 0 符号掩码 */
    return (u << 1) ^ (0u - (u >> 31));
}

static inline int32_t zz32_decode_kernel(uint32_t u) {
    uint32_t r = (u >> 1) ^ (0u - (u & 1u));
    return (int32_t)r;
}

uint32_t p4_zz32_encode(int32_t v) { return zz32_encode_kernel(v); }
int32_t  p4_zz32_decode(uint32_t u) { return zz32_decode_kernel(u); }

int p4_zz32_encode32_batch_scalar(const int32_t *in, uint32_t *out, size_t n) {
    if (n == 0) return 0;
    if (in == NULL || out == NULL) return -1;
    size_t i = 0;
    for (; i + 4 <= n; i += 4) {
        out[i]     = zz32_encode_kernel(in[i]);
        out[i + 1] = zz32_encode_kernel(in[i + 1]);
        out[i + 2] = zz32_encode_kernel(in[i + 2]);
        out[i + 3] = zz32_encode_kernel(in[i + 3]);
    }
    for (; i < n; i++) out[i] = zz32_encode_kernel(in[i]);
    return 0;
}

int p4_zz32_decode32_batch_scalar(const uint32_t *in, int32_t *out, size_t n) {
    if (n == 0) return 0;
    if (in == NULL || out == NULL) return -1;
    size_t i = 0;
    for (; i + 4 <= n; i += 4) {
        out[i]     = zz32_decode_kernel(in[i]);
        out[i + 1] = zz32_decode_kernel(in[i + 1]);
        out[i + 2] = zz32_decode_kernel(in[i + 2]);
        out[i + 3] = zz32_decode_kernel(in[i + 3]);
    }
    for (; i < n; i++) out[i] = zz32_decode_kernel(in[i]);
    return 0;
}

int p4_zz32_decode32_inplace(uint32_t *buf, size_t n) {
    if (n == 0) return 0;
    if (buf == NULL) return -1;
    size_t i = 0;
    for (; i + 4 <= n; i += 4) {
        buf[i]     = (uint32_t)zz32_decode_kernel(buf[i]);
        buf[i + 1] = (uint32_t)zz32_decode_kernel(buf[i + 1]);
        buf[i + 2] = (uint32_t)zz32_decode_kernel(buf[i + 2]);
        buf[i + 3] = (uint32_t)zz32_decode_kernel(buf[i + 3]);
    }
    for (; i < n; i++) buf[i] = (uint32_t)zz32_decode_kernel(buf[i]);
    return 0;
}

#if defined(__GNUC__) && (defined(__x86_64__) || defined(__i386__))
#include <immintrin.h>

/* 每条向量指令做 8 个 uint32：
 *   s    = u >> 1
 *   mask = 0 - (u & 1)   （偶 0x00000000 / 奇 0xFFFFFFFF）
 *   r    = s ^ mask
 * 与标量内核逐位一致。
 *
 * 通用缓冲（例如 Python array('I') 的用户指针常为 mmap 基址 +16，
 * 模 32/64 余 16）未必向量对齐：先用标量前缀把【输出】抬到向量
 * 对齐边界，再整段用对齐 MOVNT 流式存储（顺序写、绕过 RFO）；
 * 输入一律 loadu（对齐与否都安全），末尾不足一个向量走标量。 */
__attribute__((target("avx2")))
int p4_zz32_decode32_batch_avx2(const uint32_t *in, int32_t *out, size_t n) {
    if (n == 0) return 0;
    if (in == NULL || out == NULL) return -1;
    const __m256i one = _mm256_set1_epi32(1);
    const __m256i zero = _mm256_setzero_si256();
    size_t i = 0;
    size_t pad = (size_t)((~(uintptr_t)out + 1) & (uintptr_t)31) / sizeof(uint32_t);
    if (pad > n) pad = n;
    for (; i < pad; i++) out[i] = zz32_decode_kernel(in[i]);
    for (; i + 8 <= n; i += 8) {
        __m256i v = _mm256_loadu_si256((const __m256i *)(const void *)(in + i));
        __m256i s = _mm256_srli_epi32(v, 1);
        __m256i odd = _mm256_and_si256(v, one);
        __m256i mask = _mm256_sub_epi32(zero, odd);
        __m256i r = _mm256_xor_si256(s, mask);
        _mm256_stream_si256((__m256i *)(void *)(out + i), r);
    }
    _mm_sfence();
    for (; i < n; i++) out[i] = zz32_decode_kernel(in[i]);
    return 0;
}

/* 16 个 uint32/轮，逻辑与 AVX2 版本相同；Zen 上虽可能双泵 256 位，
 * 指令数更少、前端压力更低。前缀把输出抬到 64 字节边界后用 512 位
 * 对齐流式存储。 */
__attribute__((target("avx512f")))
int p4_zz32_decode32_batch_avx512(const uint32_t *in, int32_t *out, size_t n) {
    if (n == 0) return 0;
    if (in == NULL || out == NULL) return -1;
    const __m512i one = _mm512_set1_epi32(1);
    const __m512i zero = _mm512_setzero_si512();
    size_t i = 0;
    size_t pad = (size_t)((~(uintptr_t)out + 1) & (uintptr_t)63) / sizeof(uint32_t);
    if (pad > n) pad = n;
    for (; i < pad; i++) out[i] = zz32_decode_kernel(in[i]);
    for (; i + 16 <= n; i += 16) {
        __m512i v = _mm512_loadu_si512((const void *)(in + i));
        __m512i s = _mm512_srli_epi32(v, 1);
        __m512i odd = _mm512_and_si512(v, one);
        __m512i mask = _mm512_sub_epi32(zero, odd);
        __m512i r = _mm512_xor_si512(s, mask);
        _mm512_stream_si512((void *)(out + i), r);
    }
    _mm_sfence();
    for (; i < n; i++) out[i] = zz32_decode_kernel(in[i]);
    return 0;
}

static int zz32_cpu_level(void) {
    __builtin_cpu_init();
    if (__builtin_cpu_supports("avx512f")) return 5;
    if (__builtin_cpu_supports("avx2")) return 2;
    return 0;
}
#else
int p4_zz32_decode32_batch_avx2(const uint32_t *in, int32_t *out, size_t n) {
    return p4_zz32_decode32_batch_scalar(in, out, n);
}
int p4_zz32_decode32_batch_avx512(const uint32_t *in, int32_t *out, size_t n) {
    return p4_zz32_decode32_batch_scalar(in, out, n);
}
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

int p4_zz32_decode32_batch(const uint32_t *in, int32_t *out, size_t n) {
    int level = zz32_cpu_level();
    if (level >= 5) return p4_zz32_decode32_batch_avx512(in, out, n);
    if (level >= 2) return p4_zz32_decode32_batch_avx2(in, out, n);
    return p4_zz32_decode32_batch_scalar(in, out, n);
}

int p4_zz32_encode32_batch(const int32_t *in, uint32_t *out, size_t n) {
    /* 编码侧门槛未作要求，标量展开已足够（与解码标量同量级） */
    return p4_zz32_encode32_batch_scalar(in, out, n);
}
