#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include "perf4.h"

static int fails = 0;

#define CHECK(cond, msg) do { \
    if (cond) { printf("ok   %s\n", msg); } \
    else { printf("FAIL %s\n", msg); fails++; } \
} while (0)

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

    /* ---- 批量 varint：往返、边界、长度上限、损坏流 ---- */
    uint64_t vals[] = {
        0ull, 1ull, 127ull, 128ull, 16383ull, 16384ull,
        0xFFFFFFFFull, 0x100000000ull,
        0x7FFFFFFFFFFFFFFFull, 0xFFFFFFFFFFFFFFFFull,
        300ull, 300ull, 300ull
    };
    size_t n = sizeof(vals) / sizeof(vals[0]);
    uint8_t stream[sizeof(vals) * 10];
    size_t nb = p4_varint_encode_batch(vals, n, stream, sizeof stream);
    CHECK(nb > 0, "batch encode 非空");
    CHECK(p4_varint_count(stream, nb) == n, "varint_count 等于输入个数");

    /* 每个整数不超过 10 字节：逐值单编核对最大长度 */
    size_t max_len = 0;
    for (size_t i = 0; i < n; i++) {
        uint8_t one[10];
        size_t L = p4_varint_encode(vals[i], one, sizeof one);
        if (L > max_len) max_len = L;
    }
    CHECK(max_len <= 10, "单值编码长度 <= 10 字节");

    /* 最大 uint64 必须正好 10 字节，0 必须 1 字节 */
    uint8_t one[16];
    CHECK(p4_varint_encode(0, one, sizeof one) == 1, "0 编为 1 字节");
    CHECK(p4_varint_encode(0xFFFFFFFFFFFFFFFFull, one, sizeof one) == 10,
          "UINT64_MAX 编为 10 字节");
    uint64_t dec_one = 0;
    size_t dl = p4_varint_decode(one, 10, &dec_one);
    CHECK(dl == 10 && dec_one == 0xFFFFFFFFFFFFFFFFull, "UINT64_MAX 单值解回一致");

    uint64_t decoded[64] = {0};
    size_t got = 0;
    int rc = p4_varint_decode_batch(stream, nb, decoded, 64, &got);
    CHECK(rc == 0 && got == n, "批量解码返回 0 且个数一致");
    int roundtrip_ok = 1;
    for (size_t i = 0; i < n; i++)
        if (decoded[i] != vals[i]) roundtrip_ok = 0;
    CHECK(roundtrip_ok, "批量往返与原值完全一致（含 0 与 UINT64_MAX 边界）");

    /* 同一套字节流再解一次，确认可重复解码 */
    uint64_t decoded2[64] = {0};
    size_t got2 = 0;
    rc = p4_varint_decode_batch(stream, nb, decoded2, 64, &got2);
    CHECK(rc == 0 && got2 == n &&
          memcmp(decoded, decoded2, n * sizeof(uint64_t)) == 0,
          "同一字节流可被同一套接口重复解回");

    /* 容量不足：编码返回 0，解码返回 -1 */
    CHECK(p4_varint_encode_batch(vals, n, stream, 1) == 0, "容量不足编码返回 0");
    CHECK(p4_varint_decode_batch(stream, nb, decoded, 1, &got) == -1,
          "输出容量不足解码返回 -1");

    /* 截断流（结尾续位字节没有终止字节）必须报错 */
    uint8_t trunc[4] = {0x80u, 0x80u, 0x01u, 0x80u};
    uint64_t tmp[8];
    CHECK(p4_varint_decode_batch(trunc, sizeof trunc, tmp, 8, &got) == -1,
          "截断流解码返回 -1");

    /* 第 10 字节超过 1 位（超出 uint64）必须报错 */
    uint8_t bad10[10] = {0x80,0x80,0x80,0x80,0x80,0x80,0x80,0x80,0x80,0x02};
    CHECK(p4_varint_decode_batch(bad10, 10, tmp, 8, &got) == -1,
          "超 uint64 的 10 字节值返回 -1");
    /* 合法的第 10 字节（仅最低位）应解成功 */
    uint8_t good10[10] = {0x80,0x80,0x80,0x80,0x80,0x80,0x80,0x80,0x80,0x01};
    CHECK(p4_varint_decode_batch(good10, 10, tmp, 8, &got) == 0 &&
          tmp[0] == 0x8000000000000000ull, "第 10 字节仅 1 位时正确解回");

    /* 空批 */
    CHECK(p4_varint_encode_batch(NULL, 0, stream, 0) == 0, "空批编码返回 0 字节");
    CHECK(p4_varint_decode_batch(stream, 0, decoded, 64, &got) == 0 && got == 0,
          "空流解码返回 0 个值");

    if (fails) { printf("\n%d 项失败\n", fails); return 1; }
    printf("\n全部通过\n");
    return 0;
}
