/*
 * p4_short_hash32 / 批量打包入口 / 唯一性位图的 C 单元测试。
 * 用法：./build/plain/test_hash_batch；全部通过退出 0，否则退出 1。
 */
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "perf4.h"

static int g_fail = 0;
static int g_checks = 0;

#define CHECK(cond, msg) do { \
    g_checks++; \
    if (!(cond)) { g_fail++; printf("  [FAIL] %s (%s:%d)\n", msg, __FILE__, __LINE__); } \
} while (0)

static uint32_t hx(const uint8_t *s, size_t n) {
    return p4_short_hash32(s, n, P4_SHASH_DEFAULT_SEED);
}

int main(void) {
    setbuf(stdout, NULL);
    printf("== test_hash_batch ==\n");
    printf("default workers = %u\n", p4_hash_default_workers());

    /* 1) 固定向量（与 bench/accept_hash.py 的 Python oracle 同规格算出）。 */
    CHECK(hx((const uint8_t *)"", 0) == 0x93ED0281u, "empty vector");
    CHECK(hx((const uint8_t *)"0", 1) == 0x7B9F0FC1u, "token \"0\" vector");
    CHECK(hx((const uint8_t *)"a", 1) == 0xDEBB84E8u, "token \"a\" vector");
    CHECK(hx((const uint8_t *)"z", 1) == 0xFE6669D3u, "token \"z\" vector");
    CHECK(hx((const uint8_t *)"A", 1) == 0xC542FAE2u, "token \"A\" vector");
    CHECK(hx((const uint8_t *)"hello", 5) == 0xFC18F993u, "\"hello\" vector");
    CHECK(hx((const uint8_t *)"abcdefghij", 10) == 0xED42D43Fu, "10-char vector");
    printf("empty hash = 0x%08x (expect 0x93ED0281, 非零)\n", hx((const uint8_t *)"", 0));

    /* 2) 题面判据 3/4 的最小形态：空串有值且非零；长度 1 与空不同。 */
    uint32_t h0 = hx((const uint8_t *)"", 0);
    CHECK(h0 != 0, "空串哈希非零");
    const char *onechars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";
    for (size_t i = 0; i < 62; i++) {
        uint32_t h1 = hx((const uint8_t *)&onechars[i], 1);
        CHECK(h1 != h0, "每个单字符串都不同于空串");
    }

    /* 3) 确定性：同一串两次相同。 */
    const uint8_t *msg = (const uint8_t *)"the quick brown fox jumps over 42 lazy dogs";
    CHECK(hx(msg, strlen((const char *)msg)) == hx(msg, strlen((const char *)msg)),
          "同串两次一致");

    /* 4) 语料构造契约：小规模 nstr 下偏移、内容、大小全部自洽。 */
    size_t ns_list[] = {1, 2, 3, 62, 63, 64, 100, 1000, 100000};
    for (size_t t = 0; t < sizeof(ns_list) / sizeof(ns_list[0]); t++) {
        size_t nstr = ns_list[t];
        size_t need = p4_hash_corpus_size(nstr);
        uint8_t *data = malloc(need ? need : 1);
        uint32_t *off = malloc((nstr + 1) * sizeof(uint32_t));
        CHECK(data && off, "语料缓冲分配");
        size_t got = p4_hash_corpus_build(data, off, nstr);
        CHECK(got == need, "corpus_size == build 返回字节数");
        CHECK(off[0] == 0 && off[nstr] == (uint32_t)got, "off 边界");
        CHECK(off[1] == 0, "第 0 条是空串（off[1]==off[0]）");
        for (size_t i = 0; i < nstr; i++)
            CHECK(off[i] <= off[i + 1], "偏移单调");
        if (nstr >= 38) {
            /* 语料 i=37 对应 j=36 -> base62 "a"。 */
            CHECK(off[38] - off[37] == 1, "\"a\" 长度 1");
            CHECK(data[off[37]] == 'a', "语料[37] == \"a\"");
        }
        if (nstr >= 2) {
            CHECK(data[0] == '0', "语料[1] == \"0\"");
        }

        /* 5) 批量标量结果与逐条单串内核完全一致（含空串）。 */
        uint32_t *batch = malloc(nstr * sizeof(uint32_t));
        CHECK(p4_hash_batch_packed(data, off, nstr, P4_SHASH_DEFAULT_SEED, batch) == 0,
              "标量批量返回 0");
        for (size_t i = 0; i < nstr; i++) {
            size_t len = off[i + 1] - off[i];
            uint32_t expect = p4_short_hash32(data + off[i], len, P4_SHASH_DEFAULT_SEED);
            CHECK(batch[i] == expect, "批量==单条");
        }

        /* 6) 多线程入口与标量一致（4 线程）。 */
        if (nstr >= 256) {
            uint32_t *mt = malloc(nstr * sizeof(uint32_t));
            CHECK(p4_hash_batch_packed_mt(data, off, nstr, P4_SHASH_DEFAULT_SEED, mt, 4) == 0,
                  "MT 批量返回 0");
            CHECK(p4_u32_array_equal(batch, mt, nstr), "MT==标量");
            free(mt);
        }

        /* 7) 全量唯一性位图：小语料上也必须两两不同。 */
        uint8_t *bits = calloc(P4_SHASH_BITSET_BYTES, 1);
        size_t distinct = 0;
        uint32_t dup = 0;
        int rc = p4_hash_unique_scan(batch, nstr, bits, &distinct, &dup);
        CHECK(rc == 0 && distinct == nstr, "语料哈希全唯一");
        free(bits);

        free(batch);
        free(off);
        free(data);
    }

    /* 8) 位图碰撞检出：人为制造一个重复值。 */
    {
        enum { M = 4096 };
        uint32_t *h = malloc(M * sizeof(uint32_t));
        for (int i = 0; i < M; i++) h[i] = 0x10000000u + (uint32_t)i * 2654435761u;
        h[100] = h[7];  /* 强制碰撞 */
        uint8_t *bits = calloc(P4_SHASH_BITSET_BYTES, 1);
        size_t distinct = 0;
        uint32_t dup = 0;
        int rc = p4_hash_unique_scan(h, M, bits, &distinct, &dup);
        CHECK(rc == 1, "碰撞返回 1");
        CHECK(dup == h[7], "首个重复值被记录");
        CHECK(distinct == (size_t)M - 1, "不同值计数 = n-1");
        free(bits);
        free(h);
    }

    /* 9) 参数防御。 */
    CHECK(p4_hash_batch_packed(NULL, NULL, 0, 0, NULL) == -1, "空指针拒绝");
    {
        uint32_t dummy = 0;
        uint8_t bits[16];
        size_t d = 0; uint32_t dp = 0;
        CHECK(p4_hash_unique_scan(NULL, 1, bits, &d, &dp) == -1, "scan 空指针拒绝");
        CHECK(p4_u32_array_equal(&dummy, NULL, 1) == 0, "equal 空指针返回 0");
    }

    printf("== test_hash_batch: %d checks, %d failures ==\n", g_checks, g_fail);
    return g_fail ? 1 : 0;
}
