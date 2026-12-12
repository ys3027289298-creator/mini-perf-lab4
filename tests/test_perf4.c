#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include "perf4.h"

/* ---- floor power of two 契约测试（题目五项 + 性能外的全部正确性边界） ---- */
static int g_floor_failures = 0;

static void floor_check_u32(uint32_t got, uint32_t want, const char *name) {
    if (got != want) {
        printf("FAIL %s: got %u (0x%08x) want %u (0x%08x)\n",
               name, got, got, want, want);
        g_floor_failures++;
    }
}

static void floor_check_i64(int rc, uint64_t got, int want_rc, uint64_t want,
                            const char *name) {
    if (rc != want_rc || got != want) {
        printf("FAIL %s: rc=%d (want %d) got %llu (0x%016llx) want %llu\n",
               name, rc, want_rc, (unsigned long long)got,
               (unsigned long long)got, (unsigned long long)want);
        g_floor_failures++;
    }
}

/* 独立参考实现：溢出安全的逐档循环（与被测的前导零实现不同源）。 */
static uint32_t floor_ref_u32(uint32_t x) {
    if (x == 0u) return 0u;
    uint32_t p = 1u;
    while (p <= x / 2u) p <<= 1;
    return p;
}

static uint64_t floor_ref_u64(uint64_t x) {
    if (x == 0) return 0;
    uint64_t p = 1;
    while (p <= x / 2) p <<= 1;
    return p;
}

static uint32_t xorshift32(uint32_t *s) {
    uint32_t x = *s;
    x ^= x << 13; x ^= x >> 17; x ^= x << 5;
    return *s = x;
}

static void test_floor_pow2_contract(void) {
    /* 题目点名的采样值：旧的向上取整路径给 64，floor 必须给 32；64 仍是 64。 */
    floor_check_u32(p4_bit_floor(63u), 32u, "floor(63)==32");
    floor_check_u32(p4_bit_floor(64u), 64u, "floor(64)==64");
    floor_check_u32(p4_bit_floor(0u), 0u, "floor(0)==0");
    floor_check_u32(p4_bit_floor(1u), 1u, "floor(1)==1");
    floor_check_u32(p4_bit_floor(2u), 2u, "floor(2)==2");
    floor_check_u32(p4_bit_floor(3u), 2u, "floor(3)==2");
    floor_check_u32(p4_bit_floor(127u), 64u, "floor(127)==64");
    floor_check_u32(p4_bit_floor(128u), 128u, "floor(128)==128");

    /* 每个单 1 位都是二次幂，必须返回自身。 */
    for (int b = 0; b < 32; b++) {
        uint32_t x = 1u << b;
        floor_check_u32(p4_bit_floor(x), x, "floor(pow2 bit)");
    }
    /* 32 位域边界。 */
    floor_check_u32(p4_bit_floor(0x7FFFFFFFu), 0x40000000u, "floor(0x7fffffff)");
    floor_check_u32(p4_bit_floor(0x80000000u), 0x80000000u, "floor(0x80000000)");
    floor_check_u32(p4_bit_floor(0xFFFFFFFEu), 0x80000000u, "floor(0xfffffffe)");
    floor_check_u32(p4_bit_floor(0xFFFFFFFFu), 0x80000000u, "floor(0xffffffff)");

    /* 0..1,000,000 全量对拍独立循环参考。 */
    for (uint32_t x = 0; x <= 1000000u; x++) {
        floor_check_u32(p4_bit_floor(x), floor_ref_u32(x), "floor sweep");
    }
    /* 确定性随机铺满整个 u32 域。 */
    uint32_t seed = 0x9e3779b9u;
    for (int i = 0; i < 200000; i++) {
        uint32_t x = xorshift32(&seed);
        floor_check_u32(p4_bit_floor(x), floor_ref_u32(x), "floor random u32");
    }

    /* 钉住 ceil 路径的既有语义：它不是题目要的函数，别再被当成 floor。 */
    floor_check_u32(p4_next_pow2(63u), 64u, "ceil next_pow2(63)==64 (unchanged)");
    floor_check_u32(p4_next_pow2(64u), 64u, "ceil next_pow2(64)==64 (unchanged)");

    /* 有符号契约入口：非负档位。 */
    struct { int64_t x; uint64_t want; } ok[] = {
        {0, 0}, {1, 1}, {2, 2}, {3, 2}, {63, 32}, {64, 64},
        {65, 64}, {127, 64}, {128, 128},
        {INT64_MAX, UINT64_C(1) << 62},
        {(int64_t)((UINT64_C(1) << 62) - 1), UINT64_C(1) << 61},
        {(int64_t)(UINT64_C(1) << 62), UINT64_C(1) << 62},
    };
    for (size_t i = 0; i < sizeof ok / sizeof ok[0]; i++) {
        uint64_t out = 0xDEADBEEFCAFEBABEULL;
        int rc = p4_floor_pow2(ok[i].x, &out);
        floor_check_i64(rc, out, 0, ok[i].want, "p4_floor_pow2 ok case");
    }
    for (int b = 0; b <= 62; b++) {
        int64_t x = (int64_t)(UINT64_C(1) << b);
        uint64_t out = 0;
        int rc = p4_floor_pow2(x, &out);
        floor_check_i64(rc, out, 0, (uint64_t)x, "p4_floor_pow2 pow2 identity");
    }
    /* int64 非负域：小值全量 + 确定性随机 64 位，对独立 u64 循环参考。 */
    for (uint64_t x = 0; x <= 200000u; x++) {
        uint64_t out = 0;
        int rc = p4_floor_pow2((int64_t)x, &out);
        floor_check_i64(rc, out, 0, floor_ref_u64(x), "p4_floor_pow2 u64 sweep");
    }
    uint32_t r64s = 0x6D2B79F5u;
    for (int i = 0; i < 100000; i++) {
        uint32_t hi = xorshift32(&r64s);
        uint32_t lo = xorshift32(&r64s);
        uint64_t x = ((uint64_t)hi << 32) | (uint64_t)lo;
        x &= (UINT64_C(1) << 63) - 1;   /* 保持非负 int64 域 */
        uint64_t out = 0;
        int rc = p4_floor_pow2((int64_t)x, &out);
        floor_check_i64(rc, out, 0, floor_ref_u64(x), "p4_floor_pow2 u64 random");
    }

    /* 负数档位：必须返回失败 (-1)，且不得改写 *out（杜绝“结果与输入无关”）。 */
    int64_t neg[] = {-1, -2, -3, -63, -64, -100, -2147483648LL, INT64_MIN};
    for (size_t i = 0; i < sizeof neg / sizeof neg[0]; i++) {
        uint64_t sentinel = 0x123456789ABCDEF0ULL;
        uint64_t out = sentinel;
        int rc = p4_floor_pow2(neg[i], &out);
        if (rc != -1 || out != sentinel) {
            printf("FAIL negative x=%lld: rc=%d out=%016llx (want rc=-1, out untouched)\n",
                   (long long)neg[i], rc, (unsigned long long)out);
            g_floor_failures++;
        }
    }
    if (p4_floor_pow2(1, NULL) != -2) {
        printf("FAIL p4_floor_pow2 NULL out should return -2\n");
        g_floor_failures++;
    }

    /* 批量路径：边界 + 单 1 位 + 随机，逐元素与标量一致。 */
    enum { BN = 80 };
    uint32_t in[BN], out[BN];
    size_t k = 0;
    in[k++] = 0; in[k++] = 1; in[k++] = 63; in[k++] = 64;
    in[k++] = 0x80000000u; in[k++] = 0xFFFFFFFFu;
    for (int b = 0; b < 32; b++) in[k++] = 1u << b;
    uint32_t bs = 0x12345678u;
    while (k < BN) in[k++] = xorshift32(&bs);
    size_t ret = p4_bit_floor_batch(in, out, k);
    if (ret != k) { printf("FAIL batch return %zu != %zu\n", ret, k); g_floor_failures++; }
    for (size_t i = 0; i < k; i++) {
        floor_check_u32(out[i], p4_bit_floor(in[i]), "batch element vs scalar");
        floor_check_u32(out[i], floor_ref_u32(in[i]), "batch element vs ref");
    }
    if (p4_bit_floor_batch(in, out, 0) != 0) {
        printf("FAIL batch n=0 should return 0\n"); g_floor_failures++;
    }
    printf("floor_pow2 contract: %zu batch elements + edge/sweep cases, failures=%d\n",
           k, g_floor_failures);
}

int main(void) {
    setbuf(stdout, NULL);
    printf("popcount 0xF0F0 -> %u (expect 8)\n", p4_popcount(0xF0F0u));
    printf("clz 1 -> %u (expect 31)\n", p4_clz(1u));
    printf("ctz 8 -> %u (expect 3)\n", p4_ctz(8u));
    printf("reverse 1 -> 0x%08x\n", p4_reverse_bits(1u));
    printf("swap16 0x11223344 -> 0x%08x\n", p4_swap16(0x11223344u));
    printf("parity 7 -> %d (expect 1)\n", p4_parity(7u));
    printf("next_pow2 100 -> %u (expect 128)\n", p4_next_pow2(100u));
    printf("is_pow2 64 -> %d\n", p4_is_pow2(64u));
    uint8_t bm[4] = {0xFF, 0x00, 0xAA, 0x00};
    printf("bm count -> %zu\n", p4_bitmap_count(bm, 32));
    printf("bm first zero -> %ld (expect 8)\n", p4_bitmap_first_zero(bm, 32));
    const char *msg = "hello world";
    printf("crc32 0x%08x slow 0x%08x (equal)\n",
           p4_crc32((const uint8_t *)msg, 11), p4_crc32_slow((const uint8_t *)msg, 11));
    printf("adler32 0x%08x\n", p4_adler32((const uint8_t *)msg, 11));
    printf("mix 0x%08x\n", p4_murmur_mix(12345u));
    char b64[64], hx[64];
    p4_base64_encode((const uint8_t *)"abc", 3, b64, sizeof b64);
    printf("b64 %s (expect YWJj)\n", b64);
    p4_hex_encode((const uint8_t *)"abc", 3, hx, sizeof hx);
    printf("hex %s (expect 616263)\n", hx);
    uint8_t back[16];
    printf("hex back %d\n", p4_hex_decode(hx, 6, back, sizeof back));
    printf("gray 7 -> %u decode -> %u\n", p4_gray_encode(7u), p4_gray_decode(p4_gray_encode(7u)));
    printf("b64_len 3 -> %u\n", p4_base64_len(3));
    test_floor_pow2_contract();
    if (g_floor_failures) {
        printf("TESTS FAILED: %d floor_pow2 assertion(s)\n", g_floor_failures);
        return 1;
    }
    printf("all C tests passed\n");
    return 0;
}
