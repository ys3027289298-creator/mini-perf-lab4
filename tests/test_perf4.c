#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include "perf4.h"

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

    /* 位图快速统计：fast / 规范入口 必须与原始逐位基线完全一致，
       扫描 0..4100 位 × 全零/全一/随机三种模式，并在尾字节填充位
       故意写垃圾，验证 nbits 非字节整数倍时的掩码语义。 */
    {
        uint8_t buf[520];
        unsigned seed = 0x12345678u;
        for (size_t nbits = 0; nbits <= 4100; nbits++) {
            size_t nbytes = (nbits + 7) / 8;
            for (int mode = 0; mode < 3; mode++) {
                for (size_t i = 0; i < nbytes; i++) {
                    seed = seed * 1103515245u + 12345u;
                    uint8_t r = (uint8_t)(seed >> 16);
                    buf[i] = mode == 0 ? 0x00 : (mode == 1 ? 0xFF : r);
                }
                if (nbytes != 0 && (nbits % 8) != 0 && mode != 0)
                    buf[nbytes - 1] |= (uint8_t)(0xFFu << (nbits % 8));
                size_t expect = p4_bitmap_count_slow(buf, nbits);
                size_t got_fast = p4_bitmap_count_fast(buf, nbits);
                size_t got_entry = p4_bitmap_count(buf, nbits);
                if (got_fast != expect || got_entry != expect) {
                    printf("BM MISMATCH nbits=%zu mode=%d slow=%zu fast=%zu entry=%zu\n",
                           nbits, mode, expect, got_fast, got_entry);
                    return 1;
                }
            }
        }
        static uint8_t big[1 << 16];
        uint64_t st = 0xABCDEF1234567890ULL;
        for (size_t i = 0; i < sizeof big; i++) {
            st ^= st << 13; st ^= st >> 7; st ^= st << 17;
            big[i] = (uint8_t)(st >> 33);
        }
        size_t expect_big = p4_bitmap_count_slow(big, sizeof big * 8);
        size_t got_big = p4_bitmap_count_fast(big, sizeof big * 8);
        printf("bm sweep 0..4100 bits x3 + 64KiB random -> %s (big=%zu)\n",
               got_big == expect_big ? "OK" : "FAIL", got_big);
        if (got_big != expect_big) return 1;
        if (p4_bitmap_count(NULL, 0) != 0) { printf("bm empty guard FAIL\n"); return 1; }
    }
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
    return 0;
}
