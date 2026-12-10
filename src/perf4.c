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

/* ---- Base32 (RFC 4648)：AVX2 快路径 + 标量回退，带标准 '=' 填充 ---- */

static const char P4_B32[32] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

#define P4_B32_LEN(n) (((n) + 4) / 5 * 8)

static inline uint64_t p4_bswap64(uint64_t x) {
#if defined(__GNUC__) || defined(__clang__)
    return __builtin_bswap64(x);
#else
    return ((x & 0x00000000000000FFull) << 56) | ((x & 0x000000000000FF00ull) << 40)
         | ((x & 0x0000000000FF0000ull) << 24) | ((x & 0x00000000FF000000ull) << 8)
         | ((x & 0x000000FF00000000ull) >> 8)  | ((x & 0x0000FF0000000000ull) >> 24)
         | ((x & 0x00FF000000000000ull) >> 40) | ((x & 0xFF00000000000000ull) >> 56);
#endif
}

/* 标量路径：编 n 字节（含结尾 '=' 填充），写满 P4_B32_LEN(n) 字节，返回写入长度。 */
static size_t p4_b32_scalar(const uint8_t *in, size_t n, char *out) {
    size_t i = 0, k = 0;
    while (i + 8 <= n) {            /* 一次取 8 字节，消费 5 个 */
        uint64_t v;
        memcpy(&v, in + i, 8);
        v = p4_bswap64(v) >> 24;    /* 低 40 位 = 5 字节大端位流 */
        out[k++] = P4_B32[(v >> 35) & 31u];
        out[k++] = P4_B32[(v >> 30) & 31u];
        out[k++] = P4_B32[(v >> 25) & 31u];
        out[k++] = P4_B32[(v >> 20) & 31u];
        out[k++] = P4_B32[(v >> 15) & 31u];
        out[k++] = P4_B32[(v >> 10) & 31u];
        out[k++] = P4_B32[(v >> 5) & 31u];
        out[k++] = P4_B32[v & 31u];
        i += 5;
    }
    uint32_t acc = 0;
    unsigned bits = 0;
    for (; i < n; i++) {            /* 尾部不足 8 字节：含至多一个整组 + 残组 */
        acc = (acc << 8) | in[i];
        bits += 8;
        while (bits >= 5) {
            out[k++] = P4_B32[(acc >> (bits - 5)) & 31u];
            bits -= 5;
        }
    }
    if (bits) out[k++] = P4_B32[(acc << (5 - bits)) & 31u];
    while (k & 7) out[k++] = '=';
    return k;
}

#if !defined(P4_NO_AVX2) && defined(__x86_64__) && (defined(__GNUC__) || defined(__clang__))
#include <immintrin.h>
#define P4_HAVE_AVX2 1

/* AVX2 路径：每轮 20 字节 -> 32 字符。
 * 载入后按 64 位子道摆成 5 字节大端值，拆出 4 个 10 位字段进 16 位道，
 * 再劈成 5 位索引、pshufb 收集、unpack 恢复顺序，最后无分支翻译成 ASCII。 */
__attribute__((target("avx2")))
static size_t p4_b32_avx2(const uint8_t *in, size_t n, char *out) {
    const __m256i shuf = _mm256_setr_epi8(
        4, 3, 2, 1, 0, -128, -128, -128, 9, 8, 7, 6, 5, -128, -128, -128,
        4, 3, 2, 1, 0, -128, -128, -128, 9, 8, 7, 6, 5, -128, -128, -128);
    const __m256i pack = _mm256_setr_epi8(
        0, 2, 4, 6, 8, 10, 12, 14, -128, -128, -128, -128, -128, -128, -128, -128,
        0, 2, 4, 6, 8, 10, 12, 14, -128, -128, -128, -128, -128, -128, -128, -128);
    const __m256i m10 = _mm256_set1_epi64x(0x03FF);  /* 整道掩码：只留低 10 位 */
    const __m256i m5  = _mm256_set1_epi16(0x001F);
    const __m256i c25 = _mm256_set1_epi8(25);
    const __m256i cA  = _mm256_set1_epi8('A');
    const __m256i c29 = _mm256_set1_epi8(0x29);   /* 'A' 与 '2'-26 的差 */
    size_t i = 0, k = 0;
    for (; i + 26 <= n; i += 20) {    /* 读到 i+25，消费 20 */
        __m256i v = _mm256_inserti128_si256(
            _mm256_castsi128_si256(_mm_loadu_si128((const __m128i *)(in + i))),
            _mm_loadu_si128((const __m128i *)(in + i + 10)), 1);
        v = _mm256_shuffle_epi8(v, shuf);        /* 每 64 位道：5 字节大端值 */
        __m256i f0 = _mm256_and_si256(_mm256_srli_epi64(v, 30), m10);
        __m256i f1 = _mm256_and_si256(_mm256_srli_epi64(v, 20), m10);
        __m256i f2 = _mm256_and_si256(_mm256_srli_epi64(v, 10), m10);
        __m256i f3 = _mm256_and_si256(v, m10);
        __m256i t = _mm256_or_si256(
            _mm256_or_si256(f0, _mm256_slli_epi64(f1, 16)),
            _mm256_or_si256(_mm256_slli_epi64(f2, 32), _mm256_slli_epi64(f3, 48)));
        __m256i lo5 = _mm256_and_si256(t, m5);                      /* 奇数位索引 */
        __m256i hi5 = _mm256_and_si256(_mm256_srli_epi16(t, 5), m5);/* 偶数位索引 */
        __m256i lo8 = _mm256_shuffle_epi8(lo5, pack);
        __m256i hi8 = _mm256_shuffle_epi8(hi5, pack);
        __m256i idx = _mm256_unpacklo_epi8(hi8, lo8);  /* 32 个 5 位索引，已按序 */
        /* idx<26 -> 'A'+idx；idx>=26 -> '2'+(idx-26) = idx+0x41-0x29 */
        __m256i adj = _mm256_and_si256(_mm256_cmpgt_epi8(idx, c25), c29);
        _mm256_storeu_si256((__m256i *)(out + k),
                            _mm256_sub_epi8(_mm256_add_epi8(idx, cA), adj));
        k += 32;
    }
    return k + p4_b32_scalar(in + i, n - i, out + k);
}
#endif

size_t p4_base32_encode(const uint8_t *in, size_t n, char *out, size_t cap) {
    size_t need = P4_B32_LEN(n);
    if (cap < need) return 0;       /* 容量不足：一字节不写 */
#if P4_HAVE_AVX2
    if (__builtin_cpu_supports("avx2")) p4_b32_avx2(in, n, out);
    else p4_b32_scalar(in, n, out);
#else
    p4_b32_scalar(in, n, out);
#endif
    if (cap > need) out[need] = 0;
    return need;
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
