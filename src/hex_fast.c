/*
 * 快速十六进制解码。
 *
 * 三条实现路径，按运行时 CPU 能力分发：
 *   AVX2  ：一次吃 32 个字符（产出 16 字节），向量内做范围校验与进制转换
 *   SSSE3 ：一次吃 16 个字符（产出 8 字节）
 *   scalar：256 项半字节查找表 + 每轮 4 组展开，无函数调用
 *
 * 语义与 p4_hex_decode 完全一致：
 *   奇数长度、含非十六进制字符、输出容量不足 -> 返回 -1
 *   成功 -> 返回输出字节数
 */
#include "perf4.h"
#include <string.h>
#include <time.h>

/*
 * 只测 C 内核耗时（纳秒），供基准剥离 ctypes 固定开销、观察纯计算随
 * 输入规模的线性增长。在同一进程内多次取中位数由 Python 侧完成。
 * 返回 0 表示时钟不可用。
 */
static long now_ns(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
    return (long)ts.tv_sec * 1000000000L + ts.tv_nsec;
}

long p4_hex_decode_fast_timed(const char *in, size_t n, uint8_t *out, size_t cap) {
    long t0 = now_ns();
    int rc = p4_hex_decode_fast(in, n, out, cap);
    long t1 = now_ns();
    if (rc < 0) return -1;
    return t1 - t0;
}

/* ============================ 标量快路径 ============================ */

/* 0xFF 标记非法半字节；合法位置存 0..15。首次使用时惰性建表。 */
static uint8_t hex_nib[256];
static int hex_nib_ready;

static void hex_nib_init(void) {
    memset(hex_nib, 0xFF, sizeof hex_nib);
    for (int c = '0'; c <= '9'; c++) hex_nib[c] = (uint8_t)(c - '0');
    for (int c = 'a'; c <= 'f'; c++) hex_nib[c] = (uint8_t)(c - 'a' + 10);
    for (int c = 'A'; c <= 'F'; c++) hex_nib[c] = (uint8_t)(c - 'A' + 10);
    hex_nib_ready = 1;
}

static int hex_scalar(const char *in, size_t n, uint8_t *out, size_t cap) {
    if (!hex_nib_ready) hex_nib_init();
    const uint8_t *s = (const uint8_t *)in;
    size_t m = n / 2;
    if (m > cap) return -1;

    size_t i = 0;
    size_t lim = m - (m % 4);
    for (; i < lim; i += 4) {
        uint8_t h0 = hex_nib[s[2 * i]],     l0 = hex_nib[s[2 * i + 1]];
        uint8_t h1 = hex_nib[s[2 * i + 2]], l1 = hex_nib[s[2 * i + 3]];
        uint8_t h2 = hex_nib[s[2 * i + 4]], l2 = hex_nib[s[2 * i + 5]];
        uint8_t h3 = hex_nib[s[2 * i + 6]], l3 = hex_nib[s[2 * i + 7]];
        if ((h0 | l0 | h1 | l1 | h2 | l2 | h3 | l3) == 0xFFu) return -1;
        out[i]     = (uint8_t)((h0 << 4) | l0);
        out[i + 1] = (uint8_t)((h1 << 4) | l1);
        out[i + 2] = (uint8_t)((h2 << 4) | l2);
        out[i + 3] = (uint8_t)((h3 << 4) | l3);
    }
    for (; i < m; i++) {
        uint8_t h = hex_nib[s[2 * i]], l = hex_nib[s[2 * i + 1]];
        if ((h | l) == 0xFFu) return -1;
        out[i] = (uint8_t)((h << 4) | l);
    }
    return (int)m;
}

/* 供 SIMD 路径收尾的标量段（含校验）。 */
static int hex_tail(const char *in, size_t off, size_t n, uint8_t *out, size_t cap) {
    if (!hex_nib_ready) hex_nib_init();
    const uint8_t *s = (const uint8_t *)in;
    size_t m = n / 2;
    if (m > cap) return -1;
    for (size_t i = off; i < m; i++) {
        uint8_t h = hex_nib[s[2 * i]], l = hex_nib[s[2 * i + 1]];
        if ((h | l) == 0xFFu) return -1;
        out[i] = (uint8_t)((h << 4) | l);
    }
    return (int)m;
}

/* ======================== x86 向量路径 ======================== */
#if defined(__x86_64__) || defined(__i386__)
#include <immintrin.h>
#include <cpuid.h>

/*
 * 合法字符 ASCII：0-9(0x30-39) A-F(0x41-46) a-f(0x61-66)。
 * 统一减 0x30 后，有符号字节落在 0..9 / 17..22 / 49..54，
 * 于是带符号比较即可完成三段区间校验（ASCII 高于 0x7F 的字节
 * 相减后要么为负、要么超出 54，都会被拒）。
 *
 * 进制转换取 ASCII 低 4 位：数字恰好 0..9；字母低 4 位是 1..6，
 * 对字母掩码再加 9 得 10..15。
 */
__attribute__((target("ssse3")))
static int hex_ssse3(const char *in, size_t n, uint8_t *out, size_t cap) {
    const __m128i v30 = _mm_set1_epi8(0x30);
    const __m128i v10 = _mm_set1_epi8(10);           /* 数字上界 d <= 9  */
    const __m128i v16 = _mm_set1_epi8(16);           /* A 下界 d >= 17   */
    const __m128i v23 = _mm_set1_epi8(23);           /* F 上界 d <= 22   */
    const __m128i v48 = _mm_set1_epi8(48);           /* a 下界 d >= 49   */
    const __m128i v55 = _mm_set1_epi8(55);           /* f 上界 d <= 54   */
    const __m128i v0f = _mm_set1_epi8(0x0f);
    const __m128i v9  = _mm_set1_epi8(9);
    /* 每个 16 位 lane 取低字节：下标 0,2,4,... */
    const __m128i pack = _mm_setr_epi8(
        0, 2, 4, 6, 8, 10, 12, 14, -1, -1, -1, -1, -1, -1, -1, -1);

    const __m128i *s = (const __m128i *)in;
    size_t k = 0;          /* 已处理的字符数 */
    size_t i = 0;          /* 已产出的字节数 */
    for (; k + 16 <= n; k += 16, i += 8) {
        __m128i x = _mm_loadu_si128(s++);
        __m128i d = _mm_sub_epi8(x, v30);

        __m128i digit_m = _mm_and_si128(_mm_cmpgt_epi8(d, _mm_set1_epi8(-1)),
                                        _mm_cmpgt_epi8(v10, d));
        __m128i upper_m = _mm_and_si128(_mm_cmpgt_epi8(d, v16),
                                        _mm_cmpgt_epi8(v23, d));
        __m128i lower_m = _mm_and_si128(_mm_cmpgt_epi8(d, v48),
                                        _mm_cmpgt_epi8(v55, d));
        __m128i valid = _mm_or_si128(digit_m, _mm_or_si128(upper_m, lower_m));
        if (_mm_movemask_epi8(valid) != 0xFFFF) return -1;

        __m128i alpha = _mm_or_si128(upper_m, lower_m);
        __m128i nib = _mm_add_epi8(_mm_and_si128(x, v0f),
                                   _mm_and_si128(alpha, v9));

        /* lane 低字节 = (偶数位 nibble << 4) | 奇数位 nibble */
        __m128i hi = _mm_slli_epi16(nib, 4);
        __m128i lo = _mm_srli_epi16(nib, 8);
        __m128i paired = _mm_or_si128(hi, lo);
        __m128i bytes = _mm_shuffle_epi8(paired, pack);
        _mm_storel_epi64((__m128i *)(out + i), bytes);
    }
    return hex_tail(in, i, n, out, cap);
}

__attribute__((target("avx2")))
static int hex_avx2(const char *in, size_t n, uint8_t *out, size_t cap) {
    const __m256i v30 = _mm256_set1_epi8(0x30);
    const __m256i v10 = _mm256_set1_epi8(10);
    const __m256i v16 = _mm256_set1_epi8(16);
    const __m256i v23 = _mm256_set1_epi8(23);
    const __m256i v48 = _mm256_set1_epi8(48);
    const __m256i v55 = _mm256_set1_epi8(55);
    const __m256i v0f = _mm256_set1_epi8(0x0f);
    const __m256i v9  = _mm256_set1_epi8(9);
    /* lane 内每 16 位取低字节 */
    const __m256i pack = _mm256_setr_epi8(
        0, 2, 4, 6, 8, 10, 12, 14, -1, -1, -1, -1, -1, -1, -1, -1,
        0, 2, 4, 6, 8, 10, 12, 14, -1, -1, -1, -1, -1, -1, -1, -1);
    /* 压缩后把 lane1 的 8 字节搬到低 128 的高 8 字节 */
    const __m256i perm = _mm256_setr_epi32(0, 1, 4, 5, 0, 0, 0, 0);

    const __m256i *s = (const __m256i *)in;
    size_t k = 0;          /* 已处理的字符数 */
    size_t i = 0;          /* 已产出的字节数 */
    for (; k + 32 <= n; k += 32, i += 16) {
        __m256i x = _mm256_loadu_si256(s++);
        __m256i d = _mm256_sub_epi8(x, v30);

        __m256i digit_m = _mm256_and_si256(_mm256_cmpgt_epi8(d, _mm256_set1_epi8(-1)),
                                           _mm256_cmpgt_epi8(v10, d));
        __m256i upper_m = _mm256_and_si256(_mm256_cmpgt_epi8(d, v16),
                                           _mm256_cmpgt_epi8(v23, d));
        __m256i lower_m = _mm256_and_si256(_mm256_cmpgt_epi8(d, v48),
                                           _mm256_cmpgt_epi8(v55, d));
        __m256i valid = _mm256_or_si256(digit_m, _mm256_or_si256(upper_m, lower_m));
        if ((unsigned)_mm256_movemask_epi8(valid) != 0xFFFFFFFFu) return -1;

        __m256i alpha = _mm256_or_si256(upper_m, lower_m);
        __m256i nib = _mm256_add_epi8(_mm256_and_si256(x, v0f),
                                      _mm256_and_si256(alpha, v9));

        __m256i hi = _mm256_slli_epi16(nib, 4);
        __m256i lo = _mm256_srli_epi16(nib, 8);
        __m256i paired = _mm256_or_si256(hi, lo);
        __m256i shuf = _mm256_shuffle_epi8(paired, pack);
        __m256i compact = _mm256_permutevar8x32_epi32(shuf, perm);
        _mm_storeu_si128((__m128i *)(out + i), _mm256_castsi256_si128(compact));
    }
    return hex_tail(in, i, n, out, cap);
}

static int has_avx2(void) {
    unsigned a, b, c, d;
    /* 第二参数是「扩展 leaf 最大号」的出参指针，必须传 NULL 才查基础 leaf。 */
    if (__get_cpuid_max(0, NULL) < 7) return 0;
    /* OSXSAVE + AVX，且 XCR0 已启用 SSE/AVX 状态，否则执行 AVX 指令会 SIGILL。 */
    __cpuid(1, a, b, c, d);
    (void)a; (void)b; (void)d;
    if (!(c & (1u << 27)) || !(c & (1u << 28))) return 0;
    unsigned xcr_lo, xcr_hi;
    __asm__ __volatile__("xgetbv" : "=a"(xcr_lo), "=d"(xcr_hi) : "c"(0));
    if ((xcr_lo & 0x6u) != 0x6u) return 0;
    __cpuid_count(7, 0, a, b, c, d);
    (void)a; (void)c; (void)d;
    return (b & (1u << 5)) != 0;          /* AVX2 */
}

static int has_ssse3(void) {
    unsigned a, b, c, d;
    if (__get_cpuid_max(0, NULL) < 1) return 0;
    __cpuid(1, a, b, c, d);
    (void)a; (void)b; (void)d;
    return (c & (1u << 9)) != 0;          /* SSSE3 */
}
#endif /* x86 */

/* ============================ 分发器 ============================ */

int p4_hex_decode_fast(const char *in, size_t n, uint8_t *out, size_t cap) {
    if (n % 2) return -1;
    if (n / 2 > cap) return -1;
#if defined(__x86_64__) || defined(__i386__)
    /* 每个进程只探测一次。 */
    static int route = -1;                 /* 0=scalar 1=ssse3 2=avx2 */
    if (route < 0) {
        if (has_avx2()) route = 2;
        else if (has_ssse3()) route = 1;
        else route = 0;
    }
    if (route == 2) return hex_avx2(in, n, out, cap);
    if (route == 1) return hex_ssse3(in, n, out, cap);
#endif
    return hex_scalar(in, n, out, cap);
}

const char *p4_hex_fast_path(void) {
#if defined(__x86_64__) || defined(__i386__)
    if (has_avx2()) return "avx2";
    if (has_ssse3()) return "ssse3";
#endif
    return "scalar";
}

/*
 * 测试钩子：按名字强制走指定路径（"scalar"/"ssse3"/"avx2"），
 * 用于在单台机器上把三条实现都跑一遍。本机不支持的路径返回 -2，
 * 其余语义与 p4_hex_decode_fast 一致。
 */
int p4_hex_decode_forced(const char *in, size_t n, uint8_t *out, size_t cap,
                         const char *path) {
    if (n % 2) return -1;
    if (n / 2 > cap) return -1;
#if defined(__x86_64__) || defined(__i386__)
    if (strcmp(path, "avx2") == 0)
        return has_avx2() ? hex_avx2(in, n, out, cap) : -2;
    if (strcmp(path, "ssse3") == 0)
        return has_ssse3() ? hex_ssse3(in, n, out, cap) : -2;
    if (strcmp(path, "scalar") == 0)
        return hex_scalar(in, n, out, cap);
#else
    if (strcmp(path, "scalar") == 0)
        return hex_scalar(in, n, out, cap);
    (void)path;
#endif
    return -2;
}
