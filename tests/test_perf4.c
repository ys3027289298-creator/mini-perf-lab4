#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "perf4.h"

typedef int (*decode_fn)(const char *, size_t, uint8_t *, size_t);

static int hex_path_selftest(const char *label, decode_fn dec) {
    int fails = 0;
    printf("[%s] selftest ...\n", label);

    /* 1. 随机往返，并与慢实现逐字节对拍 */
    enum { NMAX = 4096, TRIALS = 2000 };
    uint8_t raw[NMAX], out_slow[NMAX], out_fast[NMAX];
    char hex[2 * NMAX + 1];
    unsigned seed = 0x12345678u;
    for (int t = 0; t < TRIALS; t++) {
        seed = seed * 1103515245u + 12345u;
        size_t n = 1 + (seed >> 16) % NMAX;
        for (size_t i = 0; i < n; i++) {
            seed = seed * 1103515245u + 12345u;
            raw[i] = (uint8_t)(seed >> 16);
        }
        size_t hlen = (size_t)p4_hex_encode(raw, n, hex, sizeof hex);

        int rs = p4_hex_decode(hex, hlen, out_slow, sizeof out_slow);
        int rf = dec(hex, hlen, out_fast, sizeof out_fast);
        if (rs != (int)n || rf != (int)n || memcmp(out_fast, raw, n) != 0
            || memcmp(out_slow, out_fast, n) != 0) {
            printf("  FAIL roundtrip trial=%d n=%zu rs=%d rf=%d\n", t, n, rs, rf);
            if (++fails > 10) return fails;
        }
    }

    /* 2. 大写 / 混合大小写 */
    static const char mixed[] = "AbCdEf0123456789aBcF";
    uint8_t mout[16];
    int mr = dec(mixed, strlen(mixed), mout, sizeof mout);
    static const uint8_t expect[] = {0xAB,0xCD,0xEF,0x01,0x23,0x45,0x67,0x89,0xAB,0xCF};
    if (mr != 10 || memcmp(mout, expect, 10) != 0) { printf("  FAIL mixed-case\n"); fails++; }

    /* 3. 边界：奇长必失败 */
    if (dec("abc", 3, mout, sizeof mout) != -1) {
        printf("  FAIL odd length accepted\n"); fails++;
    }
    if (dec("", 0, mout, sizeof mout) != 0) {
        printf("  FAIL empty input\n"); fails++;
    }

    /* 4. 各位置注入非十六进制字符，必失败且不写越界 */
    for (size_t pos = 0; pos < 64; pos++) {
        char bad[65];
        memset(bad, 'a', sizeof bad);
        bad[pos] = (pos % 3 == 0) ? 'g' : (pos % 3 == 1 ? 'z' : '/');
        if (dec(bad, 64, mout, sizeof mout) != -1) {
            printf("  FAIL invalid char at %zu accepted\n", pos); fails++;
        }
    }
    /* 落在向量段尾部之外的非法字符（走 scalar 收尾）也要挡住 */
    {
        char bad[80];
        memset(bad, '9', sizeof bad);
        bad[78] = ' ';                 /* 标量收尾段内 */
        if (dec(bad, 80, mout, sizeof mout) != -1) {
            printf("  FAIL invalid tail char accepted\n"); fails++;
        }
    }

    /* 5. 容量不足必失败 */
    if (dec("01020304", 8, mout, 3) != -1) {
        printf("  FAIL cap overflow accepted\n"); fails++;
    }

    /* 6. 向量整段（32/16 字符）及其前后非整除长度都要正确 */
    for (size_t nbytes = 1; nbytes <= 80; nbytes++) {
        uint8_t r[96], o[96];
        char h[193];
        for (size_t i = 0; i < nbytes; i++) r[i] = (uint8_t)(i * 7 + 3);
        p4_hex_encode(r, nbytes, h, sizeof h);
        if (dec(h, 2 * nbytes, o, sizeof o) != (int)nbytes
            || memcmp(r, o, nbytes) != 0) {
            printf("  FAIL length sweep n=%zu\n", nbytes); fails++;
        }
    }
    printf("[%s] selftest: %s (%d failures)\n", label, fails ? "FAIL" : "OK", fails);
    return fails;
}

/* 给强制路径入口套上与分发器相同的签名 */
static int force_scalar(const char *in, size_t n, uint8_t *o, size_t c)
{ return p4_hex_decode_forced(in, n, o, c, "scalar"); }
static int force_ssse3(const char *in, size_t n, uint8_t *o, size_t c)
{ return p4_hex_decode_forced(in, n, o, c, "ssse3"); }
static int force_avx2(const char *in, size_t n, uint8_t *o, size_t c)
{ return p4_hex_decode_forced(in, n, o, c, "avx2"); }

static int hex_fast_selftest(void) {
    int fails = 0;
    printf("hex_fast dispatch path -> %s\n", p4_hex_fast_path());
    fails += hex_path_selftest("dispatch", p4_hex_decode_fast);
    fails += hex_path_selftest("scalar", force_scalar);
#if defined(__x86_64__) || defined(__i386__)
    fails += hex_path_selftest("ssse3", force_ssse3);
    fails += hex_path_selftest("avx2", force_avx2);
#endif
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
    int fails = hex_fast_selftest();
    return fails ? 1 : 0;
}
