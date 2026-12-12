#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>
#include "perf4.h"

static int fails = 0;
#define CHECK(cond) do { if (!(cond)) { printf("FAIL %s:%d  %s\n", __FILE__, __LINE__, #cond); fails++; } } while (0)

/* 逐位参考：不用 (x<<k)|(x>>(32-k)) 的捷径，避免和实现同错。 */
static uint32_t rotl_ref_bitwise(uint32_t x, unsigned k) {
    k &= 31u;
    if (!k) return x;
    uint32_t r = 0;
    for (unsigned i = 0; i < 32; i++) {
        if (x & (1u << i)) r |= 1u << ((i + k) & 31u);
    }
    return r;
}

int main(void) {
    setbuf(stdout, NULL);
    printf("dispatch=%d workers=%u\n", p4_rotl_dispatch(), p4_rotl_workers());

    /* 单值：所有 32 个 k，一对边界值 */
    uint32_t vals[] = { 0u, 1u, 0x80000000u, 0xFFFFFFFFu, 0x12345678u, 0xDEADBEEFu };
    for (size_t j = 0; j < sizeof vals / sizeof vals[0]; j++) {
        for (unsigned k = 0; k < 40; k++) {
            CHECK(p4_rotl_u32(vals[j], k) == rotl_ref_bitwise(vals[j], k));
            CHECK(p4_rotl(vals[j], k) == rotl_ref_bitwise(vals[j], k));
        }
    }

    /* 三位判据：转 0 位 == 原值，转 32 位 == 原值，转两次 5 == 转一次 10 */
    const uint32_t x = 0xA5A51234u;
    CHECK(p4_rotl(x, 0) == x);
    CHECK(p4_rotl(x, 32) == x);
    CHECK(p4_rotl(x, 64) == x);
    CHECK(p4_rotl(p4_rotl(x, 5), 5) == p4_rotl(x, 10));
    CHECK(p4_rotl(x, 5) == rotl_ref_bitwise(x, 5));

    /* 批量原地：每个 k，含边界值，逐元素对参考 */
    enum { N = 5000 };
    uint32_t *buf = malloc(N * sizeof *buf);
    uint32_t *ref = malloc(N * sizeof *ref);
    CHECK(buf && ref);
    for (size_t i = 0; i < N; i++) buf[i] = (uint32_t)(i * 2654435761u + 12345u);
    for (unsigned k = 0; k < 32; k++) {
        memcpy(ref, buf, N * sizeof *ref);
        for (size_t i = 0; i < N; i++) ref[i] = rotl_ref_bitwise(ref[i], k);
        p4_rotl_parallel(buf, N, k);
        CHECK(memcmp(buf, ref, N * sizeof *ref) == 0);
    }

    /* 再转 32 - k 应当复原 */
    for (size_t i = 0; i < N; i++) buf[i] = (uint32_t)(i * 0x9E3779B9u);
    uint32_t *orig = malloc(N * sizeof *orig);
    memcpy(orig, buf, N * sizeof *orig);
    p4_rotl_parallel(buf, N, 17);
    p4_rotl_parallel(buf, N, 15);
    CHECK(memcmp(buf, orig, N * sizeof *orig) == 0);

    /* 批量异址 vs 原地 */
    uint32_t *out = malloc(N * sizeof *out);
    memcpy(ref, orig, N * sizeof *ref);
    for (size_t i = 0; i < N; i++) ref[i] = rotl_ref_bitwise(ref[i], 9);
    CHECK(p4_rotl_batch(orig, N, out, 9) == 0);
    CHECK(memcmp(out, ref, N * sizeof *ref) == 0);

    /* k=0 / k=32 批量：原值 */
    p4_rotl_parallel(buf, N, 0);
    p4_rotl_parallel(buf, N, 32);
    CHECK(memcmp(buf, orig, N * sizeof *orig) == 0);

    /* 空指针与 n=0 */
    CHECK(p4_rotl_batch(NULL, 10, out, 5) == -1);
    CHECK(p4_rotl_batch(orig, 10, NULL, 5) == -1);
    CHECK(p4_rotl_batch(orig, 0, out, 5) == 0);
    p4_rotl_parallel(NULL, 10, 5);   /* 不崩即可 */
    p4_rotl_parallel(buf, 0, 5);

    /* 标量路径也对 */
    memcpy(ref, orig, N * sizeof *ref);
    for (size_t i = 0; i < N; i++) ref[i] = rotl_ref_bitwise(ref[i], 23);
    memcpy(buf, orig, N * sizeof *buf);
    p4_rotl_array_scalar(buf, N, 23);
    CHECK(memcmp(buf, ref, N * sizeof *ref) == 0);

    /* 大缓冲：特意用 1<<20 * 2 + 17 跨越线程块尾部的标量收尾 */
    size_t big_n = (size_t)(1 << 20) * 2 + 17;
    uint32_t *big = malloc(big_n * sizeof *big);
    CHECK(big != NULL);
    if (big) {
        for (size_t i = 0; i < big_n; i++) big[i] = (uint32_t)(i * 2246822519u);
        for (unsigned k = 1; k < 32; k += 7) {
            uint32_t *bigref = malloc(big_n * sizeof *bigref);
            CHECK(bigref != NULL);
            if (!bigref) break;
            for (size_t i = 0; i < big_n; i++) bigref[i] = rotl_ref_bitwise(big[i], k);
            p4_rotl_parallel(big, big_n, k);
            CHECK(memcmp(big, bigref, big_n * sizeof *bigref) == 0);
            free(bigref);
            for (size_t i = 0; i < big_n; i++) big[i] = (uint32_t)(i * 2246822519u);
        }
        free(big);
    }

    free(buf); free(ref); free(out); free(orig);
    printf(fails ? "TEST_ROTL_C failures=%d\n" : "TEST_ROTL_C checks... failures=0 -> PASS\n", fails);
    printf("dispatch=%d（可用 P4_ROTL_FORCE=scalar|avx2|avx512 覆盖）\n",
           p4_rotl_dispatch());
    return fails ? 1 : 0;
}
