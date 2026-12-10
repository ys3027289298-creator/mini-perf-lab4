#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include "perf4.h"

/* 参照实现：逐位慢编，带填充 */
static size_t ref_b32(const uint8_t *in, size_t n, char *out) {
    static const char B[32] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    size_t k = 0;
    uint32_t acc = 0;
    unsigned bits = 0;
    for (size_t i = 0; i < n; i++) {
        acc = (acc << 8) | in[i];
        bits += 8;
        while (bits >= 5) { out[k++] = B[(acc >> (bits - 5)) & 31u]; bits -= 5; }
    }
    if (bits) out[k++] = B[(acc << (5 - bits)) & 31u];
    while (k & 7) out[k++] = '=';
    out[k] = 0;
    return k;
}

static int test_base32(void) {
    int fails = 0;
    /* RFC 4648 向量 */
    static const struct { const char *in, *want; } vec[] = {
        {"", ""}, {"f", "MY======"}, {"fo", "MZXQ===="}, {"foo", "MZXW6==="},
        {"foob", "MZXW6YQ="}, {"fooba", "MZXW6YTB"}, {"foobar", "MZXW6YTBOI======"},
    };
    char got[700], want[700];
    for (size_t i = 0; i < sizeof vec / sizeof vec[0]; i++) {
        size_t n = strlen(vec[i].in);
        size_t k = p4_base32_encode((const uint8_t *)vec[i].in, n, got, sizeof got);
        if (strcmp(got, vec[i].want) || k != strlen(vec[i].want)) {
            printf("b32 FAIL \"%s\" -> \"%s\" (want \"%s\")\n", vec[i].in, got, vec[i].want);
            fails++;
        }
    }
    /* 全长度对照（覆盖 AVX2 主循环、尾部、各填充档） */
    uint8_t data[400];
    for (size_t i = 0; i < sizeof data; i++) data[i] = (uint8_t)(i * 37u + 11u);
    for (size_t n = 0; n <= sizeof data; n++) {
        size_t k = p4_base32_encode(data, n, got, sizeof got);
        size_t rk = ref_b32(data, n, want);
        if (k != rk || memcmp(got, want, rk)) {
            printf("b32 FAIL n=%zu\n", n);
            fails++;
        }
    }
    /* 容量语义：不足返回 0 且不写；富余补 NUL */
    memset(got, 0x55, sizeof got);
    if (p4_base32_encode(data, 5, got, 7) != 0 || got[0] != 0x55) {
        printf("b32 FAIL cap-too-small\n");
        fails++;
    }
    if (p4_base32_encode(data, 5, got, 9) != 8 || got[8] != 0) {
        printf("b32 FAIL cap-spare-nul\n");
        fails++;
    }
    printf("base32: %s\n", fails ? "FAIL" : "ok");
    return fails;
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
    return test_base32();
}
