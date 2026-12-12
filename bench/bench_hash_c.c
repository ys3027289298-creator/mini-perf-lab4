/*
 * p4_short_hash32 批量内核的纯 C 基准（不经过 ctypes）。
 * 构造与 bench/accept_hash.py 完全相同的一亿条规范 base62 短串语料，
 * 分别测标量与默认多线程路径，多轮取最佳，并做全量位图唯一性核对。
 *
 *   ./build/plain/bench_hash_c [nstr] [rounds]
 */
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "perf4.h"

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

static int cmp_double(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

static void time_path(const char *name, int mt, unsigned workers,
                      const uint8_t *data, const uint32_t *off, size_t n,
                      uint32_t seed, uint32_t *out, int rounds, size_t bytes) {
    double *ts = malloc((size_t)rounds * sizeof(double));
    /* 预热一轮：缺页、缓存、线程池之外的首次建立都不计时。 */
    if (mt) p4_hash_batch_packed_mt(data, off, n, seed, out, workers);
    else    p4_hash_batch_packed(data, off, n, seed, out);

    for (int r = 0; r < rounds; r++) {
        double t0 = now_s();
        if (mt) p4_hash_batch_packed_mt(data, off, n, seed, out, workers);
        else    p4_hash_batch_packed(data, off, n, seed, out);
        ts[r] = now_s() - t0;
    }
    double best = ts[0], sum = 0;
    for (int r = 0; r < rounds; r++) { if (ts[r] < best) best = ts[r]; sum += ts[r]; }
    qsort(ts, (size_t)rounds, sizeof(double), cmp_double);
    double med = ts[rounds / 2];
    printf("  %-14s workers=%-2u best=%8.2f ms  median=%8.2f ms  mean=%8.2f ms"
           "  %.2f ns/str  %.1f GB/s(读入+写出)\n",
           name, workers, best * 1e3, med * 1e3, sum / rounds * 1e3,
           best / (double)n * 1e9,
           (double)(bytes + n * 4) / best / 1e9);
    free(ts);
}

int main(int argc, char **argv) {
    setbuf(stdout, NULL);
    size_t n = (argc > 1) ? (size_t)strtoull(argv[1], NULL, 10) : 100000000ULL;
    int rounds = (argc > 2) ? atoi(argv[2]) : 7;
    if (rounds < 1) rounds = 1;
    uint32_t seed = P4_SHASH_DEFAULT_SEED;
    unsigned w = p4_hash_default_workers();

    printf("== bench_hash_c: n=%zu rounds=%d default_workers=%u seed=0x%08x ==\n",
           n, rounds, w, seed);

    size_t need = p4_hash_corpus_size(n);
    printf("corpus bytes = %zu (%.1f MB)\n", need, need / 1e6);
    uint8_t *data = malloc(need ? need : 1);
    uint32_t *off = malloc((n + 1) * sizeof(uint32_t));
    uint32_t *out = malloc(n * sizeof(uint32_t));
    if (!data || !off || !out) { printf("分配失败\n"); return 2; }

    double t0 = now_s();
    size_t got = p4_hash_corpus_build(data, off, n);
    double build_s = now_s() - t0;
    if (got != need) { printf("语料构造大小不符: %zu != %zu\n", got, need); return 2; }
    printf("corpus build = %.2f ms\n", build_s * 1e3);
    printf("empty hash   = 0x%08x\n", p4_short_hash32(data, 0, seed));

    time_path("scalar", 0, 1, data, off, n, seed, out, rounds, need);
    time_path("mt-default", 1, w, data, off, n, seed, out, rounds, need);
    if (w != 4) time_path("mt-4", 1, 4, data, off, n, seed, out, rounds, need);
    time_path("mt-8", 1, 8, data, off, n, seed, out, rounds, need);

    uint8_t *bits = calloc(P4_SHASH_BITSET_BYTES, 1);
    size_t distinct = 0;
    uint32_t dup = 0;
    int rc = p4_hash_unique_scan(out, n, bits, &distinct, &dup);
    printf("unique scan: rc=%d distinct=%zu/%zu dup=0x%08x -> %s\n",
           rc, distinct, n, dup, rc == 0 && distinct == n ? "ALL UNIQUE" : "COLLISION");
    free(bits);
    free(out);
    free(off);
    free(data);
    return (rc == 0 && distinct == n) ? 0 : 1;
}
