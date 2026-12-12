/* 纯 C 基准：测 p4_bitmap_pext 本体耗时 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "perf4.h"

static double now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1e3 + ts.tv_nsec / 1e6;
}

int main(void) {
    size_t cases[] = {100000000, 200000000};
    for (int c = 0; c < 2; c++) {
        size_t nbits = cases[c];
        size_t nbyte = nbits / 8;
        uint8_t *data = malloc(nbyte), *mask = malloc(nbyte), *out = malloc(nbyte);
        srand(1234);
        for (size_t i = 0; i < nbyte; i++) { data[i] = (uint8_t)rand(); mask[i] = (uint8_t)rand(); }

        size_t ones = p4_bitmap_pext(data, mask, out, nbits); /* 预热 */
        double best = 1e9;
        for (int r = 0; r < 10; r++) {
            double t0 = now_ms();
            ones = p4_bitmap_pext(data, mask, out, nbits);
            double dt = now_ms() - t0;
            if (dt < best) best = dt;
        }
        /* 校验：返回值 == 掩码 popcount；data==mask 时输出 1 的个数应等于返回值 */
        size_t mask_pc = 0;
        for (size_t i = 0; i < nbyte; i++) mask_pc += (size_t)__builtin_popcount((unsigned)mask[i]);
        size_t chk = p4_bitmap_pext(mask, mask, out, nbits);
        size_t out_pc = 0;
        for (size_t i = 0; i < nbyte; i++) out_pc += (size_t)__builtin_popcount((unsigned)out[i]);
        int ok = (ones == mask_pc) && (chk == mask_pc) && (out_pc == mask_pc);
        printf("%zu bits: best %.2f ms (mask_pc=%zu ret=%zu self-compact pc=%zu %s)\n",
               nbits, best, mask_pc, ones, out_pc, ok ? "OK" : "BAD");
        free(data); free(mask); free(out);
    }
    return 0;
}
