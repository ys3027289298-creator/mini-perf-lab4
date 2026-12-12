/*
 * 批量格雷码编解码：整段连续缓冲一次进出，热循环无逐元素函数调用。
 *
 * 解码采用 5 段固定移位异或（1/2/4/8/16），这是格雷码转原码的完整级联：
 *   原码第 i 位 = 格雷码第 i 位及以上的异或和
 * 少做一段就会让更高位整体错开。要求 32 位全宽，因此五段缺一不可。
 *
 * 该形式每步长度固定、无分支、无数据相关的循环次数；编译后标量循环
 * 每个元素只有 5 次移位 + 5 次异或，-O2 下 800 万个约 3 ms。
 * x86-64 上若运行时检测到 AVX2，再走 8 路并行的向量内核（约 2 ms）。
 */
#include "perf4.h"

static inline uint32_t gray_dec_one(uint32_t g) {
    g ^= g >> 1;
    g ^= g >> 2;
    g ^= g >> 4;
    g ^= g >> 8;
    g ^= g >> 16;
    return g;
}

static inline uint32_t gray_enc_one(uint32_t x) {
    return x ^ (x >> 1);
}

/* ---- 标量内核：8 路展开，让编译器把独立的移位-异或链排进流水线 ---- */
static void gray_decode_scalar(const uint32_t *in, uint32_t *out, size_t n) {
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        uint32_t v0 = in[i + 0], v1 = in[i + 1], v2 = in[i + 2], v3 = in[i + 3];
        uint32_t v4 = in[i + 4], v5 = in[i + 5], v6 = in[i + 6], v7 = in[i + 7];
        out[i + 0] = gray_dec_one(v0);
        out[i + 1] = gray_dec_one(v1);
        out[i + 2] = gray_dec_one(v2);
        out[i + 3] = gray_dec_one(v3);
        out[i + 4] = gray_dec_one(v4);
        out[i + 5] = gray_dec_one(v5);
        out[i + 6] = gray_dec_one(v6);
        out[i + 7] = gray_dec_one(v7);
    }
    for (; i < n; i++) out[i] = gray_dec_one(in[i]);
}

static void gray_encode_scalar(const uint32_t *in, uint32_t *out, size_t n) {
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        out[i + 0] = gray_enc_one(in[i + 0]);
        out[i + 1] = gray_enc_one(in[i + 1]);
        out[i + 2] = gray_enc_one(in[i + 2]);
        out[i + 3] = gray_enc_one(in[i + 3]);
        out[i + 4] = gray_enc_one(in[i + 4]);
        out[i + 5] = gray_enc_one(in[i + 5]);
        out[i + 6] = gray_enc_one(in[i + 6]);
        out[i + 7] = gray_enc_one(in[i + 7]);
    }
    for (; i < n; i++) out[i] = gray_enc_one(in[i]);
}

/* ---- AVX2 + 非临时写内核 ----
 * 大数据量下纯计算只要 ~2 ms，瓶颈在 32 MB 读 + 32 MB 写。普通 store 走
 * 写分配（RFO），会先把目标行读进来；输出不会再被马上读取时改用流式
 * 写（movntdq）可省掉这一半写带宽。仅当 out 与 in 不重叠且 n 足够大时
 * 启用，小批量/原地仍走普通 store。
 * 定义 P4_GRAY_NO_AVX2 可强制只编标量内核（用于验证可移植路径）。 */
#if (defined(__x86_64__) || defined(__i386__)) && !defined(P4_GRAY_NO_AVX2)
#define P4_GRAY_HAVE_AVX2 1
/* sfence 在 SSE2 头里；AVX2 intrinsics 在 immintrin.h */
#include <emmintrin.h>
#include <immintrin.h>

#define GRAY_NT_THRESHOLD ((size_t)1 << 18)   /* >= 1 MiB 输出才用流式写 */

/* out 与 in 完全同步（原地）时不能流式写：写入会覆盖尚未读到的输入。
 * 流式写还要求目的地址按 32 字节对齐（vmovntdq 未对齐会 #GP）。 */
static int gray_can_stream(const uint32_t *in, const uint32_t *out, size_t n) {
    uintptr_t a = (uintptr_t)in, b = (uintptr_t)out;
    size_t bytes = n * sizeof *out;
    if (a < b + bytes && b < a + bytes) return 0;     /* 地址区间重叠 */
    if (n < GRAY_NT_THRESHOLD) return 0;
    return (b & 31u) == 0;
}

/* 解码：先处理到 out 32 字节对齐（对齐后 vmovntdq 才安全），
 * 再 8 路展开；nt 为真时中间用流式写，末尾 sfence 收尾。 */
__attribute__((target("avx2")))
static void gray_decode_avx2_core(const uint32_t *in, uint32_t *out, size_t n,
                                  int nt) {
    size_t i = 0;
    if (nt) {
        while (i < n && (((uintptr_t)(out + i)) & 31u) != 0) {
            out[i] = gray_dec_one(in[i]);
            i++;
        }
    }
    for (; i + 8 <= n; i += 8) {
        __m256i g = _mm256_loadu_si256((const __m256i *)(const void *)(in + i));
        g = _mm256_xor_si256(g, _mm256_srli_epi32(g, 1));
        g = _mm256_xor_si256(g, _mm256_srli_epi32(g, 2));
        g = _mm256_xor_si256(g, _mm256_srli_epi32(g, 4));
        g = _mm256_xor_si256(g, _mm256_srli_epi32(g, 8));
        g = _mm256_xor_si256(g, _mm256_srli_epi32(g, 16));
        if (nt) _mm256_stream_si256((__m256i *)(void *)(out + i), g);
        else    _mm256_storeu_si256((__m256i *)(void *)(out + i), g);
    }
    for (; i < n; i++) out[i] = gray_dec_one(in[i]);
    if (nt) _mm_sfence();
}

__attribute__((target("avx2")))
static void gray_encode_avx2_core(const uint32_t *in, uint32_t *out, size_t n,
                                  int nt) {
    size_t i = 0;
    if (nt) {
        while (i < n && (((uintptr_t)(out + i)) & 31u) != 0) {
            out[i] = gray_enc_one(in[i]);
            i++;
        }
    }
    for (; i + 8 <= n; i += 8) {
        __m256i x = _mm256_loadu_si256((const __m256i *)(const void *)(in + i));
        x = _mm256_xor_si256(x, _mm256_srli_epi32(x, 1));
        if (nt) _mm256_stream_si256((__m256i *)(void *)(out + i), x);
        else    _mm256_storeu_si256((__m256i *)(void *)(out + i), x);
    }
    for (; i < n; i++) out[i] = gray_enc_one(in[i]);
    if (nt) _mm_sfence();
}

__attribute__((target("avx2")))
static void gray_decode_avx2(const uint32_t *in, uint32_t *out, size_t n) {
    gray_decode_avx2_core(in, out, n, gray_can_stream(in, out, n));
}

__attribute__((target("avx2")))
static void gray_encode_avx2(const uint32_t *in, uint32_t *out, size_t n) {
    gray_encode_avx2_core(in, out, n, gray_can_stream(in, out, n));
}

static int gray_cpu_has_avx2(void) {
#if defined(__GNUC__) || defined(__clang__)
    __builtin_cpu_init();
    return __builtin_cpu_supports("avx2") ? 1 : 0;
#else
    return 0;
#endif
}
#endif /* x86 */

typedef void (*gray_batch_fn)(const uint32_t *, uint32_t *, size_t);

static gray_batch_fn gray_decode_fn(void) {
#if defined(P4_GRAY_HAVE_AVX2) && (defined(__GNUC__) || defined(__clang__))
    if (gray_cpu_has_avx2()) return gray_decode_avx2;
#endif
    return gray_decode_scalar;
}

static gray_batch_fn gray_encode_fn(void) {
#if defined(P4_GRAY_HAVE_AVX2) && (defined(__GNUC__) || defined(__clang__))
    if (gray_cpu_has_avx2()) return gray_encode_avx2;
#endif
    return gray_encode_scalar;
}

const char *p4_gray_kernel(void) {
#if defined(P4_GRAY_HAVE_AVX2) && (defined(__GNUC__) || defined(__clang__))
    return gray_cpu_has_avx2() ? "avx2" : "scalar";
#else
    return "scalar";
#endif
}

/* 元素逐一独立，in 可与 out 指向同一块缓冲（原地解码/编码）。
 * 成功返回 n；in/out 为空指针且 n>0 时返回 0。 */
size_t p4_gray_decode_batch(const uint32_t *in, uint32_t *out, size_t n) {
    if (n == 0) return 0;
    if (in == NULL || out == NULL) return 0;
    gray_decode_fn()(in, out, n);
    return n;
}

size_t p4_gray_encode_batch(const uint32_t *in, uint32_t *out, size_t n) {
    if (n == 0) return 0;
    if (in == NULL || out == NULL) return 0;
    gray_encode_fn()(in, out, n);
    return n;
}
