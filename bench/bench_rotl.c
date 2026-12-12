#define _GNU_SOURCE
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <sys/mman.h>
#include "perf4.h"

static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + 1e-9 * t.tv_nsec;
}

static uint32_t *alloc_u32(size_t n, int huge, int touch) {
    size_t bytes = n * sizeof(uint32_t);
    void *p = NULL;
    if (posix_memalign(&p, 64, bytes) != 0) return NULL;
    if (huge) madvise(p, bytes, MADV_HUGEPAGE);
    if (touch) memset(p, 0x5A, bytes);
    return p;
}

int main(int argc, char **argv) {
    size_t n = argc > 1 ? strtoull(argv[1], NULL, 10) : 300000000ull;
    int huge = argc > 2 ? atoi(argv[2]) : 0;
    size_t bytes = n * sizeof(uint32_t);
    printf("n=%zu  %.3f GB per buffer  workers=%u dispatch=%d huge=%d\n",
           n, bytes / 1e9, p4_rotl_workers(), p4_rotl_dispatch(), huge);

    uint32_t *a = alloc_u32(n, huge, 1);
    uint32_t *b = alloc_u32(n, huge, 1);
    if (!a || !b) { printf("alloc failed\n"); return 1; }
    for (size_t i = 0; i < n; i++) a[i] = (uint32_t)(i * 2654435761u + (i >> 7));

    int rounds = argc > 3 ? atoi(argv[3]) : 7;
    for (int which = 0; which < 3; which++) {
        double best = 1e9, sum = 0;
        for (int r = 0; r < rounds; r++) {
            double t0 = now();
            if (which == 0) p4_rotl_parallel(a, n, 5);
            else if (which == 1) p4_rotl_batch(a, n, b, 5);
            else { p4_rotl_array_scalar(a, n, 5); }
            double t = now() - t0;
            if (t < best) best = t;
            sum += t;
            if (which != 2) { /* rotate back so data isn't all-same afterwards? no need */ }
        }
        const char *name = which == 0 ? "inplace" : which == 1 ? "copy" : "scalar";
        printf("  %-8s best %8.2f ms  mean %8.2f ms  %7.2f GB/s(best)  %.3f ns/value\n",
               name, best * 1e3, sum / rounds * 1e3,
               2.0 * bytes / best / 1e9, best / n * 1e9);
    }
    /* 正确性抽查（copy 路径，用一份未动过的 c） */
    uint32_t *c = alloc_u32(n, huge, 1);
    for (size_t i = 0; i < n; i++) c[i] = (uint32_t)(i * 40503u + 7);
    p4_rotl_batch(c, n, b, 11);
    size_t step = n / 20000 ? n / 20000 : 1;
    int bad = 0;
    for (size_t i = 0; i < n; i += step) {
        uint32_t x = c[i];
        if (b[i] != ((x << 11) | (x >> 21))) bad++;
    }
    printf("  correctness bad=%d\n", bad);
    return 0;
}
