#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include <stdlib.h>
#include "perf4.h"

static int failures = 0;

#define CHECK(cond, ...) do { \
    if (!(cond)) { \
        printf("FAIL: "); printf(__VA_ARGS__); printf("\n"); \
        failures++; \
    } \
} while (0)

/* 逐位参考：原码第 i 位 = 格雷码第 i..31 位的奇偶，从高位往下累加
 * 异或。故意用与 5 段级联不同的写法，防止复制粘贴同一处错误。 */
static uint32_t gray_ref(uint32_t g) {
    uint32_t r = 0, acc = 0;
    for (int i = 31; i >= 0; i--) {
        acc ^= (g >> i) & 1u;          /* g 第 i..31 位的异或和 */
        if (acc) r |= 1u << i;
    }
    return r;
}

static void test_gray_scalar(void) {
    /* 五个必测边界：0 -> 0、1 -> 1、7、8（旧实现从 8 起差 7）、全 1 */
    CHECK(p4_gray_decode(0u) == 0u, "gray_decode(0) != 0");
    CHECK(p4_gray_decode(1u) == 1u, "gray_decode(1) != 1");
    CHECK(p4_gray_decode(p4_gray_encode(7u)) == 7u, "gray roundtrip 7");
    CHECK(p4_gray_decode(p4_gray_encode(8u)) == 8u,
          "gray roundtrip 8 (旧实现会得到 15，差 7)");
    CHECK(p4_gray_to_bin(p4_gray_encode(8u)) == 8u, "gray_to_bin 8");

    /* 前 65536 个原码逐个来回；再抽全 32 位随机 */
    for (uint32_t x = 0; x < 65536u; x++) {
        uint32_t g = p4_gray_encode(x);
        if (p4_gray_decode(g) != x || p4_gray_to_bin(g) != x) {
            CHECK(0, "roundtrip failed at x=%u (gray=%u, got=%u)", x, g, p4_gray_decode(g));
            break;
        }
        if (gray_ref(g) != x) {
            CHECK(0, "scalar disagrees with bitwise ref at x=%u", x);
            break;
        }
    }
    srand(20261212);
    for (int i = 0; i < 200000; i++) {
        uint32_t x = ((uint32_t)rand() << 17) ^ ((uint32_t)rand() << 3) ^ (uint32_t)rand();
        uint32_t g = p4_gray_encode(x);
        if (p4_gray_decode(g) != x) {
            CHECK(0, "random roundtrip failed: x=%u g=%u got=%u", x, g, p4_gray_decode(g));
            break;
        }
        /* 任意格雷码也必须是编码的逆 */
        uint32_t x2 = p4_gray_decode(x);
        if (p4_gray_encode(x2) != x) {
            CHECK(0, "encode(decode(g)) != g for g=%u", x);
            break;
        }
    }
    printf("gray scalar: 65536 sequential + 200000 random roundtrips\n");
}

static void test_gray_batch(void) {
    enum { N = 1 << 20 };
    enum { NT = 1 << 21 };   /* >= 流式写阈值，覆盖非临时写路径 */
    uint32_t *orig = malloc((size_t)N * sizeof *orig);
    uint32_t *gray = malloc((size_t)N * sizeof *gray);
    uint32_t *back = malloc((size_t)N * sizeof *back);
    /* 大缓冲按 64 字节对齐，再整体偏移 1 个元素：同一组数据分别覆盖
     * “out 32 字节对齐走流式写”和“不对齐退回普通写”两条路径。 */
    uint32_t *big_gray_a = aligned_alloc(64, ((size_t)NT + 1) * sizeof *big_gray_a);
    uint32_t *big_back_a = aligned_alloc(64, ((size_t)NT + 1) * sizeof *big_back_a);
    if (!orig || !gray || !back || !big_gray_a || !big_back_a) {
        CHECK(0, "malloc failed");
        free(orig); free(gray); free(back); free(big_gray_a); free(big_back_a);
        return;
    }

    for (uint32_t i = 0; i < N; i++) orig[i] = i;   /* 覆盖 0..2^20-1 */
    size_t k = p4_gray_encode_batch(orig, gray, N);
    CHECK(k == N, "encode_batch returned %zu", k);
    k = p4_gray_decode_batch(gray, back, N);
    CHECK(k == N, "decode_batch returned %zu", k);
    CHECK(memcmp(orig, back, (size_t)N * sizeof *back) == 0,
          "batch roundtrip mismatch over %d values", N);

    for (int shift = 0; shift <= 1; shift++) {
        uint32_t *big_gray = big_gray_a + shift;
        uint32_t *big_back = big_back_a + shift;
        const char *tag = shift ? "nt-misaligned" : "nt-aligned";
        for (uint32_t i = 0; i < NT; i++) big_gray[i] = i % N;
        k = p4_gray_encode_batch(big_gray, big_back, NT);
        CHECK(k == NT, "%s: big encode failed", tag);
        for (uint32_t i = 0; i < NT; i++) {
            uint32_t want = p4_gray_encode(big_gray[i]);
            if (big_back[i] != want) {
                CHECK(0, "%s encode mismatch at %u: got %u want %u",
                      tag, i, big_back[i], want);
                break;
            }
        }
        k = p4_gray_decode_batch(big_back, big_gray, NT);
        CHECK(k == NT, "%s: big decode failed", tag);
        for (uint32_t i = 0; i < NT; i++) {
            uint32_t want = i % N;
            if (big_gray[i] != want) {
                CHECK(0, "%s decode mismatch at %u: got %u want %u",
                      tag, i, big_gray[i], want);
                break;
            }
        }
        printf("gray batch %s: %d values OK\n", tag, NT);
    }

    /* 全 64K 格雷码两两不同、覆盖完整 0..2^20-1 的往返已是强校验；
       再单独验证全部 32 位格雷码样本（随机）批量解码与标量一致 */
    srand(777);
    for (int i = 0; i < 4096; i++) {
        uint32_t g = ((uint32_t)rand() << 17) ^ ((uint32_t)rand() << 3) ^ (uint32_t)rand();
        uint32_t one = p4_gray_decode(g);
        uint32_t got;
        p4_gray_decode_batch(&g, &got, 1);
        if (got != one) { CHECK(0, "batch != scalar for g=%u", g); break; }
    }

    /* 原位往返：覆盖输入缓冲再解回来 */
    k = p4_gray_encode_batch(orig, orig, N);
    CHECK(k == N, "in-place encode failed");
    k = p4_gray_decode_batch(orig, orig, N);
    CHECK(k == N, "in-place decode failed");
    for (uint32_t i = 0; i < N; i++) {
        if (orig[i] != i) { CHECK(0, "in-place roundtrip failed at %u", i); break; }
    }

    /* 空指针/零长度约定 */
    CHECK(p4_gray_decode_batch(NULL, NULL, 0) == 0, "zero-length batch should return 0");
    CHECK(p4_gray_decode_batch(orig, NULL, 4) == 0, "null out should return 0");
    CHECK(p4_gray_encode_batch(NULL, gray, 4) == 0, "null in should return 0");

    printf("gray batch: 1M + 2M(nt) roundtrip, in-place, edge cases (kernel=%s)\n",
           p4_gray_kernel());
    free(orig); free(gray); free(back); free(big_gray_a); free(big_back_a);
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
    printf("gray 7 -> %u decode -> %u\n",
           p4_gray_encode(7u), p4_gray_decode(p4_gray_encode(7u)));
    printf("gray 8 -> %u decode -> %u (must be 8)\n",
           p4_gray_encode(8u), p4_gray_decode(p4_gray_encode(8u)));
    printf("b64_len 3 -> %u\n", p4_base64_len(3));

    test_gray_scalar();
    test_gray_batch();

    if (failures) {
        printf("\n%d CHECK(S) FAILED\n", failures);
        return 1;
    }
    printf("\nall checks passed\n");
    return 0;
}
