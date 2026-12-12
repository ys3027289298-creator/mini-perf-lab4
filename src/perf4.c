#include "perf4.h"
#include <stdlib.h>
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

/* ================= 位图 PEXT 压缩 ================= */

#if defined(__x86_64__) || defined(__i386__)
#include <immintrin.h>

__attribute__((target("bmi2")))
static uint64_t pext64_hw(uint64_t x, uint64_t m) {
    return _pext_u64(x, m);
}
static int has_bmi2(void) { return __builtin_cpu_supports("bmi2"); }
#else
static uint64_t pext64_hw(uint64_t x, uint64_t m) { (void)x; (void)m; return 0; }
static int has_bmi2(void) { return 0; }
#endif

/* PEXT 查找表（软件路径与尾块共用）：
 *   pext_cnt[m]       = popcount(m)
 *   pext_val[m*256+d] = 把 d 中 m 为 1 的位按 LSB 顺序压紧后的 8 位结果
 * 64K 项、首次调用一次性建好，之后全程 L1 命中。 */
static uint8_t pext_val[256 * 256];
static uint8_t pext_cnt[256];
static int pext_tables_ready = 0;
static void pext_init_tables(void) {
    if (pext_tables_ready) return;
    for (unsigned m = 0; m < 256; m++) {
        unsigned k = 0;
        for (unsigned i = 0; i < 8; i++)
            if (m & (1u << i)) k++;
        pext_cnt[m] = (uint8_t)k;
        for (unsigned d = 0; d < 256; d++) {
            uint8_t v = 0;
            unsigned c = 0;
            for (unsigned i = 0; i < 8; i++)
                if (m & (1u << i)) { v |= (uint8_t)(((d >> i) & 1u) << c); c++; }
            pext_val[m * 256 + d] = v;
        }
    }
    pext_tables_ready = 1;
}

/* 流式落盘：把宽度 c(0..64) 的值 p 写到 out 的第 obit 位（LSB 顺序）。
 * 最多触达两个 8 字节字；用读-改-写保证同字节内其余位不被破坏。
 * 拼接必须在 128 位里做：sh+c 可达 127，纯 64 位移位会触发 UB。
 * 调用方负责保证写出范围在缓冲内。 */
static inline void emit_bits(uint8_t *out, size_t obit, uint64_t p, unsigned c) {
    if (c == 0) return;
    size_t byte = obit >> 3;
    unsigned sh = (unsigned)(obit & 7u);
    unsigned __int128 v = (unsigned __int128)p << sh;
    uint64_t lo = (uint64_t)v;
    uint64_t hi = (uint64_t)(v >> 64);
    uint64_t old0, old1 = 0;
    memcpy(&old0, out + byte, 8);
    if (hi) memcpy(&old1, out + byte + 8, 8);
    old0 |= lo;
    old1 |= hi;
    memcpy(out + byte, &old0, 8);
    if (hi) memcpy(out + byte + 8, &old1, 8);
}

/* 逐位安全落盘：只碰 (obit..obit+c-1) 实际覆盖到的字节，绝不越界，
 * 供输入末端的不足 64 位尾块使用。 */
static inline void emit_bits_safe(uint8_t *out, size_t obit,
                                  uint64_t p, unsigned c) {
    for (unsigned i = 0; i < c; i++)
        if (p & (1ull << i))
            out[(obit + i) >> 3] |= (uint8_t)(1u << ((obit + i) & 7u));
}

/* 软件回退：逐字节查表，全部走安全落盘，天然兼容任意长度与 in-place。 */
static size_t pext_soft(const uint8_t *data, const uint8_t *mask,
                        uint8_t *out, size_t nbits) {
    size_t bytes = (nbits + 7) / 8;
    memset(out, 0, bytes);

    size_t obit = 0;
    size_t ones = 0;
    unsigned tail = (unsigned)(nbits & 7u);
    uint8_t valid = tail ? (uint8_t)((1u << tail) - 1u) : 0xFFu;

    for (size_t i = 0; i < bytes; i++) {
        uint8_t mb = (i + 1 == bytes && tail) ? (uint8_t)(mask[i] & valid)
                                              : mask[i];
        uint8_t db = (i + 1 == bytes && tail) ? (uint8_t)(data[i] & valid)
                                              : data[i];
        unsigned c = pext_cnt[mb];
        emit_bits_safe(out, obit, pext_val[mb * 256u + db], c);
        obit += c;
        ones += c;
    }
    return ones;
}

/* 硬件快速路径：完整 64 位块走 BMI2 pext + 8 字节流式写；
 * 末尾不足 64 位的尾块逐字节查表、安全落盘。 */
static size_t pext_fast(const uint8_t *data, const uint8_t *mask,
                        uint8_t *out, size_t nbits) {
    size_t bytes = (nbits + 7) / 8;
    memset(out, 0, bytes);

    size_t full = nbits / 64;          /* 完整 64 位块数 */
    size_t obit = 0;
    size_t ones = 0;

    for (size_t w = 0; w < full; w++) {
        uint64_t d, m;
        size_t off = w * 8;
        memcpy(&d, data + off, 8);
        memcpy(&m, mask + off, 8);
        unsigned c = (unsigned)__builtin_popcountll(m);
        /* 界内保证：本块写出的最高位 < obit+64 <= (w+1)*64，
         * 对应字节 <= (w+1)*8-1 < full*8 <= bytes。 */
        emit_bits(out, obit, pext64_hw(d, m), c);
        obit += c;
        ones += c;
    }
    /* 尾块：剩余 0..63 位。先把尾字节读进来并按有效位截断，
     * 再逐字节查表、安全落盘（绝不读入有效范围之外的位）。 */
    size_t tail = nbits - full * 64;
    if (tail) {
        size_t base = full * 8;
        unsigned tb = (unsigned)((tail + 7) / 8);
        unsigned rem = (unsigned)(tail & 7u);
        for (unsigned j = 0; j < tb; j++) {
            uint8_t mb = mask[base + j];
            uint8_t db = data[base + j];
            if (j + 1 == tb && rem) {        /* 最后一个部分字节：截掉无效位 */
                uint8_t valid = (uint8_t)((1u << rem) - 1u);
                mb &= valid;
                db &= valid;
            }
            unsigned c = pext_cnt[mb];
            emit_bits_safe(out, obit, pext_val[mb * 256u + db], c);
            obit += c;
            ones += c;
        }
    }
    return ones;
}

/* 判断 [p, p+len) 与输出缓冲 [out, out+len) 是否重叠 */
static int overlaps(const uint8_t *p, const uint8_t *out, size_t len) {
    return p < out + len && out < p + len;
}

size_t p4_bitmap_pext(const uint8_t *data, const uint8_t *mask,
                      uint8_t *out, size_t nbits) {
    if (nbits == 0) return 0;
    pext_init_tables();

    size_t bytes = (nbits + 7) / 8;
    int alias_d = overlaps(data, out, bytes);
    int alias_m = overlaps(mask, out, bytes);

    /* 无别名：直接走，零额外开销 */
    if (!alias_d && !alias_m) {
        if (has_bmi2()) return pext_fast(data, mask, out, nbits);
        return pext_soft(data, mask, out, nbits);
    }

    /* 有别名：复制受影响的输入，输出先进临时缓冲，完成后拷回 out */
    uint8_t *dbuf = NULL, *mbuf = NULL, *obuf = NULL;
    if (alias_d) { dbuf = (uint8_t *)malloc(bytes); if (!dbuf) return 0; memcpy(dbuf, data, bytes); }
    if (alias_m) { mbuf = (uint8_t *)malloc(bytes); if (!mbuf) { free(dbuf); return 0; } memcpy(mbuf, mask, bytes); }
    obuf = (uint8_t *)malloc(bytes);
    if (!obuf) { free(dbuf); free(mbuf); return 0; }

    const uint8_t *d2 = alias_d ? dbuf : data;
    const uint8_t *m2 = alias_m ? mbuf : mask;
    size_t ones = has_bmi2() ? pext_fast(d2, m2, obuf, nbits)
                             : pext_soft(d2, m2, obuf, nbits);
    memcpy(out, obuf, bytes);
    free(dbuf); free(mbuf); free(obuf);
    return ones;
}
