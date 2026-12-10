#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include "perf4.h"

static int failures = 0;

static void check(unsigned got, unsigned want, const char *name) {
    if (got != want) {
        printf("FAIL %s: got %u want %u\n", name, got, want);
        failures++;
    }
}

/* 批量对拍标量参考，覆盖边界与逐位单 1。 */
static void test_clz_batch(void) {
    enum { N = 40 };
    uint32_t in[N], out[N];
    size_t k = 0;
    in[k++] = 0u;               /* 前导零 32 */
    in[k++] = 1u;               /* 31 */
    in[k++] = 0x80000000u;      /* 0：最高位为单一 1 */
    in[k++] = 0xFFFFFFFFu;      /* 0 */
    for (int b = 0; b < 32; b++) in[k++] = 1u << b;   /* 期望 31-b */
    in[k++] = 0x00010000u;      /* 15 */
    in[k++] = 0x7FFFFFFFu;      /* 1 */

    size_t ret = p4_clz_batch(in, out, k);
    check((unsigned)ret, (unsigned)k, "clz_batch return == n");
    for (size_t i = 0; i < k; i++) {
        unsigned want = p4_clz(in[i]);
        check(out[i], want, "clz_batch element");
    }
    /* 明确两个关键边界 */
    check(p4_clz(0u), 32u, "clz(0)==32");
    check(p4_clz(1u), 31u, "clz(1)==31");
    check(p4_clz(0x80000000u), 0u, "clz(0x80000000)==0");

    /* n=0 不应触碰内存，返回 0 */
    check((unsigned)p4_clz_batch(in, out, 0), 0u, "clz_batch empty");
    printf("clz_batch checked %zu elements, failures so far %d\n", k, failures);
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
    test_clz_batch();
    if (failures) {
        printf("TESTS FAILED: %d\n", failures);
        return 1;
    }
    printf("all C tests passed\n");
    return 0;
}
