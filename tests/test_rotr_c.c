#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>
#include "perf4.h"

static int fails = 0;
#define CHECK(cond) do { if (!(cond)) { printf("FAIL %s:%d  %s\n", __FILE__, __LINE__, #cond); fails++; } } while (0)

/* 任务书口径的逐位参考：把第 i 位搬到 (i+k) & 31。
 * 不用 (x<<k)|(x>>(32-k)) 的捷径，避免和实现同错。 */
static uint32_t rotr_task_ref_bitwise(uint32_t x, unsigned k) {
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
    printf("dispatch=%d workers=%u\n", p4_rotr_dispatch(), p4_rotr_workers());

    /* 任务书头条接线：转 5 后最低 5 位 == 原最高 5 位 */
    {
        uint32_t x = 0x80000000u;   /* 只有最高位（原最高 5 位 = 10000） */
        CHECK((p4_rotr_task_u32(x, 5) & 0x1Fu) == (x >> 27));
        CHECK(p4_rotr_task_u32(x, 5) == 0x00000010u); /* 最高位 -> 最低五位中的 bit4 */
        /* 原最高 5 位 = 11001（x=0xC8000000），转后应原样落到最低 5 位 */
        CHECK(p4_rotr_task_u32(0xC8000000u, 5) == 0x00000019u);
        /* 原最低 5 位（0x1F）不参与回绕，搬到 bit5..9 */
        CHECK(p4_rotr_task_u32(0x0000001Fu, 5) == 0x000003E0u);
        CHECK(p4_rotr_task_u32(0xFFFFFFFFu, 5) == 0xFFFFFFFFu);
        CHECK(p4_rotr_task_u32(1u, 1) == 0x00000002u);
        CHECK(p4_rotr_task_u32(0x80000000u, 1) == 1u);
    }

    /* 单值：所有 32 个 k（含 32/64 归一），一对边界值；
       并锁定任务口径与库内 p4_rotl 公式相同、与标准命名 p4_rotr 差一个反向移位 */
    uint32_t vals[] = { 0u, 1u, 0x80000000u, 0xFFFFFFFFu, 0x12345678u, 0xDEADBEEFu };
    for (size_t j = 0; j < sizeof vals / sizeof vals[0]; j++) {
        for (unsigned k = 0; k < 40; k++) {
            CHECK(p4_rotr_task_u32(vals[j], k) == rotr_task_ref_bitwise(vals[j], k));
            CHECK(p4_rotr_task_u32(vals[j], k) == p4_rotl(vals[j], k));
            unsigned kk = k & 31u;
            if (kk) CHECK(p4_rotr_task_u32(vals[j], k) == p4_rotr(vals[j], 32u - kk));
        }
    }

    /* 题目五条性质里的确定性三条 */
    const uint32_t x = 0xA5A51234u;
    CHECK(p4_rotr_task_u32(x, 0) == x);
    CHECK(p4_rotr_task_u32(x, 32) == x);
    CHECK(p4_rotr_task_u32(x, 64) == x);
    CHECK(p4_rotr_task_u32(p4_rotr_task_u32(x, 5), 5) == p4_rotr_task_u32(x, 10));
    CHECK(p4_rotr_task_u32(x, 5) == rotr_task_ref_bitwise(x, 5));
    CHECK(p4_rotr_task_u32(x, 1) == rotr_task_ref_bitwise(x, 1));

    /* 批量原地：每个 k，含边界值，逐元素对参考 */
    enum { N = 5000 };
    uint32_t *buf = malloc(N * sizeof *buf);
    uint32_t *ref = malloc(N * sizeof *ref);
    CHECK(buf && ref);
    for (size_t i = 0; i < N; i++) buf[i] = (uint32_t)(i * 2654435761u + 12345u);
    for (unsigned k = 0; k < 32; k++) {
        memcpy(ref, buf, N * sizeof *ref);
        for (size_t i = 0; i < N; i++) ref[i] = rotr_task_ref_bitwise(ref[i], k);
        p4_rotr_parallel(buf, N, k);
        CHECK(memcmp(buf, ref, N * sizeof *ref) == 0);
    }

    /* 再转 32 - k 应当复原（同一环移群） */
    for (size_t i = 0; i < N; i++) buf[i] = (uint32_t)(i * 0x9E3779B9u);
    uint32_t *orig = malloc(N * sizeof *orig);
    memcpy(orig, buf, N * sizeof *orig);
    p4_rotr_parallel(buf, N, 17);
    p4_rotr_parallel(buf, N, 15);
    CHECK(memcmp(buf, orig, N * sizeof *orig) == 0);

    /* 批量异址 vs 参考 */
    uint32_t *out = malloc(N * sizeof *out);
    memcpy(ref, orig, N * sizeof *ref);
    for (size_t i = 0; i < N; i++) ref[i] = rotr_task_ref_bitwise(ref[i], 9);
    CHECK(p4_rotr_batch(orig, N, out, 9) == 0);
    CHECK(memcmp(out, ref, N * sizeof *ref) == 0);

    /* k=0 / k=32 批量：原值，且不要求输出被改写（异址仍逐字拷贝） */
    p4_rotr_parallel(buf, N, 0);
    p4_rotr_parallel(buf, N, 32);
    CHECK(memcmp(buf, orig, N * sizeof *orig) == 0);
    CHECK(p4_rotr_batch(orig, N, out, 32) == 0);
    CHECK(memcmp(out, orig, N * sizeof *orig) == 0);

    /* 空指针与 n=0 */
    CHECK(p4_rotr_batch(NULL, 10, out, 5) == -1);
    CHECK(p4_rotr_batch(orig, 10, NULL, 5) == -1);
    CHECK(p4_rotr_batch(orig, 0, out, 5) == 0);
    p4_rotr_parallel(NULL, 10, 5);   /* 不崩即可 */
    p4_rotr_parallel(buf, 0, 5);

    /* 标量路径也对 */
    memcpy(ref, orig, N * sizeof *ref);
    for (size_t i = 0; i < N; i++) ref[i] = rotr_task_ref_bitwise(ref[i], 23);
    memcpy(buf, orig, N * sizeof *buf);
    p4_rotr_array_scalar(buf, N, 23);
    CHECK(memcmp(buf, ref, N * sizeof *ref) == 0);

    /* 大缓冲：2MiB*2 + 17 跨越线程块（4MiB 元素）边界附近的尾部 */
    size_t big_n = (size_t)(1 << 20) * 2 + 17;
    uint32_t *big = malloc(big_n * sizeof *big);
    CHECK(big != NULL);
    if (big) {
        for (size_t i = 0; i < big_n; i++) big[i] = (uint32_t)(i * 2246822519u);
        for (unsigned k = 1; k < 32; k += 7) {
            uint32_t *bigref = malloc(big_n * sizeof *bigref);
            CHECK(bigref != NULL);
            if (!bigref) break;
            for (size_t i = 0; i < big_n; i++) bigref[i] = rotr_task_ref_bitwise(big[i], k);
            p4_rotr_parallel(big, big_n, k);
            CHECK(memcmp(big, bigref, big_n * sizeof *bigref) == 0);
            free(bigref);
            for (size_t i = 0; i < big_n; i++) big[i] = (uint32_t)(i * 2246822519u);
        }
        free(big);
    }

    free(buf); free(ref); free(out); free(orig);
    printf(fails ? "TEST_ROTR_C failures=%d\n" : "TEST_ROTR_C checks... failures=0 -> PASS\n", fails);
    printf("dispatch=%d（可用 P4_ROTR_FORCE=scalar|avx2|avx512 覆盖）workers=%u\n",
           p4_rotr_dispatch(), p4_rotr_workers());
    return fails ? 1 : 0;
}
