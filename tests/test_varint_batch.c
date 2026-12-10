/*
 * 批量 LEB128 / zigzag 的正确性与边界测试（断言式，失败返回非 0）。
 * 同时验证批量输出与单值 p4_varint_encode 的线格式逐字节一致。
 */
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "perf4.h"

static int failures = 0;

#define CHECK(cond) do { \
    if (!(cond)) { \
        printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
        failures++; \
    } \
} while (0)

static void test_edges(void) {
    uint64_t edge[] = {
        0, 1, 2, 127, 128, 129, 255, 256,
        16383, 16384, 16385,
        (1ULL << 21) - 1, 1ULL << 21,
        (1ULL << 28) - 1, 1ULL << 28,
        (1ULL << 35) - 1, 1ULL << 35,
        (1ULL << 42) - 1, 1ULL << 42,
        (1ULL << 49) - 1, 1ULL << 49,
        (1ULL << 56) - 1, 1ULL << 56,
        (1ULL << 63) - 1, 1ULL << 63,
        UINT64_MAX,
        0x0102030405060708ULL,
        0x8000000000000000ULL
    };
    size_t n = sizeof(edge) / sizeof(edge[0]);

    /* 零必须是一个字节 0x00 */
    uint8_t z[16];
    size_t zl = p4_varint_encode_batch(&(uint64_t){0}, 1, z, sizeof z);
    CHECK(zl == 1 && z[0] == 0x00);

    /* 每个值 <= 10 字节；整批上界成立 */
    uint8_t *buf = malloc(p4_varint_bound(n));
    size_t len = p4_varint_encode_batch(edge, n, buf, p4_varint_bound(n));
    CHECK(len > 0 && len <= n * 10);

    /* 与单值编码器逐字节一致 */
    size_t off = 0;
    for (size_t i = 0; i < n; i++) {
        uint8_t one[16];
        size_t l1 = p4_varint_encode(edge[i], one, sizeof one);
        CHECK(l1 >= 1 && l1 <= 10);
        CHECK(off + l1 <= len);
        CHECK(memcmp(buf + off, one, l1) == 0);
        off += l1;
    }
    CHECK(off == len);

    /* 批量解码回来 */
    uint64_t *back = malloc(n * sizeof(uint64_t));
    size_t rc = p4_varint_decode_batch(buf, len, back, n);
    CHECK(rc == n);
    for (size_t i = 0; i < n; i++)
        CHECK(back[i] == edge[i]);

    /* 终止字节计数 */
    CHECK(p4_varint_count_terms(buf, len) == n);

    /* UINT64_MAX 的标准 10 字节形态 */
    uint64_t mx = UINT64_MAX;
    uint8_t mb[16];
    size_t ml = p4_varint_encode_batch(&mx, 1, mb, sizeof mb);
    static const uint8_t expect_max[10] = {
        0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x01};
    CHECK(ml == 10 && memcmp(mb, expect_max, 10) == 0);

    free(back);
    free(buf);
}

static void test_random_fuzz(unsigned seed, size_t n) {
    uint64_t *in = malloc(n * sizeof(uint64_t));
    uint8_t *out = malloc(n * 10);
    uint64_t *back = malloc(n * sizeof(uint64_t));
    srand(seed);
    for (size_t i = 0; i < n; i++)
        in[i] = ((uint64_t)rand() << 32) | (uint32_t)rand();

    size_t len = p4_varint_encode_batch(in, n, out, n * 10);
    CHECK(len >= n && len <= n * 10);
    size_t rc = p4_varint_decode_batch(out, len, back, n);
    CHECK(rc == n);
    CHECK(memcmp(in, back, n * sizeof(uint64_t)) == 0);
    CHECK(p4_varint_count_terms(out, len) == n);

    /* 小值分布（流水表主键/金额常见区间）再来一轮 */
    for (size_t i = 0; i < n; i++)
        in[i] = (uint64_t)(rand() % 5000000) + (i & 0xFFFF);
    len = p4_varint_encode_batch(in, n, out, n * 10);
    rc = p4_varint_decode_batch(out, len, back, n);
    CHECK(rc == n);
    CHECK(memcmp(in, back, n * sizeof(uint64_t)) == 0);

    free(in); free(out); free(back);
}

static void test_errors(void) {
    uint64_t dummy_out[4];

    /* 截断：一个带续位的字节后流结束 */
    uint8_t trunc[] = {0x80};
    CHECK(p4_varint_decode_batch(trunc, sizeof trunc, dummy_out, 4) ==
          (size_t)-1);

    /* 11 个续位字节 -> 超长 */
    uint8_t too_long[11];
    memset(too_long, 0x80, 11);
    too_long[10] = 0x00; /* 即使终止，也已超过 10 字节 */
    CHECK(p4_varint_decode_batch(too_long, sizeof too_long, dummy_out, 4) ==
          (size_t)-1);

    /* 第 10 字节有效位溢出（payload > 1） */
    uint8_t overflow10[10] = {
        0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x02};
    CHECK(p4_varint_decode_batch(overflow10, sizeof overflow10,
                                 dummy_out, 4) == (size_t)-1);

    /* 输出容量不足 */
    uint64_t vals[3] = {1, 2, 3};
    uint8_t small[2];
    CHECK(p4_varint_encode_batch(vals, 3, small, sizeof small) == 0);

    /* maxn 太小 */
    uint8_t ok[] = {0x01, 0x02, 0x03};
    uint64_t one[1];
    CHECK(p4_varint_decode_batch(ok, sizeof ok, one, 1) == (size_t)-1);

    /* 空流 */
    CHECK(p4_varint_decode_batch((const uint8_t *)"", 0, dummy_out, 4) == 0);
    CHECK(p4_varint_encode_batch(vals, 0, small, sizeof small) == 0);
}

static void test_zigzag(void) {
    int64_t zv[] = {0, 1, -1, 2, -2, 127, -128, 128, -129,
                    INT64_MAX, INT64_MIN, 0x123456789ABCDEF0LL};
    size_t n = sizeof(zv) / sizeof(zv[0]);
    uint8_t *buf = malloc(n * 10);
    int64_t *back = malloc(n * sizeof(int64_t));

    size_t len = p4_zigzag_encode_batch(zv, n, buf, n * 10);
    CHECK(len <= n * 10);
    /* 与单值 zigzag + 单值 varint 一致 */
    size_t off = 0;
    for (size_t i = 0; i < n; i++) {
        uint64_t z = p4_zigzag_encode(zv[i]);
        uint8_t one[16];
        size_t l1 = p4_varint_encode(z, one, sizeof one);
        CHECK(memcmp(buf + off, one, l1) == 0);
        off += l1;
    }
    CHECK(off == len);

    size_t rc = p4_zigzag_decode_batch(buf, len, back, n);
    CHECK(rc == n);
    for (size_t i = 0; i < n; i++)
        CHECK(back[i] == zv[i]);

    /* 0 的 zigzag 仍是 0 -> 单字节 0x00 */
    int64_t zero = 0;
    uint8_t zb[16];
    CHECK(p4_zigzag_encode_batch(&zero, 1, zb, sizeof zb) == 1 && zb[0] == 0);

    free(buf); free(back);
}

int main(void) {
    setvbuf(stdout, NULL, _IONBF, 0);
    test_edges();
    test_random_fuzz(12345, 100000);
    test_random_fuzz(999, 1000000);
    test_errors();
    test_zigzag();
    if (failures) {
        printf("test_varint_batch: %d FAILURE(S)\n", failures);
        return 1;
    }
    printf("test_varint_batch: ALL TESTS PASSED "
           "(edges + 1.1M fuzz + error paths + zigzag)\n");
    return 0;
}
