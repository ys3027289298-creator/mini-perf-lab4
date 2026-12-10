/* bswap32 性能验收基准（C 侧，直接链 perf4.o）。
 *
 * 验收门槛（题目要求）：
 *   单个转换 <= 3 ns（保守取“经 ABI 导出函数”的紧循环摊销值）；
 *   一百万个值批量 <= 3 ms（取多轮最小值，抗调度抖动）；
 *   正确性由 tests/test_bswap_c.c 与本程序开头的向量检查共同保证。
 *
 * 输出稳定的 key=value 行，末尾 BSWAP_C_RESULT=PASS/FAIL，失败退出码 1。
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
#define SCALAR_ITERS   100000000u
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

static uint64_t rdtsc(void) {
    unsigned lo, hi;
    __asm__ volatile("rdtsc" : "=a"(lo), "=d"(hi));
    return ((uint64_t)hi << 32) | lo;
}

static uint32_t pattern_word(size_t i) {
    return (uint32_t)((i + 1u) * 2654435761u);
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

/* 内联内核紧循环：纯内核吞吐（编译器可把循环优化得很激进，仅作下限参照） */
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

/* 经导出 ABI 函数的紧循环：包含 call/ret 与参数封送，是“单个调用”的保守度量 */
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

/* 依赖链上的单次 bswap 延迟（rdtsc 周期数）。
 * 直接用 volatile 内联汇编生成 bswap 链，防止编译器利用“翻转两次复原”
 * 把整条链优化掉；循环携带的依赖只有 bswap 本身，测得的就是其延迟。 */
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

/* 批量计时：每轮先在计时外重建数据，取多轮最小值（抗抢占/调频抖动） */
static double bench_batch(void (*fn)(uint32_t *, size_t), uint32_t *a, size_t n) {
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

static int gate_ns(const char *name, double ns) {
    int ok = ns <= SINGLE_LIMIT_NS;
    printf("BSWAP_C_%s_NS=%.3f limit=%.1f %s\n", name, ns, SINGLE_LIMIT_NS,
           ok ? "PASS" : "FAIL");
    return ok ? 0 : 1;
}

static int gate_ms(const char *name, double ms) {
    int ok = ms <= BATCH_LIMIT_MS;
    printf("BSWAP_C_%s_1M_MS=%.4f limit=%.1f %s (%.3f ns/value)\n",
           name, ms, BATCH_LIMIT_MS, ok ? "PASS" : "FAIL", ms * 1e6 / N_WORDS);
    return ok ? 0 : 1;
}

int main(void) {
    setbuf(stdout, NULL);
    int rc = 0;

    printf("BSWAP_C_INFO fast_path=%s cpu=%s\n",
           p4_bswap32_fast_path() ? "ssse3-pshufb" : "scalar-bswap",
           "x86_64");

    rc |= check_vectors();

    double kernel_ns = bench_kernel_inline(SCALAR_ITERS);
    printf("BSWAP_C_SCALAR_KERNEL_NS=%.3f (inline __builtin_bswap32, best of %d)\n",
           kernel_ns, SCALAR_ROUNDS);

    double abi_ns = bench_abi_call(SCALAR_ITERS);
    rc |= gate_ns("ABI_CALL", abi_ns);

    double cyc = bench_single_latency_cycles();
    printf("BSWAP_C_SINGLE_LATENCY_CYCLES=%.2f (dependency chain, rdtsc)\n", cyc);

    uint32_t *a = (uint32_t *)malloc(N_WORDS * sizeof(uint32_t));
    if (!a) { printf("BSWAP_C_RESULT=FAIL reason=oom\n"); return 1; }

    double scalar_ms = bench_batch(p4_bswap32_array_scalar, a, N_WORDS);
    rc |= gate_ms("BATCH_SCALAR", scalar_ms);

    double dispatch_ms = bench_batch(p4_bswap32_array, a, N_WORDS);
    rc |= gate_ms(p4_bswap32_fast_path() ? "BATCH_SIMD" : "BATCH_DISPATCH",
                  dispatch_ms);

    /* 批量结果正确性抽验：最后一轮 dispatch 后的数据必须等于参考翻转 */
    int batch_ok = 1;
    for (size_t i = 0; i < N_WORDS; i += 997) {
        uint32_t want = ((pattern_word(i) & 0x000000FFu) << 24)
                      | ((pattern_word(i) & 0x0000FF00u) << 8)
                      | ((pattern_word(i) & 0x00FF0000u) >> 8)
                      | ((pattern_word(i) & 0xFF000000u) >> 24);
        /* 最后一轮 bench_batch 跑的是 dispatch，且每轮重建后翻转一次 */
        if (a[i] != want) { batch_ok = 0; printf("BSWAP_C_BATCH_SAMPLE_FAIL i=%zu\n", i); break; }
    }
    printf("BSWAP_C_BATCH_SAMPLE=%s\n", batch_ok ? "PASS" : "FAIL");
    if (!batch_ok) rc = 1;

    free(a);
    printf("BSWAP_C_RESULT=%s sink=0x%08x\n", rc ? "FAIL" : "PASS", (unsigned)g_keep);
    return rc ? 1 : 0;
}
