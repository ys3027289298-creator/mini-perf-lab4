/* bswap32 快路径正确性验收：断言式，任何一项失败返回 1。 */
#include <stdio.h>
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include "perf4.h"

static unsigned g_failures = 0;
static unsigned g_checks = 0;

#define CHECK(cond, ...) do { \
    g_checks++; \
    if (!(cond)) { g_failures++; printf("FAIL %s:%d: ", __FILE__, __LINE__); \
                   printf(__VA_ARGS__); printf("\n"); } \
} while (0)

static uint32_t ref_bswap(uint32_t x) {
    return ((x & 0x000000FFu) << 24) | ((x & 0x0000FF00u) << 8)
         | ((x & 0x00FF0000u) >> 8) | ((x & 0xFF000000u) >> 24);
}

static uint32_t lcg(uint32_t *s) {
    *s = (*s * 1664525u) + 1013904223u;
    return *s;
}

int main(void) {
    setbuf(stdout, NULL);

    /* 1) 题目点名的两个边界：0 与全 1 翻转后必须对得上 */
    CHECK(p4_bswap32(0x00000000u) == 0x00000000u, "zero -> 0 got 0x%08x", p4_bswap32(0));
    CHECK(p4_bswap32(0xFFFFFFFFu) == 0xFFFFFFFFu,
          "all-ones -> all-ones got 0x%08x", p4_bswap32(0xFFFFFFFFu));
    CHECK(p4_bswap32_kernel(0) == 0, "kernel zero");
    CHECK(p4_bswap32_kernel(0xFFFFFFFFu) == 0xFFFFFFFFu, "kernel all-ones");

    /* 2) 固定向量：逐字节反转的已知答案 */
    struct { uint32_t in, want; } vec[] = {
        {0x11223344u, 0x44332211u},
        {0x01020304u, 0x04030201u},
        {0x80000000u, 0x00000080u},
        {0x00000001u, 0x01000000u},
        {0xDEADBEEFu, 0xEFBEADDEu},
        {0x12345678u, 0x78563412u},
        {0xAABBCCDDu, 0xDDCCBBAAu},
    };
    for (size_t i = 0; i < sizeof(vec) / sizeof(vec[0]); i++) {
        uint32_t got_abi = p4_bswap32(vec[i].in);
        uint32_t got_inline = p4_bswap32_kernel(vec[i].in);
        CHECK(got_abi == vec[i].want,
              "abi  bswap(0x%08x)=0x%08x want 0x%08x", vec[i].in, got_abi, vec[i].want);
        CHECK(got_inline == vec[i].want,
              "inline bswap(0x%08x)=0x%08x want 0x%08x", vec[i].in, got_inline, vec[i].want);
        /* 调两次回到原值（对合性） */
        CHECK(p4_bswap32(p4_bswap32(vec[i].in)) == vec[i].in,
              "double bswap not involutive for 0x%08x", vec[i].in);
    }

    /* 3) 单值随机对拍 + 全边界字节模式 + 往返 */
    uint32_t seed = 0x9E3779B9u;
    for (unsigned i = 0; i < 200000; i++) {
        uint32_t x = lcg(&seed);
        CHECK(p4_bswap32(x) == ref_bswap(x), "random mismatch at i=%u x=0x%08x", i, x);
        CHECK(p4_bswap32(p4_bswap32(x)) == x, "roundtrip mismatch x=0x%08x", x);
    }
    for (unsigned a = 0; a < 256; a++) {
        uint32_t x = (uint32_t)a << 24 | (uint32_t)((a ^ 0x5A) & 0xFF) << 16
                   | (uint32_t)((a * 7) & 0xFF) << 8 | (uint32_t)(a ^ 0xFF);
        CHECK(p4_bswap32(x) == ref_bswap(x), "byte-pattern mismatch x=0x%08x", x);
        CHECK(p4_bswap32(p4_bswap32(x)) == x, "byte-pattern roundtrip x=0x%08x", x);
    }

    /* 4) 百万级批量：与独立参考逐字对拍，再翻一次复原 */
    const size_t N = 1000000;
    uint32_t *a = (uint32_t *)malloc(N * sizeof(uint32_t));
    uint32_t *orig = (uint32_t *)malloc(N * sizeof(uint32_t));
    uint8_t *out = (uint8_t *)malloc(N * sizeof(uint32_t));
    CHECK(a && orig && out, "malloc failed");
    if (a && orig && out) {
        seed = 0x12345678u;
        for (size_t i = 0; i < N; i++) { a[i] = lcg(&seed); orig[i] = a[i]; }

        p4_bswap32_array(a, N);                 /* 可能走 SIMD 分派 */
        for (size_t i = 0; i < N; i++)
            CHECK(a[i] == ref_bswap(orig[i]),
                  "batch dispatch mismatch i=%zu got=0x%08x want=0x%08x",
                  i, a[i], ref_bswap(orig[i]));

        p4_bswap32_array_scalar(a, N);         /* 标量路径：当前应等于 orig */
        for (size_t i = 0; i < N; i++)
            CHECK(a[i] == orig[i],
                  "scalar second-swap mismatch i=%zu got=0x%08x orig=0x%08x",
                  i, a[i], orig[i]);

        p4_bswap32_array(a, N);                /* 再翻一次：dispatch 路径复原 */
        for (size_t i = 0; i < N; i++)
            CHECK(a[i] == ref_bswap(orig[i]),
                  "batch re-swap mismatch i=%zu", i);
        p4_bswap32_array(a, N);
        int rt_ok = 1;
        for (size_t i = 0; i < N; i++) if (a[i] != orig[i]) { rt_ok = 0; break; }
        CHECK(rt_ok, "batch double-roundtrip failed");

        /* 字节拷贝 API：结果应与参考一致，且源不变 */
        int rc = p4_bswap32_bytes_copy((const uint8_t *)orig, N * 4, out);
        CHECK(rc == 0, "bytes_copy rc=%d", rc);
        int copy_ok = 1, src_ok = 1;
        for (size_t i = 0; i < N; i++) {
            uint32_t got; memcpy(&got, out + i * 4, 4);
            if (got != ref_bswap(orig[i])) copy_ok = 0;
            uint32_t src; memcpy(&src, (const uint8_t *)orig + i * 4, 4);
            if (src != orig[i]) src_ok = 0;
        }
        CHECK(copy_ok, "bytes_copy content mismatch");
        CHECK(src_ok, "bytes_copy modified source");

        /* 原地字节 API 与错误码 */
        memcpy(out, orig, N * 4);
        rc = p4_bswap32_bytes_inplace(out, N * 4);
        CHECK(rc == 0, "bytes_inplace rc=%d", rc);
        int inplace_ok = 1;
        for (size_t i = 0; i < N; i++) {
            uint32_t got; memcpy(&got, out + i * 4, 4);
            if (got != ref_bswap(orig[i])) { inplace_ok = 0; break; }
        }
        CHECK(inplace_ok, "bytes_inplace content mismatch");
        CHECK(p4_bswap32_bytes_inplace(NULL, 4) == -1, "null buf should be -1");
        CHECK(p4_bswap32_bytes_inplace(out, 3) == -2, "len%%4!=0 should be -2");
        CHECK(p4_bswap32_bytes_copy(NULL, 4, out) == -1, "null in should be -1");
        CHECK(p4_bswap32_bytes_copy((const uint8_t *)orig, 5, out) == -2,
              "copy odd len should be -2");
        /* 空缓冲区合法 */
        CHECK(p4_bswap32_bytes_inplace(out, 0) == 0, "zero len should be 0");
        p4_bswap32_array(NULL, 0); /* 不应崩溃 */

        printf("BSWAP_C_FAST_PATH=%s\n", p4_bswap32_fast_path() ? "ssse3" : "scalar");
        free(a); free(orig); free(out);
    }

    printf("TEST_BSWAP_C checks=%u failures=%u -> %s\n",
           g_checks, g_failures, g_failures ? "FAIL" : "PASS");
    return g_failures ? 1 : 0;
}
