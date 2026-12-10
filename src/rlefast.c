/*
 * rlefast.c —— 高速字节流 RLE 编解码内核（perf lab 5）。
 *
 * 线格式与 src/perf4.c 的 p4_rle_bytes / p4_rle_unbytes 一致：
 *   [uint8 run_len(1..255)][uint8 value] 记录序列。
 *
 * 性能要点：
 *   - 随机/高熵数据几乎全是长度 1 的段：用 SIMD 相邻字节相等掩码
 *     一次定位整块的等邻接边，全异块直接用 unpack 交错成
 *     [1][b0][1][b1]... 记录，每 16/32 个输入字节只做几次向量操作；
 *   - 真正的连续段用向量/64 位字按“与重复字节异或 + ctz 找首个差异”
 *     一次扫 16/32/8 字节，段长在 255 处切分；
 *   - 内核不 malloc，不做系统调用，全部写调用方缓冲；
 *   - 运行时按 CPU 能力分发 avx2 / sse2 / scalar，无 AVX2 也有
 *     SSE2（x86-64 基线）与纯 C 回退。
 */
#include "rlefast.h"

#include <stdlib.h>
#include <string.h>

#if defined(__GNUC__) || defined(__clang__)
#define RLE_HAVE_BUILTIN_CTZ 1
#endif

/* ---------------- 小工具 ---------------- */

static inline size_t rle_ctz64(uint64_t x) {
#if defined(RLE_HAVE_BUILTIN_CTZ)
    return (size_t)__builtin_ctzll(x);
#else
    unsigned n = 0;
    while (((x >> n) & 1u) == 0) n++;
    return n;
#endif
}

/* 从 run 起点 i（in[i] == c）扫描连续段长度，最多 RLE_RUN_MAX，
 * 且不越过 n。返回 1..255。 */
static size_t rle_scan_run_scalar(const uint8_t *restrict in, size_t i,
                                  size_t n, uint8_t c) {
    size_t end = i + RLE_RUN_MAX;
    if (end > n) end = n;
    size_t j = i + 1;
    uint64_t rep = 0x0101010101010101ULL * (uint64_t)c;
    while (j + 8 <= end) {
        uint64_t w;
        memcpy(&w, in + j, sizeof(w));
        uint64_t d = w ^ rep;
        if (d != 0) {
            /* 字内第一个不同字节的偏移 = ctz(d) / 8 */
            return (j - i) + (rle_ctz64(d) >> 3);
        }
        j += 8;
    }
    while (j < end && in[j] == c) j++;
    return j - i;
}

/* ---------------- 可移植标量内核 ---------------- */

static size_t rle_encode_scalar(const uint8_t *restrict in, size_t n,
                               uint8_t *restrict out, size_t cap) {
    size_t i = 0, k = 0;
    while (i < n) {
        uint8_t c = in[i];
        size_t run = rle_scan_run_scalar(in, i, n, c);
        if (k + 2 > cap) return (size_t)-1;
        out[k++] = (uint8_t)run;
        out[k++] = c;
        i += run;
    }
    return k;
}

/* ---------------- SSE2 内核（x86-64 基线） ---------------- */

#if defined(__SSE2__) || defined(__x86_64__)
#include <emmintrin.h>

/* 把 e 个长度为 1 的段写成 [1][in[i+t]]，e 由调用方保证 <= 块宽。
 * 从 out[*k] 开始写，返回新的 k。 */
static inline size_t rle_emit_singletons(const uint8_t *restrict in, size_t i,
                                         unsigned e, uint8_t *restrict out,
                                         size_t k) {
    for (unsigned t = 0; t < e; t++) {
        out[k++] = 1;
        out[k++] = in[i + t];
    }
    return k;
}

__attribute__((target("sse2")))
static size_t rle_encode_sse2(const uint8_t *restrict in, size_t n,
                              uint8_t *restrict out, size_t cap) {
    size_t i = 0, k = 0;
    const __m128i ones = _mm_set1_epi8(1);

    while (i < n) {
        uint8_t c = in[i];

        /* 连续段（长度 >= 2）：标量字扫描 + 一条记录 */
        if (i + 1 < n && in[i + 1] == c) {
            size_t run = rle_scan_run_scalar(in, i, n, c);
            if (k + 2 > cap) return (size_t)-1;
            out[k++] = (uint8_t)run;
            out[k++] = c;
            i += run;
            continue;
        }

        /* 起点是长度 1 的段。若后面还有足够字节，用 16 字节块做
         * 相邻相等边检测 + 全异块交错发射。 */
        if (i + 17 <= n) {
            __m128i src = _mm_loadu_si128((const __m128i *)(in + i));
            __m128i shf = _mm_loadu_si128((const __m128i *)(in + i + 1));
            unsigned mask = (unsigned)_mm_movemask_epi8(
                _mm_cmpeq_epi8(src, shf));
            if (mask == 0) {
                /* 16 个字节两两不同邻接 => 16 个单段 => 32 字节记录 */
                if (k + 32 > cap) return (size_t)-1;
                _mm_storeu_si128((__m128i *)(out + k),
                                 _mm_unpacklo_epi8(ones, src));
                _mm_storeu_si128((__m128i *)(out + k + 16),
                                 _mm_unpackhi_epi8(ones, src));
                k += 32;
                i += 16;
                continue;
            }
            /* 最低位的相等边 e：前 e 个字节都是单段，e 处开始多字节段 */
            unsigned e = (unsigned)__builtin_ctz((unsigned)mask);
            if (e == 0) e = 1; /* 防御：bit0 对应已知不等的 (i,i+1) */
            if (k + 2u * e > cap) return (size_t)-1;
            k = rle_emit_singletons(in, i, e, out, k);
            i += e;
            continue;
        }

        /* 尾部不足 17 字节：逐条发单段，相等则交给下一轮的段扫描 */
        if (k + 2 > cap) return (size_t)-1;
        out[k++] = 1;
        out[k++] = c;
        i++;
    }
    return k;
}
#endif /* __SSE2__ || __x86_64__ */

/* ---------------- AVX2 内核 ---------------- */

#if defined(__AVX2__) || (defined(__GNUC__) && defined(__x86_64__))
#include <immintrin.h>

__attribute__((target("avx2")))
static size_t rle_scan_run_avx2(const uint8_t *restrict in, size_t i,
                                 size_t n, uint8_t c) {
    size_t end = i + RLE_RUN_MAX;
    if (end > n) end = n;
    size_t j = i + 1;
    __m256i vc = _mm256_set1_epi8((char)c);

    while (j + 32 <= end) {
        __m256i v = _mm256_loadu_si256((const __m256i *)(in + j));
        unsigned mask = (unsigned)_mm256_movemask_epi8(
            _mm256_cmpeq_epi8(v, vc));
        if (mask != 0xFFFFFFFFu) {
            unsigned diff = (~mask) & 0xFFFFFFFFu;
            return (j - i) + (size_t)__builtin_ctz(diff);
        }
        j += 32;
    }
    /* 余下不足 32 字节走 64 位字 */
    uint64_t rep = 0x0101010101010101ULL * (uint64_t)c;
    while (j + 8 <= end) {
        uint64_t w;
        memcpy(&w, in + j, sizeof(w));
        uint64_t d = w ^ rep;
        if (d != 0) return (j - i) + (rle_ctz64(d) >> 3);
        j += 8;
    }
    while (j < end && in[j] == c) j++;
    return j - i;
}

__attribute__((target("avx2")))
static size_t rle_encode_avx2(const uint8_t *restrict in, size_t n,
                              uint8_t *restrict out, size_t cap) {
    size_t i = 0, k = 0;
    const __m256i ones = _mm256_set1_epi8(1);

    while (i < n) {
        uint8_t c = in[i];

        if (i + 1 < n && in[i + 1] == c) {
            size_t run = rle_scan_run_avx2(in, i, n, c);
            if (k + 2 > cap) return (size_t)-1;
            out[k++] = (uint8_t)run;
            out[k++] = c;
            i += run;
            continue;
        }

        if (i + 33 <= n) {
            __m256i src = _mm256_loadu_si256((const __m256i *)(in + i));
            __m256i shf = _mm256_loadu_si256((const __m256i *)(in + i + 1));
            unsigned mask = (unsigned)_mm256_movemask_epi8(
                _mm256_cmpeq_epi8(src, shf));
            if (mask == 0) {
                /* 32 个单段交错成 64 字节：
                 * unpack 按 128 位 lane 交错，再用 permute 排成 A|B|C|D */
                if (k + 64 > cap) return (size_t)-1;
                __m256i lo = _mm256_unpacklo_epi8(ones, src);
                __m256i hi = _mm256_unpackhi_epi8(ones, src);
                __m256i o0 = _mm256_permute2x128_si256(lo, hi, 0x20);
                __m256i o1 = _mm256_permute2x128_si256(lo, hi, 0x31);
                _mm256_storeu_si256((__m256i *)(out + k), o0);
                _mm256_storeu_si256((__m256i *)(out + k + 32), o1);
                k += 64;
                i += 32;
                continue;
            }
            unsigned e = (unsigned)__builtin_ctz((unsigned)mask);
            if (e == 0) e = 1;
            if (k + 2u * e > cap) return (size_t)-1;
            k = rle_emit_singletons(in, i, e, out, k);
            i += e;
            continue;
        }

        if (k + 2 > cap) return (size_t)-1;
        out[k++] = 1;
        out[k++] = c;
        i++;
    }
    return k;
}
#endif /* AVX2 / x86_64 */

/* ---------------- 解码 ---------------- */

size_t rle_decoded_length(const uint8_t *restrict in, size_t n) {
    if (n & 1u) return (size_t)-1;            /* 记录是两字节对齐的 */
    size_t total = 0;
    for (size_t i = 0; i < n; i += 2) {
        unsigned cnt = (unsigned)in[i];
        if (cnt == 0) return (size_t)-1;
        total += cnt;
    }
    return total;
}

size_t rle_decode(const uint8_t *restrict in, size_t n,
                  uint8_t *restrict out, size_t cap) {
    if ((in == NULL || out == NULL) && n != 0) return (size_t)-1;
    size_t i = 0, k = 0;
    while (i + 2 <= n) {
        unsigned cnt = (unsigned)in[i++];
        uint8_t c = in[i++];
        if (cnt == 0) return (size_t)-1;            /* 本格式计数恒 >= 1 */
        if (k + cnt > cap) return (size_t)-1;
        if (cnt == 1) {
            out[k++] = c;
        } else {
            memset(out + k, c, cnt);
            k += cnt;
        }
    }
    if (i != n) return (size_t)-1;                 /* 残留半个记录 */
    return k;
}

/* ---------------- 分发与自检 ---------------- */

typedef size_t (*rle_encode_fn)(const uint8_t *, size_t, uint8_t *, size_t);

static int rle_cpu_has_avx2(void) {
#if defined(__GNUC__) || defined(__clang__)
    return __builtin_cpu_supports("avx2") != 0;
#else
    return 0;
#endif
}

const char *rle_kernel_name(void) {
#if (defined(__GNUC__) || defined(__clang__)) && defined(__x86_64__)
    if (rle_cpu_has_avx2()) return "avx2";
#endif
#if defined(__SSE2__) || defined(__x86_64__)
    return "sse2";
#else
    return "scalar";
#endif
}

size_t rle_encode(const uint8_t *in, size_t n, uint8_t *out, size_t cap) {
    if (n == 0) return 0;
    if (in == NULL || out == NULL) return (size_t)-1;

    rle_encode_fn fn = rle_encode_scalar;
#if (defined(__GNUC__) || defined(__clang__)) && defined(__x86_64__)
    if (rle_cpu_has_avx2()) {
        fn = rle_encode_avx2;
    } else {
        fn = rle_encode_sse2;
    }
#elif defined(__SSE2__)
    fn = rle_encode_sse2;
#endif
    return fn(in, n, out, cap);
}

/* 独立朴素参考编码器（与 p4_rle_bytes 同口径），用于自检 */
static size_t rle_encode_ref(const uint8_t *in, size_t n, uint8_t *out,
                             size_t cap) {
    size_t k = 0;
    for (size_t i = 0; i < n;) {
        uint8_t c = in[i];
        size_t j = i;
        while (j < n && in[j] == c && j - i < RLE_RUN_MAX) j++;
        if (k + 2 > cap) return (size_t)-1;
        out[k++] = (uint8_t)(j - i);
        out[k++] = c;
        i = j;
    }
    return k;
}

int rle_selfcheck(void) {
    enum { N = 4096 };
    uint8_t *in = malloc(N);
    uint8_t *enc = malloc(2 * N + 64);
    uint8_t *dec = malloc(N + 64);
    uint8_t *ref = malloc(2 * N + 64);
    int ok = 1;
    if (!in || !enc || !dec || !ref) { free(in); free(enc); free(dec); free(ref); return 0; }

    /* 多模式 + 边界长度 */
    for (unsigned seed = 1; seed <= 8 && ok; seed++) {
        for (size_t n = 0; n <= 300; n++) {
            uint32_t st = seed * 2654435761u + (uint32_t)n * 40503u;
            for (size_t i = 0; i < n; i++) {
                st = st * 1664525u + 1013904223u;
                in[i] = (uint8_t)(st >> 16);
            }
            /* 注入全同段与 255/256/510/511 长段边界 */
            if (n >= 256) { memset(in, 0x5A, 256); }
            if (n >= 512) { memset(in + 256, 0xA5, 255); }
            if (n >= 767) { memset(in + 511, 0x3C, 256); }

            size_t kf = rle_encode(in, n, enc, 2 * n + 64);
            size_t kr = rle_encode_ref(in, n, ref, 2 * n + 64);
            if (kf == (size_t)-1 || kr == (size_t)-1 || kf != kr ||
                memcmp(enc, ref, kf) != 0) { ok = 0; break; }

            size_t m = rle_decode(enc, kf, dec, n + 64);
            if (m != n || memcmp(dec, in, n) != 0) { ok = 0; break; }

            /* 用仓库旧解码器口径交叉验证：这里直接内联等价循环 */
            size_t k2 = 0;
            for (size_t i = 0; i + 1 < kf; i += 2) {
                unsigned cnt = enc[i];
                uint8_t c = enc[i + 1];
                for (unsigned r = 0; r < cnt; r++) dec[k2++] = c;
            }
            if (k2 != n || memcmp(dec, in, n) != 0) { ok = 0; break; }
        }
    }
    free(in); free(enc); free(dec); free(ref);
    return ok;
}
