#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include "perf4.h"

static uint32_t rng = 0x12345678u;
static uint32_t xr(void) { rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5; return rng; }

int main(void) {
    setbuf(stdout, NULL);
    uint32_t e = p4_fnv1a_fast((const uint8_t *)"", 0);
    printf("fnv1a_fast(空) -> %u (expect 2166136261)\n", e);
    if (e != 2166136261u) { printf("FAIL: 空输入不是偏移基值\n"); return 1; }

    const size_t sizes[] = {0, 1, 2, 3, 7, 255, 256, 257, 4095, 4096,
                            65535, 65536, 65537, 262143, 262144, 262145,
                            1000003, 1u << 20, (1u << 20) + 7, 1600000, 1600000 + 13};
    const int ns = (int)(sizeof(sizes) / sizeof(sizes[0]));
    for (int si = 0; si < ns; si++) {
        size_t n = sizes[si];
        uint8_t *buf = malloc(n ? n : 1);
        for (size_t i = 0; i < n; i++) buf[i] = (uint8_t)xr();
        uint32_t a = p4_fnv1a(buf, n);
        uint32_t b = p4_fnv1a_fast(buf, n);
        if (a != b) {
            printf("FAIL n=%zu: scalar=0x%08x fast=0x%08x\n", n, a, b);
            return 1;
        }
        free(buf);
    }
    printf("fnv1a_fast 与逐字节标量在 %d 种长度下全部一致\n", ns);
    return 0;
}
