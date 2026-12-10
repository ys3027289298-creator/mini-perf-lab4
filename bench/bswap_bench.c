/* bswap32 性能验收基准（C 侧，直接链 perf4.o）。
 *
 * 门槛（任务书判定条件）：
 *   G3 单个翻转 <= 3 ns：取“经导出 ABI 函数”的紧循环摊销值（含 call/ret
 *       与参数封送，比内联内核保守）；另打印内联内核 ns 与 rdtsc 依赖链延迟；
 *   G2 一百万个值批量 <= 3 ms：多轮取最小值抗调度/调频抖动，覆盖
 *       标量原地、SSSE3 分派原地、以及 Python 批量 API 使用的两缓冲拷贝入口；
 *   正确性由 tests/test_bswap_c.c 与本程序向量检查共同保证。
 * 输出稳定 key=value 行，末尾 BSWAP_C_RESULT=PASS/FAIL，失败退出码 1。
 */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "perf4.h"

#define N_WORDS        1000000u
#define SCALAR_ITERS   20000000u
#define SINGLE_LIMIT_NS 3.0
#define BATCH_LIMIT_MS  3.0
#define BATCH_ROUNDS    11
#define SCALAR_ROUNDS   5

static volatile uint32_t g_keep;

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}

#if defined(__x86_64__)
static uint64_t rdtsc(void) {
    unsigned lo, hi;
    __asm__ volatile("rdtsc" : "=a"(lo), "=d"(hi));
    return ((uint64_t)hi << 32) | lo;
}
#endif

static uint32_t pattern_word(size_t i) {
    return (uint32_t)((i + 1u) * 2654435761u);
}

static uint32_t ref_mask_bswap(uint32_t x) {
    return ((x & 0x000000FFu) << 24) | ((x & 0x0000FF00u) << 8)
         | ((x & 0x00FF0000u) >> 8) | ((x & 0xFF000000u) >> 24);
}

static int check_vectors(void) {
    static const struct { uint32_t in, want; } vec[] = {
        {0x00000000u, 0x00000000u},
        {0xFFFFFFFFu, 0xFFFFFFFFu},
        {0x11223344u, 0x44332211u},
        {0x01020304u, 0x04030201u},
        {0x80000000u, 0x00000080u},
    };
    int bad = 0;
    for (size_t i = 0; i < sizeof(vec) / sizeof(vec[0]); i++) {
        uint32_t got = p4_bswap32(vec[i].in);
        if (got != vec[i].want || p4_bswap32(p4_bswap32(vec[i].in)) != vec[i].in) {
            printf("BSWAP_C_VECTOR_FAIL in=0x%08x got=0x%08x want=0x%08x\n",
                   vec[i].in, got, vec[i].want);
            bad = 1;
        }
    }
    printf("BSWAP_C_CORRECTNESS=%s vectors=%zu\n", bad ? "FAIL" : "PASS",
           sizeof(vec) / sizeof(vec[0]));
    return bad;
}

/* 内联内核紧循环：纯内核吞吐（编译器可激进优化，仅作下限参照） */
static double bench_kernel_inline(size_t iters) {
    double best = 1e100;
    uint32_t acc = 0;
    for (int r = 0; r < SCALAR_ROUNDS; r++) {
        double t0 = now_s();
        for (size_t i = 0; i < iters; i++)
            acc += p4_bswap32_kernel(pattern_word(i) + (uint32_t)r);
        double dt = now_s() - t0;
        if (dt < best) best = dt;
    }
    g_keep = acc;
    return best * 1e9 / (double)iters;
}

/* 经导出 ABI 函数的紧循环：包含 call/ret 与参数封送，“单个调用”的保守度量 */
static double bench_abi_call(size_t iters) {
    double best = 1e100;
    uint32_t acc = 0;
    for (int r = 0; r < SCALAR_ROUNDS; r++) {
        double t0 = now_s();
        for (size_t i = 0; i < iters; i++)
            acc += p4_bswap32(pattern_word(i) + (uint32_t)r);
        double dt = now_s() - t0;
        if (dt < best) best = dt;
    }
    g_keep += acc;
    return best * 1e9 / (double)iters;
}

#if defined(__x86_64__)
/* 依赖链上的单次 bswap 延迟（rdtsc 周期数），防止编译器利用对合性优化掉链 */
static double bench_single_latency_cycles(void) {
    const size_t iters = 1000000;
    uint32_t x = 0x12345678u;
    __asm__ volatile("lfence" ::: "memory");
    uint64_t t0 = rdtsc();
    for (size_t i = 0; i < iters; i++)
        __asm__ volatile("bswap %0" : "+r"(x));
    uint64_t t1 = rdtsc();
    __asm__ volatile("lfence" ::: "memory");
    g_keep = x;
    return (double)(t1 - t0) / (double)iters;
}
#endif

/* 原地批量计时：每轮计时外重建数据，取最佳毫秒 */
static double bench_batch_inplace(void (*fn)(uint32_t *, size_t), uint32_t *a, size_t n) {
    double best_ms = 1e100;
    for (int r = 0; r < BATCH_ROUNDS; r++) {
        for (size_t i = 0; i < n; i++) a[i] = pattern_word(i);
        double t0 = now_s();
        fn(a, n);
        double dt_ms = (now_s() - t0) * 1e3;
        if (dt_ms < best_ms) best_ms = dt_ms;
        g_keep += a[n - 1];
    }
    return best_ms;
}

/* 两缓冲拷贝翻转计时（Python bswap_batch 的 C 入口形态） */
static double bench_batch_copy(const uint32_t *in, uint32_t *out, size_t n) {
    double best_ms = 1e100;
    for (int r = 0; r < BATCH_ROUNDS; r++) {
        for (size_t i = 0; i < n; i++) ((uint32_t *)in)[i] = pattern_word(i);
        double t0 = now_s();
        int rc = p4_bswap32_batch_words(in, n, out);
        double dt_ms = (now_s() - t0) * 1e3;
        if (rc != 0) { printf("BSWAP_C_BATCH_WORDS_RC_FAIL rc=%d\n", rc); return 1e9; }
        if (dt_ms < best_ms) best_ms = dt_ms;
        g_keep += out[n - 1];
    }
    return best_ms;
}

static int gate_ns(const char *name, double ns) {
    int ok = ns <= SINGLE_LIMIT_NS;
    printf("BSWAP_C_%s_NS=%.3f limit=%.1f %s\n", name, ns, SINGLE_LIMIT_NS,
           ok ? "PASS" : "FAIL");
    return ok ? 0 : 1;
}

static int gate_ms(const char *name, double ms) {
    int ok = ms <= BATCH_LIMIT_MS;
    printf("BSWAP_C_%s_1M_MS=%.4f limit=%.1f %s (%.3f ns/value)\n",
           name, ms, BATCH_LIMIT_MS, ok ? "PASS" : "FAIL",
           ms * 1e6 / N_WORDS);
    return ok ? 0 : 1;
}

int main(void) {
    setbuf(stdout, NULL);
    int rc = 0;

    printf("BSWAP32_C_INFO fast_path=%s cpu=%s\n",
           p4_bswap32_fast_path() ? "ssse3-pshufb" : "scalar-bswap",
           "x86_64");

    rc |= check_vectors();

    double kernel_ns = bench_kernel_inline(SCALAR_ITERS);
    printf("BSWAP_C_SCALAR_KERNEL_NS=%.3f (inline __builtin_bswap32, best of %d)\n",
           kernel_ns, SCALAR_ROUNDS);

    double abi_ns = bench_abi_call(SCALAR_ITERS);
    rc |= gate_ns("ABI_CALL", abi_ns);

#if defined(__x86_64__)
    printf("BSWAP_C_SINGLE_LATENCY_CYCLES=%.2f (dependency chain, rdtsc)\n",
           bench_single_latency_cycles());
#endif

    uint32_t *a = (uint32_t *)malloc(N_WORDS * sizeof(uint32_t));
    uint32_t *b = (uint32_t *)malloc(N_WORDS * sizeof(uint32_t));
    if (!a || !b) {
        printf("BSWAP_C_RESULT=FAIL reason=oom\n");
        free(a); free(b);
        return 1;
    }

    double scalar_ms = bench_batch_inplace(p4_bswap32_array_scalar, a, N_WORDS);
    rc |= gate_ms("BATCH_SCALAR", scalar_ms);

    double simd_ms = bench_batch_inplace(p4_bswap32_array, a, N_WORDS);
    rc |= gate_ms(p4_bswap32_fast_path() ? "BATCH_SIMD" : "BATCH_DISPATCH",
                  simd_ms);

    double copy_ms = bench_batch_copy(a, b, N_WORDS);
    rc |= gate_ms("BATCH_WORDS_COPY", copy_ms);

    /* 最后一轮 copy 的输出抽样对独立掩码参考 */
    int batch_ok = 1;
    for (size_t i = 0; i < N_WORDS; i += 997) {
        uint32_t want = ref_mask_bswap(pattern_word(i));
        if (b[i] != want) {
            batch_ok = 0;
            printf("BSWAP_C_BATCH_SAMPLE_FAIL i=%zu got=0x%08x want=0x%08x\n",
                   i, b[i], want);
            break;
        }
    }
    printf("BSWAP_C_BATCH_SAMPLE=%s\n", batch_ok ? "PASS" : "FAIL");
    if (!batch_ok) rc = 1;

    free(a);
    free(b);
    printf("BSWAP_C_RESULT=%s sink=0x%08x\n", rc ? "FAIL" : "PASS",
           (unsigned)g_keep);
    return rc ? 1 : 0;
}
