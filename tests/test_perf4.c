#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include <limits.h>
#include "perf4.h"

/* ---- next_pow2 五项契约的硬断言（失败计数，main 末尾决定退出码） ---- */
static int np_fails = 0;

#define NP_CHECK(got, want, label) do {                                        \
    unsigned long long np_g = (unsigned long long)(got);                       \
    unsigned long long np_w = (unsigned long long)(want);                      \
    if (np_g != np_w) {                                                        \
        printf("  FAIL %-28s got %llu want %llu\n", label, np_g, np_w);       \
        np_fails++;                                                            \
    }                                                                          \
} while (0)

/* 独立参考：逐档移位（只用于答案可表示的 x <= 2^31 域）。 */
static uint32_t np_ceil_ref_u32(uint32_t x) {
    if (x == 0u) return 1u;
    uint32_t p = 1u;
    while (p < x) p <<= 1;
    return p;
}

static uint32_t np_xorshift32(uint32_t *s) {
    uint32_t x = *s;
    x ^= x << 13; x ^= x >> 17; x ^= x << 5;
    return *s = x;
}

static void next_pow2_contract(void) {
    printf("---- next_pow2 contract (题目五项) ----\n");
    /* 题目点名的采样回归：错误实现把 64/65/127 都给成 64。 */
    NP_CHECK(p4_next_pow2(0u),   1u,   "zero -> 1");
    NP_CHECK(p4_next_pow2(1u),   1u,   "one -> 1");
    NP_CHECK(p4_next_pow2(64u),  64u,  "64 (pow2) -> 64");
    NP_CHECK(p4_next_pow2(65u),  128u, "65 -> 128 (reported bug)");
    NP_CHECK(p4_next_pow2(127u), 128u, "127 -> 128 (sampled bug was 64)");
    NP_CHECK(p4_next_pow2(100u), 128u, "100 -> 128");
    /* 契约：每个二次幂返回自身（u32 全 32 档，含 2^31）。 */
    for (int b = 0; b <= 31; b++) {
        uint32_t x = (uint32_t)1u << b;
        NP_CHECK(p4_next_pow2(x), x, "pow2 identity u32");
    }
    /* 全量 0..200000 对独立参考。 */
    for (uint32_t x = 0; x <= 200000u; x++)
        NP_CHECK(p4_next_pow2(x), np_ceil_ref_u32(x), "sweep 0..200000");
    /* 20 万确定性随机，限定答案可表示的 [0, 2^31] 域。 */
    uint32_t rs = 0x12345678u;
    for (int i = 0; i < 200000; i++) {
        uint32_t x = np_xorshift32(&rs) % 0x80000001u;
        NP_CHECK(p4_next_pow2(x), np_ceil_ref_u32(x), "random u32 domain");
    }
    /* 64 位入口：零/一/点名档/2^0..2^62 恒等/2^63-1 -> 2^63。 */
    uint64_t out = 0xDEADBEEFCAFEULL;
    NP_CHECK(p4_next_pow2_i64(0, &out), 0, "i64 zero rc");
    NP_CHECK(out, 1ULL, "i64 zero -> 1");
    NP_CHECK(p4_next_pow2_i64(1, &out), 0, "i64 one rc");
    NP_CHECK(out, 1ULL, "i64 one -> 1");
    NP_CHECK(p4_next_pow2_i64(65, &out), 0, "i64 65 rc");
    NP_CHECK(out, 128ULL, "i64 65 -> 128");
    for (int b = 0; b <= 62; b++) {
        int64_t x = (int64_t)(1ULL << b);
        NP_CHECK(p4_next_pow2_i64(x, &out), 0, "i64 pow2 rc");
        NP_CHECK(out, 1ULL << b, "i64 pow2 identity");
    }
    NP_CHECK(p4_next_pow2_i64(INT64_MAX, &out), 0, "i64 INT64_MAX rc");
    NP_CHECK(out, 1ULL << 63, "i64 2^63-1 -> 2^63");
    /* 失败约定：负数返回 -1 且不改写 out；NULL 返回 -2。 */
    out = 0xAAAAAAAAAAAAAAAAULL;
    NP_CHECK(p4_next_pow2_i64(-1, &out), -1, "i64 negative rc");
    NP_CHECK(out, 0xAAAAAAAAAAAAAAAAULL, "i64 negative leaves out");
    NP_CHECK(p4_next_pow2_i64((int64_t)LLONG_MIN, &out), -1, "i64 INT64_MIN rc");
    NP_CHECK(p4_next_pow2_i64(1, NULL), -2, "i64 NULL out rc");
    /* 批量接口。 */
    uint32_t bin[8] = {0, 1, 2, 3, 64, 65, 127, 128};
    uint32_t bout[8] = {0};
    NP_CHECK(p4_next_pow2_batch(bin, bout, 8), (size_t)8, "batch return n");
    uint32_t bexp[8] = {1, 1, 2, 4, 64, 128, 128, 128};
    for (int i = 0; i < 8; i++) NP_CHECK(bout[i], bexp[i], "batch values");
    if (np_fails == 0)
        printf("next_pow2 contract ALL PASS (five criteria + sweep/random + i64 + batch)\n");
    else
        printf("next_pow2 contract FAILURES: %d\n", np_fails);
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

    next_pow2_contract();
    return np_fails ? 1 : 0;
}
