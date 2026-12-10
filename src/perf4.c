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

/* ---- 批量 zigzag：整批连续缓冲一次进出，热循环按 CPU 能力分派 ---- */

/* 标量内核：编码 = (v << 1) ^ (v >> 63)；解码 = 算术右移 1 位再减最低位，
 * 两者都是移位/异或/减，无分支、无数据依赖的分派。按 8 路展开，
 * 让编译器把 8 个独立的移位-异或链排进流水线。 */
static void zz_encode_scalar(const int64_t *in, size_t n, int64_t *out) {
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        int64_t v0 = in[i + 0], v1 = in[i + 1], v2 = in[i + 2], v3 = in[i + 3];
        int64_t v4 = in[i + 4], v5 = in[i + 5], v6 = in[i + 6], v7 = in[i + 7];
        out[i + 0] = (int64_t)(((uint64_t)v0 << 1) ^ (uint64_t)(v0 >> 63));
        out[i + 1] = (int64_t)(((uint64_t)v1 << 1) ^ (uint64_t)(v1 >> 63));
        out[i + 2] = (int64_t)(((uint64_t)v2 << 1) ^ (uint64_t)(v2 >> 63));
        out[i + 3] = (int64_t)(((uint64_t)v3 << 1) ^ (uint64_t)(v3 >> 63));
        out[i + 4] = (int64_t)(((uint64_t)v4 << 1) ^ (uint64_t)(v4 >> 63));
        out[i + 5] = (int64_t)(((uint64_t)v5 << 1) ^ (uint64_t)(v5 >> 63));
        out[i + 6] = (int64_t)(((uint64_t)v6 << 1) ^ (uint64_t)(v6 >> 63));
        out[i + 7] = (int64_t)(((uint64_t)v7 << 1) ^ (uint64_t)(v7 >> 63));
    }
    for (; i < n; i++) {
        int64_t v = in[i];
        out[i] = (int64_t)(((uint64_t)v << 1) ^ (uint64_t)(v >> 63));
    }
}

static void zz_decode_scalar(const int64_t *in, size_t n, int64_t *out) {
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        for (int k = 0; k < 8; k++) {
            uint64_t u = (uint64_t)in[i + (size_t)k];
            out[i + (size_t)k] = (int64_t)((u >> 1) ^ (~(u & 1u) + 1u));
        }
    }
    for (; i < n; i++) {
        uint64_t u = (uint64_t)in[i];
        out[i] = (int64_t)((u >> 1) ^ (~(u & 1u) + 1u));
    }
}

#if defined(__GNUC__) && (defined(__x86_64__) || defined(__i386__))
/* AVX2 内核：一条 vpsllq/vpsraq 处理 4 个 64 位整数，两路展开凑 8 个。
 * 用内联汇编而非 intrinsics，generic -O2 也能编出真正的 ymm 指令；
 * 每个循环块自带 vpcmpeqd 生成全 1 掩码，不跨 asm 块依赖寄存器内容。 */

static void zz_encode_avx2(const int64_t *in, size_t n, int64_t *out) {
    size_t i = 0;
    for (; i + 16 <= n; i += 16) {
        __asm__ volatile(
            "vmovdqu (%[s]), %%ymm0\n\t"
            "vmovdqu 32(%[s]), %%ymm3\n\t"
            "vpsllq $1, %%ymm0, %%ymm1\n\t"
            "vpsllq $1, %%ymm3, %%ymm4\n\t"
            "vpsraq $63, %%ymm0, %%ymm2\n\t"
            "vpsraq $63, %%ymm3, %%ymm5\n\t"
            "vpxor %%ymm2, %%ymm1, %%ymm1\n\t"
            "vpxor %%ymm5, %%ymm4, %%ymm4\n\t"
            "vmovdqu %%ymm1, (%[d])\n\t"
            "vmovdqu %%ymm4, 32(%[d])\n\t"
            :
            : [s] "r" (in + i), [d] "r" (out + i)
            : "ymm0", "ymm1", "ymm2", "ymm3", "ymm4", "ymm5", "memory");
    }
    for (; i + 8 <= n; i += 8) {
        __asm__ volatile(
            "vmovdqu (%[s]), %%ymm0\n\t"
            "vpsllq $1, %%ymm0, %%ymm1\n\t"
            "vpsraq $63, %%ymm0, %%ymm2\n\t"
            "vpxor %%ymm2, %%ymm1, %%ymm1\n\t"
            "vmovdqu %%ymm1, (%[d])\n\t"
            :
            : [s] "r" (in + i), [d] "r" (out + i)
            : "ymm0", "ymm1", "ymm2", "memory");
    }
    __asm__ volatile("vzeroupper" ::: "ymm0", "ymm1", "ymm2", "ymm3",
                                     "ymm4", "ymm5");
    for (; i < n; i++)
        out[i] = (int64_t)(((uint64_t)in[i] << 1) ^ (uint64_t)(in[i] >> 63));
}

static void zz_decode_avx2(const int64_t *in, size_t n, int64_t *out) {
    size_t i = 0;
    for (; i + 16 <= n; i += 16) {
        __asm__ volatile(
            "vmovdqu (%[s]), %%ymm0\n\t"
            "vmovdqu 32(%[s]), %%ymm3\n\t"
            "vpsrlq $1, %%ymm0, %%ymm1\n\t"
            "vpsrlq $1, %%ymm3, %%ymm4\n\t"
            "vpcmpeqd %%ymm6, %%ymm6, %%ymm6\n\t"
            "vpand %%ymm6, %%ymm0, %%ymm2\n\t"
            "vpand %%ymm6, %%ymm3, %%ymm5\n\t"
            "vpsubq %%ymm2, %%ymm1, %%ymm1\n\t"
            "vpsubq %%ymm5, %%ymm4, %%ymm4\n\t"
            "vmovdqu %%ymm1, (%[d])\n\t"
            "vmovdqu %%ymm4, 32(%[d])\n\t"
            :
            : [s] "r" (in + i), [d] "r" (out + i)
            : "ymm0", "ymm1", "ymm2", "ymm3", "ymm4", "ymm5", "ymm6", "memory");
    }
    for (; i + 8 <= n; i += 8) {
        __asm__ volatile(
            "vmovdqu (%[s]), %%ymm0\n\t"
            "vpsrlq $1, %%ymm0, %%ymm1\n\t"
            "vpcmpeqd %%ymm6, %%ymm6, %%ymm6\n\t"
            "vpand %%ymm6, %%ymm0, %%ymm2\n\t"
            "vpsubq %%ymm2, %%ymm1, %%ymm1\n\t"
            "vmovdqu %%ymm1, (%[d])\n\t"
            :
            : [s] "r" (in + i), [d] "r" (out + i)
            : "ymm0", "ymm1", "ymm2", "ymm6", "memory");
    }
    __asm__ volatile("vzeroupper" ::: "ymm0", "ymm1", "ymm2", "ymm3",
                                     "ymm4", "ymm5", "ymm6");
    for (; i < n; i++) {
        uint64_t u = (uint64_t)in[i];
        out[i] = (int64_t)((u >> 1) ^ (~(u & 1u) + 1u));
    }
}

#define P4_HAVE_AVX2 1
#endif

static void (*zz_encode_fn)(const int64_t *, size_t, int64_t *) = zz_encode_scalar;
static void (*zz_decode_fn)(const int64_t *, size_t, int64_t *) = zz_decode_scalar;
static int zz_kernel_ready = 0;
static const char *zz_kernel_name = "scalar";

/* 只探测一次：CPU 有 AVX2 且操作系统已开 YMM 状态才用向量内核。
 * 直接读 CPUID：leaf 1 的 AVX(28)/OSXSAVE(27)，leaf 7.0 EBX 的 AVX2(5)，
 * 再用 XGETBV 确认 XCR0 的 XMM(1)/YMM(2) 两位。任何一步不满足都走标量，
 * 避免在没开 AVX 的虚拟机里执行 ymm 指令触发 #UD。 */
static int zz_cpu_has_avx2(void) {
#if defined(__x86_64__) || defined(__i386__)
    unsigned a, b, c, d;
    __asm__ volatile("cpuid" : "=a"(a), "=b"(b), "=c"(c), "=d"(d) : "a"(1u), "c"(0u));
    if ((c & ((1u << 27) | (1u << 28))) != ((1u << 27) | (1u << 28)))
        return 0;                        /* 无 AVX，或无 OSXSAVE */
    unsigned max_leaf;
    __asm__ volatile("cpuid" : "=a"(max_leaf), "=b"(b), "=c"(c), "=d"(d) : "a"(0u));
    if (max_leaf < 7) return 0;
    __asm__ volatile("cpuid" : "=a"(a), "=b"(b), "=c"(c), "=d"(d) : "a"(7u), "c"(0u));
    if (!(b & (1u << 5))) return 0;      /* 无 AVX2 */
    __asm__ volatile("xgetbv" : "=a"(a), "=d"(d) : "c"(0u));
    return (a & 6u) == 6u;               /* XMM + YMM 都已开启 */
#else
    return 0;
#endif
}

static void zz_kernel_init(void) {
    if (zz_kernel_ready) return;
#ifdef P4_HAVE_AVX2
#if defined(__GNUC__)
    if (zz_cpu_has_avx2()) {
        zz_encode_fn = zz_encode_avx2;
        zz_decode_fn = zz_decode_avx2;
        zz_kernel_name = "avx2";
    }
#endif
#endif
    zz_kernel_ready = 1;
}

const char *p4_zigzag_kernel(void) {
    zz_kernel_init();
    return zz_kernel_name;
}

/* 批量编码：in 可指向 out 本身（原地），逐元素无交叉依赖。
 * 返回编出的整数个数（= n），0 表示调用参数非法或未探测到内核。 */
size_t p4_zigzag_encode_batch(int64_t *in, size_t n, int64_t *out) {
    if (!in || !out) return 0;
    zz_kernel_init();
    zz_encode_fn(in, n, out);
    return n;
}

size_t p4_zigzag_decode_batch(int64_t *in, size_t n, int64_t *out) {
    if (!in || !out) return 0;
    zz_kernel_init();
    zz_decode_fn(in, n, out);
    return n;
}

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
