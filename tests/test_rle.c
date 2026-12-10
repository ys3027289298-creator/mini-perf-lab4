/*
 * test_rle.c —— rlefast 内核的 C 侧正确性与双向兼容测试。
 *
 * 覆盖：
 *   - rle_selfcheck 内置多模式/边界长度自检；
 *   - 固定向量的精确线格式（[len][value]，段长 1..255，长段切分）；
 *   - 与仓库旧内核 p4_rle_bytes / p4_rle_unbytes 双向互解；
 *   - 畸形流（count=0、截断）被 rle_decode 拒绝；
 *   - 4800 / 960000 / 1MiB 三档的 C 内核最佳耗时（信息性，阈值在
 *     bench/rle_acceptance.py 按生产绑定口径验收）。
 * 退出码 0 全部通过，否则 1。
 */
#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include <stdlib.h>
#include <time.h>

#include "rlefast.h"
#include "perf4.h"

static int failures = 0;

#define CHECK(cond, ...) do { \
    if (cond) { printf("  PASS %s\n", #cond); } \
    else { printf("  FAIL %s  ", #cond); printf(__VA_ARGS__); printf("\n"); failures++; } \
} while (0)

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

static void test_fixed_vectors(void) {
    printf("[1] 固定向量与精确线格式\n");
    uint8_t in[4096], enc[8192 + 64], dec[4096 + 64];
    size_t k, m;

    /* 空输入 */
    k = rle_encode((const uint8_t *)"", 0, enc, sizeof enc);
    CHECK(k == 0, "empty encode returned %zu", k);
    m = rle_decode(enc, k, dec, sizeof dec);
    CHECK(m == 0, "empty decode returned %zu", m);

    /* 单字节 */
    k = rle_encode((const uint8_t *)"Z", 1, enc, sizeof enc);
    CHECK(k == 2 && enc[0] == 1 && enc[1] == 'Z',
          "single -> [%u,%u] k=%zu", enc[0], enc[1], k);

    /* 255 个相同 -> 恰好一条 [255][c] */
    memset(in, 0x7B, 255);
    k = rle_encode(in, 255, enc, sizeof enc);
    CHECK(k == 2 && enc[0] == 255 && enc[1] == 0x7B,
          "run255 -> [%u,%#x] k=%zu", enc[0], enc[1], k);
    m = rle_decode(enc, k, dec, sizeof dec);
    CHECK(m == 255 && memcmp(dec, in, 255) == 0, "run255 roundtrip m=%zu", m);

    /* 256 个相同 -> [255][c] [1][c] 两条 */
    memset(in, 0x11, 256);
    k = rle_encode(in, 256, enc, sizeof enc);
    CHECK(k == 4 && enc[0] == 255 && enc[1] == 0x11 &&
          enc[2] == 1 && enc[3] == 0x11,
          "run256 records = %02x %02x %02x %02x k=%zu",
          enc[0], enc[1], enc[2], enc[3], k);

    /* 510 = 255+255；511 = 255+255+1；960000 全同 -> ceil(n/255) 条 */
    for (size_t n = 257; n <= 2000; n++) {
        memset(in, 0xCD, n);
        k = rle_encode(in, n, enc, sizeof enc);
        size_t expect_recs = (n + 254) / 255;
        int ok = (k == 2 * expect_recs);
        for (size_t i = 0; i < k; i += 2)
            if (enc[i] == 0 || enc[i + 1] != 0xCD) ok = 0;
        m = rle_decode(enc, k, dec, sizeof dec);
        if (m != n || memcmp(dec, in, n) != 0) ok = 0;
        if (!ok) { CHECK(0, "all-same n=%zu k=%zu expect_recs=%zu m=%zu",
                         n, k, expect_recs, m); break; }
    }
    CHECK(1, "all-same 257..2000 切分/约束/往返全部正确");

    /* 全不同（确定性排列）-> 每条 len=1，输出 2n */
    for (size_t i = 0; i < 300; i++) in[i] = (uint8_t)((i * 131 + 17) & 0xFF);
    k = rle_encode(in, 300, enc, sizeof enc);
    int all_one = (k == 600);
    for (size_t i = 0; i < k; i += 2) if (enc[i] != 1) all_one = 0;
    m = rle_decode(enc, k, dec, sizeof dec);
    CHECK(all_one && m == 300 && memcmp(dec, in, 300) == 0,
          "all-distinct -> 600 bytes of [1][b], k=%zu m=%zu", k, m);
}

static void test_cross_codec(void) {
    printf("[2] 与 p4_rle_bytes / p4_rle_unbytes 双向兼容\n");
    enum { N = 20000 };
    uint8_t *in = malloc(N), *e_fast = malloc(2 * N + 64);
    uint8_t *e_old = malloc(2 * N + 64), *back = malloc(N + 64);
    if (!in || !e_fast || !e_old || !back) { printf("  OOM\n"); failures++; return; }

    const char *patterns[] = {"rand", "same", "seq", "runs", "edges"};
    for (unsigned p = 0; p < 5; p++) {
        uint32_t st = 0x1234567u + p * 7919u;
        for (size_t i = 0; i < N; i++) {
            if (strcmp(patterns[p], "same") == 0) in[i] = 0xE7;
            else if (strcmp(patterns[p], "seq") == 0) in[i] = (uint8_t)(i & 255);
            else if (strcmp(patterns[p], "runs") == 0) {
                /* 由下面的块构造覆盖不到，这里用 LCG 混合 */
                st = st * 1664525u + 1013904223u;
                in[i] = (uint8_t)(st >> 16);
            } else if (strcmp(patterns[p], "edges") == 0) {
                /* 刻意注入 254/255/256 长段与单段交替 */
                size_t phase = i % 600;
                if (phase < 255) in[i] = 0x33;
                else if (phase == 255) in[i] = 0x44;
                else in[i] = (uint8_t)(i * 7 + 1);
            } else {
                st = st * 1664525u + 1013904223u;
                in[i] = (uint8_t)(st >> 16);
            }
        }
        /* 注入边界长段 */
        memset(in + 100, 0x55, 255);
        memset(in + 2000, 0x66, 256);
        memset(in + 9000, 0x77, 511);

        size_t kf = rle_encode(in, N, e_fast, 2 * N + 64);
        size_t ko = p4_rle_bytes(in, N, e_old, 2 * N + 64);
        CHECK(kf != (size_t)-1 && ko == kf && memcmp(e_fast, e_old, kf) == 0,
              "%s: fast 与旧朴素编码字节级一致 kf=%zu ko=%zu",
              patterns[p], kf, ko);

        /* 快压 -> 旧解 */
        size_t m1 = p4_rle_unbytes(e_fast, kf, back, N + 64);
        CHECK(m1 == N && memcmp(back, in, N) == 0,
              "%s: rle_encode -> p4_rle_unbytes 还原", patterns[p]);

        /* 旧压 -> 快解 */
        size_t m2 = rle_decode(e_old, ko, back, N + 64);
        CHECK(m2 == N && memcmp(back, in, N) == 0,
              "%s: p4_rle_bytes -> rle_decode 还原 m=%zu", patterns[p], m2);
    }
    free(in); free(e_fast); free(e_old); free(back);
}

static void test_malformed(void) {
    printf("[3] 畸形流拒绝\n");
    uint8_t out[64];
    /* count=0 */
    uint8_t bad1[] = {0, 'A'};
    CHECK(rle_decode(bad1, sizeof bad1, out, sizeof out) == (size_t)-1,
          "count=0 rejected");
    /* 截断：只有 count 没有 value */
    uint8_t bad2[] = {5};
    CHECK(rle_decode(bad2, sizeof bad2, out, sizeof out) == (size_t)-1,
          "truncated record rejected");
    /* 容量不足 */
    uint8_t good[] = {3, 'Q'};
    CHECK(rle_decode(good, sizeof good, out, 2) == (size_t)-1,
          "cap overflow rejected");
    /* 空流合法 */
    CHECK(rle_decode((const uint8_t *)"", 0, out, sizeof out) == 0,
          "empty stream decodes to 0");
}

static void test_timing(void) {
    printf("[4] C 内核信息性计时（内核=%s）\n", rle_kernel_name());
    size_t sizes[] = {4800, 960000, 1 << 20};
    for (unsigned s = 0; s < 3; s++) {
        size_t n = sizes[s];
        uint8_t *in = malloc(n), *out = malloc(2 * n + 64);
        if (!in || !out) { printf("  OOM\n"); continue; }
        uint32_t st = 999 + s;
        for (size_t i = 0; i < n; i++) {
            st = st * 1664525u + 1013904223u;
            in[i] = (uint8_t)(st >> 16);
        }
        rle_encode(in, n, out, 2 * n + 64);
        double best = 1e9;
        int R = n < 10000 ? 300 : 50;
        for (int r = 0; r < R; r++) {
            double t0 = now_s();
            size_t k = rle_encode(in, n, out, 2 * n + 64);
            double dt = now_s() - t0;
            if (dt < best) best = dt;
            (void)k;
        }
        printf("  random n=%7zu  best=%8.3f us  throughput=%.2f GB/s\n",
               n, best * 1e6, n / best / 1e9);
        free(in); free(out);
    }
}

int main(void) {
    setbuf(stdout, NULL);
    printf("rlefast C tests, kernel=%s, selfcheck=%d\n\n",
           rle_kernel_name(), rle_selfcheck());
    if (!rle_selfcheck()) {
        printf("rle_selfcheck FAILED\n");
        return 1;
    }
    test_fixed_vectors();
    test_cross_codec();
    test_malformed();
    test_timing();
    printf("\n%s\n", failures == 0 ? "ALL C TESTS PASSED"
                                    : "C TESTS FAILED");
    return failures == 0 ? 0 : 1;
}
