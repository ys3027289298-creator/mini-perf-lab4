/* 十六进制整批编解码快路径（perf lab 4 · hex 专项）。
 *
 * 口径与逐字节转换完全一致：每个输入字节 b 编成两个小写 ASCII 字符
 *   out[2i]   = "0123456789abcdef"[b >> 4]
 *   out[2i+1] = "0123456789abcdef"[b & 15]
 * 输出长度恒为 2*n，与 bytes.hex() / ''.join('%02x' % b ...) 相同。
 *
 * 性能设计：
 *   - 热内核是 AVX2  nibble 查表（vpshufb）+ unpack 交错，一次处理 32 个
 *     输入字节、写出 64 个字符；运行时 __builtin_cpu_supports 分发，
 *     无 AVX2 的机器走下面的标量展开路径，结果逐字节相同。
 *   - 内核只写调用方提供的精确缓冲，不 malloc、不建表（常量表是静态只读）、
 *     不写 NUL（绑定侧按精确长度取结果），因此调用窗口内没有随长度增长的
 *     C 堆占用。
 *   - 进程级边界统计只记“整批调用次数 / 输入字节 / 输出字节”，供验收脚本
 *     交叉核对“一整份只过一次 C 调用（输入交入 + 结果交回 = 两次封送）”。
 */
#include "perf4.h"
#include <string.h>

#define HEX_LOWER_TABLE "0123456789abcdef"

#if defined(__GNUC__) && (defined(__x86_64__) || defined(__i386__))
#include <immintrin.h>
#define P4_HEX_X86 1
#endif

/* ---------------- 边界统计 ---------------- */

static uint64_t hex_stat_calls = 0;
static uint64_t hex_stat_in = 0;
static uint64_t hex_stat_out = 0;
static unsigned hex_cached_kind = 0;   /* 0=未探测 1=scalar 2=avx2 */

void p4_hex_reset_stats(void) {
    hex_stat_calls = 0;
    hex_stat_in = 0;
    hex_stat_out = 0;
}

void p4_hex_stats(uint64_t *calls, uint64_t *in_bytes, uint64_t *out_bytes) {
    if (calls) *calls = hex_stat_calls;
    if (in_bytes) *in_bytes = hex_stat_in;
    if (out_bytes) *out_bytes = hex_stat_out;
}

unsigned p4_hex_kernel_kind(void) {
    if (hex_cached_kind) return hex_cached_kind;
#if P4_HEX_X86
    __builtin_cpu_init();
    if (__builtin_cpu_supports("avx2")) { hex_cached_kind = 2; return 2; }
#endif
    hex_cached_kind = 1;
    return 1;
}

/* ---------------- 标量内核（回退 + 向量尾） ---------------- */

static size_t hex_encode_scalar(const uint8_t *restrict in, size_t n,
                                char *restrict out) {
    static const char HX[16] = HEX_LOWER_TABLE;
    size_t i = 0;
    /* 每轮 4 字节：两对独立查表/写，给乱序引擎足够 ILP。 */
    for (; i + 4 <= n; i += 4) {
        out[2 * i + 0] = HX[in[i] >> 4];
        out[2 * i + 1] = HX[in[i] & 15];
        out[2 * i + 2] = HX[in[i + 1] >> 4];
        out[2 * i + 3] = HX[in[i + 1] & 15];
        out[2 * i + 4] = HX[in[i + 2] >> 4];
        out[2 * i + 5] = HX[in[i + 2] & 15];
        out[2 * i + 6] = HX[in[i + 3] >> 4];
        out[2 * i + 7] = HX[in[i + 3] & 15];
    }
    for (; i < n; i++) {
        out[2 * i] = HX[in[i] >> 4];
        out[2 * i + 1] = HX[in[i] & 15];
    }
    return 2 * n;
}

/* ---------------- AVX2 内核：32 进 64 出 ---------------- */

#if P4_HEX_X86
__attribute__((target("avx2")))
static size_t hex_encode_avx2(const uint8_t *restrict in, size_t n,
                              char *restrict out) {
    /* vpshufb 按 128 位车道查表：把同一张 16 字节表复制到 ymm 两条车道。 */
    const __m256i tab = _mm256_broadcastsi128_si256(
        _mm_loadu_si128((const __m128i *)HEX_LOWER_TABLE));
    const __m256i nibble_mask = _mm256_set1_epi8((char)0x0F);

    size_t i = 0;
    for (; i + 32 <= n; i += 32) {
        __m256i x = _mm256_loadu_si256((const __m256i *)(in + i));
        /* 高 nibble 先逻辑右移 4 位（epi16 右移后低 8 位即高 nibble），再掩 0x0F。 */
        __m256i hi = _mm256_shuffle_epi8(
            tab, _mm256_and_si256(_mm256_srli_epi16(x, 4), nibble_mask));
        __m256i lo = _mm256_shuffle_epi8(tab, _mm256_and_si256(x, nibble_mask));

        /* unpack 只交错每个 128 位车道的低/高 8 字节，得到：
         *   u_lo = [out(0..15),  out(32..47)]
         *   u_hi = [out(16..31), out(48..63)]
         * 按四段 128 位落回正确顺序。 */
        __m256i u_lo = _mm256_unpacklo_epi8(hi, lo);
        __m256i u_hi = _mm256_unpackhi_epi8(hi, lo);
        char *o = out + 2 * i;
        _mm_storeu_si128((__m128i *)(o + 0),
                          _mm256_castsi256_si128(u_lo));
        _mm_storeu_si128((__m128i *)(o + 16),
                          _mm256_castsi256_si128(u_hi));
        _mm_storeu_si128((__m128i *)(o + 32),
                          _mm256_extracti128_si256(u_lo, 1));
        _mm_storeu_si128((__m128i *)(o + 48),
                          _mm256_extracti128_si256(u_hi, 1));
    }
    if (i < n) hex_encode_scalar(in + i, n - i, out + 2 * i);
    return 2 * n;
}
#endif

/* ---------------- 对外编码入口 ---------------- */

size_t p4_hex_encode_fast(const uint8_t *in, size_t n, char *out, size_t cap) {
    hex_stat_calls++;
    hex_stat_in += n;
    if (n == 0) return 0;
    if (cap < 2 * n) return 0;  /* 容量不足：不写半成品 */
#if P4_HEX_X86
    if (p4_hex_kernel_kind() == 2) {
        size_t k = hex_encode_avx2(in, n, out);
        hex_stat_out += k;
        return k;
    }
#endif
    size_t k = hex_encode_scalar(in, n, out);
    hex_stat_out += k;
    return k;
}

/* ---------------- 快速解码（大小写都接受） ---------------- */

static int hex_nibble_value(unsigned char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

int p4_hex_decode_fast(const char *in, size_t n, uint8_t *out, size_t cap) {
    if (n & 1u) return -1;
    size_t m = n / 2;
    if (m > cap) return -1;
    for (size_t i = 0; i < m; i++) {
        int hi = hex_nibble_value((unsigned char)in[2 * i]);
        int lo = hex_nibble_value((unsigned char)in[2 * i + 1]);
        if (hi < 0 || lo < 0) return -1;
        out[i] = (uint8_t)((hi << 4) | lo);
    }
    return (int)m;
}
