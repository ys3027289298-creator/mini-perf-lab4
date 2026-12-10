/* perf5 批量 popcount 验收测试：
 *   - 边界（0、全一、单 bit、最高位、补码负数对应的 uint32 词）逐个比对逐位判断；
 *   - 1 万 / 10 万 / 100 万 / 1000 万 四档，逐词与仓库里的逐位慢实现 p4_popcount
 *     比对，并用返回的总置位数交叉核对；
 *   - 重跑一次结果必须完全一致（确定性）；
 *   - 打印 C 内核每词纳秒数与单值调用口径，作为“单个 <= 2 ns”的原生侧证据
 *     （性能硬门槛在 bench/bench_popcount.py 里按任务书阈值判定）。
 * 任何正确性失败都返回非零，make test 会失败。
 */
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "perf4.h"

static uint32_t g_rng = 0x12345678u;

static uint32_t xr(void) {
    uint32_t x = g_rng;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    g_rng = x;
    return x;
}

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + 1e-9 * (double)ts.tv_nsec;
}

static int check_one(uint32_t x, int *fails) {
    unsigned ref = p4_popcount(x);              /* 逐位判断参考 */
    unsigned fast = p4_popcount_fast(x);
    uint8_t out[1] = {0};
    uint64_t sum = p4_popcount_batch(&x, 1, out);
    if (fast != ref || out[0] != ref || sum != (uint64_t)ref) {
        printf("  [FAIL] x=0x%08X ref=%u fast=%u out=%u sum=%llu\n",
               x, ref, fast, out[0], (unsigned long long)sum);
        (*fails)++;
        return 1;
    }
    return 0;
}

static int check_scale(size_t n) {
    uint32_t *in = (uint32_t *)malloc(n * sizeof(uint32_t));
    uint8_t *out = (uint8_t *)malloc(n);
    uint8_t *out2 = (uint8_t *)malloc(n);
    if (!in || !out || !out2) {
        printf("  [FAIL] n=%zu 分配失败\n", n);
        free(in); free(out); free(out2);
        return 1;
    }

    g_rng = 0x9E3779B9u ^ (uint32_t)(n * 2654435761u);
    for (size_t i = 0; i < n; i++) in[i] = xr();

    /* 每档都注入边界词，保证边界在大规模批次里也被逐词核验 */
    static const uint32_t special[] = {
        0x00000000u, 0xFFFFFFFFu, 0x00000001u, 0x80000000u,
        0xFFFFFFFEu, 0x7FFFFFFFu, 0x55555555u, 0xAAAAAAAAu,
        0x0F0F0F0Fu, 0xF0F0F0F0u, 0x0000FFFFu, 0xFFFF0000u,
        0x01010101u, 0x80808080u
    };
    size_t ns = sizeof(special) / sizeof(special[0]);
    for (size_t k = 0; k < ns && k < n; k++) in[k] = special[k];
    in[n - 1] = 0xFFFFFFFFu;
    if (n >= 2) in[n - 2] = 0x00000000u;
    if (n >= 3) in[n - 3] = 0x80000000u;

    uint64_t want_sum = 0;
    for (size_t i = 0; i < n; i++) want_sum += p4_popcount(in[i]);

    uint64_t got_sum = p4_popcount_batch(in, n, out);
    int fails = 0;
    if (got_sum != want_sum) {
        printf("  [FAIL] n=%zu 总位数 sum=%llu，逐位参考=%llu\n",
               n, (unsigned long long)got_sum, (unsigned long long)want_sum);
        fails++;
    }
    for (size_t i = 0; i < n; i++) {
        unsigned want = p4_popcount(in[i]);
        if (out[i] != want || out[i] > 32) {
            if (fails < 12)
                printf("  [FAIL] n=%zu i=%zu x=0x%08X got=%u want=%u\n",
                       n, i, in[i], out[i], want);
            fails++;
            if (fails > 20) break;
        }
    }

    p4_popcount_batch(in, n, out2);
    if (memcmp(out, out2, n) != 0) {
        printf("  [FAIL] n=%zu 两次结果不一致（非确定性）\n", n);
        fails++;
    }

    /* 性能：预热后取 7 次最佳（最能代表无调度干扰的内核吞吐） */
    for (int w = 0; w < 3; w++) p4_popcount_batch(in, n, out);
    double best = 1e9;
    for (int r = 0; r < 7; r++) {
        double t0 = now_s();
        p4_popcount_batch(in, n, out);
        double dt = now_s() - t0;
        if (dt < best) best = dt;
    }
    printf("scale n=%8zu kernel=%-6s best=%9.4f ms  %6.3f ns/elem  check_fails=%d\n",
           n, p4_popcount_kernel(), best * 1e3, best / (double)n * 1e9, fails);

    free(in); free(out); free(out2);
    return fails ? 1 : 0;
}

int main(void) {
    setbuf(stdout, NULL);
    int fails = 0;

    printf("kernel = %s\n", p4_popcount_kernel());

    /* 边界与补码负数对应的 32 位词（Python 侧负数 x & 0xFFFFFFFF 后即这些值） */
    const uint32_t cases[] = {
        0x00000000u, 0xFFFFFFFFu, 0x00000001u, 0x80000000u,
        0xFFFFFFFEu, 0x7FFFFFFFu, 0x55555555u, 0xAAAAAAAAu,
        (uint32_t)(int32_t)-1,        /* -1            -> 全一，32 */
        (uint32_t)(int32_t)-2,        /* -2            -> ...1110，31 */
        (uint32_t)(int32_t)-3,        /* -3            -> ...1101，30 */
        (uint32_t)(int32_t)-128,      /* -128          -> 0xFFFFFF80，25 */
        (uint32_t)(int32_t)-2147483648, /* INT_MIN     -> 0x80000000，1 */
        (uint32_t)(int32_t)-2147483647, /* INT_MIN+1   -> 0x80000001，2 */
        (uint32_t)-1000000000,
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++)
        check_one(cases[i], &fails);

    /* 全部单 bit 与全部反码单 bit */
    for (unsigned b = 0; b < 32; b++) {
        check_one(1u << b, &fails);
        check_one(~(1u << b), &fails);
    }

    const size_t sizes[] = {10000, 100000, 1000000, 10000000};
    for (size_t i = 0; i < sizeof(sizes) / sizeof(sizes[0]); i++)
        fails += check_scale(sizes[i]);

    /* 单值调用口径：2000 万次 p4_popcount_fast 整环计时（含分派与调用开销） */
    enum { N = 20000000 };
    uint32_t *probe = (uint32_t *)malloc(64 * sizeof(uint32_t));
    if (probe) {
        g_rng = 0xABCDEF01u;
        for (int i = 0; i < 64; i++) probe[i] = xr();
        uint64_t sink = 0;
        for (int w = 0; w < 1000; w++) sink += p4_popcount_fast(probe[w & 63]);
        double t0 = now_s();
        for (int i = 0; i < N; i++) sink += p4_popcount_fast(probe[i & 63]);
        double dt = now_s() - t0;
        printf("single p4_popcount_fast x %d: %.3f ns/call (sink=%llu)\n",
               N, dt / (double)N * 1e9, (unsigned long long)sink);
        free(probe);
    }

    printf("test_popcount_batch fails=%d\n", fails);
    return fails ? 1 : 0;
}
