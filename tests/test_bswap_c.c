/* bswap32 字节序翻转 C 侧正确性验收。
 *
 * 任务书口径：
 *   - 结果与“逐字节搬移”完全一致：本文件的 byte_move_flip 是最朴素的
 *     每 4 字节组 [0,1,2,3] -> [3,2,1,0] 搬移参考，批量输出逐字节 memcmp；
 *   - 翻两次回到原值（批量拷贝翻转后再原地翻一次，整缓冲 memcmp）；
 *   - 四个字节各自的位置一直对：256 个字节值 × 4 个源位置全矩阵；
 *   - 0 与 0xFFFFFFFF 两个边界在每档规模中注入并逐词核验；
 *   - 1 万 / 10 万 / 100 万 / 1000 万四档逐档全量对拍；
 *   - 错误码（空指针、长度非 4 倍数）。
 * 性能门槛（单值 <= 3 ns、100 万 <= 3 ms）在 bench/bswap_bench.c 判定，
 * 本文件只打印原生侧耗时证据。任何失败返回非零，make test 即失败。
 */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "perf4.h"

static unsigned long g_checks = 0;
static int g_fails = 0;

static void check(int cond, const char *msg) {
    g_checks++;
    if (!cond) {
        g_fails++;
        if (g_fails <= 30) printf("  [FAIL] %s\n", msg);
    }
}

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

/* 四路掩码参考（与 src/perf4.c 里既有 p4_to_le32 同一表达式） */
static uint32_t ref_mask_bswap(uint32_t x) {
    return ((x & 0x000000FFu) << 24) | ((x & 0x0000FF00u) << 8)
         | ((x & 0x00FF0000u) >> 8) | ((x & 0xFF000000u) >> 24);
}

/* 逐字节搬移参考：不依赖任何位运算/内置函数，只搬四个字节的位置 */
static void ref_byte_move(const uint8_t *in, uint8_t *out, size_t bytes) {
    for (size_t i = 0; i + 4 <= bytes; i += 4) {
        out[i + 0] = in[i + 3];
        out[i + 1] = in[i + 2];
        out[i + 2] = in[i + 1];
        out[i + 3] = in[i + 0];
    }
}

static void test_vectors_and_positions(void) {
    static const struct { uint32_t in, want; } vec[] = {
        {0x00000000u, 0x00000000u},
        {0xFFFFFFFFu, 0xFFFFFFFFu},
        {0x00000001u, 0x01000000u},
        {0x01000000u, 0x00000001u},
        {0x80000000u, 0x00000080u},
        {0x00000080u, 0x80000000u},
        {0x11223344u, 0x44332211u},
        {0x01020304u, 0x04030201u},
        {0xDEADBEEFu, 0xEFBEADDEu},
        {0xCAFEBABEu, 0xBEBAFECAu},
    };
    for (size_t i = 0; i < sizeof(vec) / sizeof(vec[0]); i++) {
        uint32_t got = p4_bswap32(vec[i].in);
        char msg[128];
        snprintf(msg, sizeof msg, "vector 0x%08X -> 0x%08X want 0x%08X",
                 vec[i].in, got, vec[i].want);
        check(got == vec[i].want, msg);
        check(p4_bswap32(got) == vec[i].in, "double swap must restore vector");
    }

    /* 字节位置全矩阵：值 b 放在第 p 个字节（小端内存位置 p），
     * 翻转后必须出现在第 3-p 个字节，整字等于 b << (8*(3-p))。 */
    for (unsigned p = 0; p < 4; p++) {
        for (unsigned b = 0; b < 256; b++) {
            uint32_t x = (uint32_t)b << (8 * p);
            uint32_t want = (uint32_t)b << (8 * (3 - p));
            uint32_t got = p4_bswap32(x);
            char msg[160];
            snprintf(msg, sizeof msg, "position matrix p=%u b=0x%02X: "
                     "0x%08X got 0x%08X want 0x%08X", p, b, x, got, want);
            check(got == want, msg);

            uint8_t inb[4], outb[4] = {0};
            memcpy(inb, &x, 4);  /* 本机小端：inb[p] == b */
            int rc = p4_bswap32_bytes_copy(inb, 4, outb);
            snprintf(msg, sizeof msg, "byte matrix p=%u b=0x%02X rc=%d "
                     "out=%02x%02x%02x%02x", p, b, rc,
                     outb[0], outb[1], outb[2], outb[3]);
            check(rc == 0 && outb[3 - p] == (uint8_t)b, msg);
        }
    }
    printf("  position matrix 4x256 done\n");
}

static void test_random_scalars(void) {
    g_rng = 0xABCDEF01u;
    for (int i = 0; i < 200000; i++) {
        uint32_t x = xr();
        uint32_t want = ref_mask_bswap(x);
        uint32_t got = p4_bswap32(x);
        char msg[128];
        snprintf(msg, sizeof msg, "random scalar i=%d x=0x%08X got 0x%08X "
                 "want 0x%08X", i, x, got, want);
        check(got == want, msg);
        check(p4_bswap32(got) == x, "random double roundtrip");
    }
    printf("  200000 random scalars vs mask reference done\n");
}

static int check_scale(size_t n) {
    uint32_t *in = (uint32_t *)malloc(n * sizeof(uint32_t));
    uint32_t *out = (uint32_t *)malloc(n * sizeof(uint32_t));
    uint8_t *ref = (uint8_t *)malloc(n * 4);
    if (!in || !out || !ref) {
        printf("  [FAIL] n=%zu 分配失败\n", n);
        free(in); free(out); free(ref);
        return 1;
    }

    g_rng = 0x9E3779B9u ^ (uint32_t)(n * 2654435761u);
    for (size_t i = 0; i < n; i++) in[i] = xr();

    static const uint32_t special[] = {
        0x00000000u, 0xFFFFFFFFu, 0x00000001u, 0x80000000u,
        0xFFFFFFFEu, 0x7FFFFFFFu, 0x55555555u, 0xAAAAAAAAu,
        0x0F0F0F0Fu, 0xF0F0F0F0u, 0x0000FFFFu, 0xFFFF0000u,
        0x01020304u, 0x11223344u, 0xDEADBEEFu, 0xCAFEBABEu,
    };
    size_t ns = sizeof(special) / sizeof(special[0]);
    for (size_t k = 0; k < ns && k < n; k++) in[k] = special[k];
    in[0] = 0x00000000u;
    in[1] = 0xFFFFFFFFu;
    in[n - 1] = 0xFFFFFFFFu;
    if (n >= 2) in[n - 2] = 0x00000000u;

    /* 独立逐字节搬移参考 */
    ref_byte_move((const uint8_t *)in, ref, n * 4);

    int rc = p4_bswap32_batch_words(in, n, out);
    check(rc == 0, "batch_words return code");
    check(memcmp(out, ref, n * 4) == 0,
          "batch_words output must equal literal byte-move reference (full)");

    /* 逐整数词对四路掩码参考 */
    unsigned long word_bad = 0;
    for (size_t i = 0; i < n; i++) {
        if (out[i] != ref_mask_bswap(in[i])) {
            word_bad++;
            if (word_bad <= 5)
                printf("  [FAIL] n=%zu i=%zu x=0x%08X got=0x%08X want=0x%08X\n",
                       n, i, in[i], out[i], ref_mask_bswap(in[i]));
        }
    }
    g_checks++;  /* 整档一条聚合断言 */
    if (word_bad) { g_fails++; }

    /* 确定性：再跑一次结果必须相同 */
    p4_bswap32_batch_words(in, n, out);
    check(memcmp(out, ref, n * 4) == 0, "second batch run deterministic");

    /* 对合：out 再原地翻一次必须逐字节回到 in */
    p4_bswap32_array(out, n);
    check(memcmp(out, in, n * 4) == 0, "double batch swap restores original");

    /* 性能证据：预热后 5 轮最佳 */
    for (int w = 0; w < 3; w++) p4_bswap32_batch_words(in, n, out);
    double best = 1e9;
    for (int r = 0; r < 5; r++) {
        double t0 = now_s();
        p4_bswap32_batch_words(in, n, out);
        double dt = now_s() - t0;
        if (dt < best) best = dt;
    }
    printf("scale n=%8zu path=%-6s best=%9.4f ms  %6.3f ns/value "
           "word_mismatch=%lu\n",
           n, p4_bswap32_fast_path() ? "ssse3" : "scalar",
           best * 1e3, best / (double)n * 1e9, word_bad);

    free(in); free(out); free(ref);
    return 0;
}

static void test_error_codes(void) {
    uint8_t buf[8] = {0};
    check(p4_bswap32_bytes_inplace(NULL, 4) == -1, "inplace NULL -> -1");
    check(p4_bswap32_bytes_inplace(buf, 3) == -2, "inplace len%4 -> -2");
    check(p4_bswap32_bytes_copy(NULL, 4, buf) == -1, "copy in NULL -> -1");
    check(p4_bswap32_bytes_copy(buf, 4, NULL) == -1, "copy out NULL -> -1");
    check(p4_bswap32_bytes_copy(buf, 7, buf) == -2, "copy len%4 -> -2");
    check(p4_bswap32_batch_words(NULL, 1, (uint32_t *)buf) == -1,
          "batch_words in NULL -> -1");
    check(p4_bswap32_batch_words((uint32_t *)buf, 1, NULL) == -1,
          "batch_words out NULL -> -1");
    check(p4_bswap32_bytes_inplace(buf, 0) == 0, "zero length ok");
    check(p4_bswap32_batch_words((uint32_t *)buf, 0, (uint32_t *)buf) == 0,
          "batch zero n ok");
}

int main(void) {
    setbuf(stdout, NULL);
    printf("BSWAP_C_TEST fast_path=%s\n",
           p4_bswap32_fast_path() ? "ssse3-pshufb" : "scalar-bswap");

    test_vectors_and_positions();
    test_random_scalars();
    test_error_codes();

    const size_t sizes[] = {10000, 100000, 1000000, 10000000};
    for (size_t i = 0; i < sizeof(sizes) / sizeof(sizes[0]); i++)
        check_scale(sizes[i]);

    /* 单值 ABI 紧循环口径（含 call/ret 与参数封送），2000 万次 */
    enum { N = 20000000 };
    uint32_t probe[64];
    g_rng = 0xABCDEF01u;
    for (int i = 0; i < 64; i++) probe[i] = xr();
    uint64_t sink = 0;
    for (int w = 0; w < 1000; w++) sink += p4_bswap32(probe[w & 63]);
    double t0 = now_s();
    for (int i = 0; i < N; i++) sink += p4_bswap32(probe[i & 63]);
    double dt = now_s() - t0;
    printf("single p4_bswap32 x %d: %.3f ns/call (sink=0x%08llx)\n",
           N, dt / (double)N * 1e9, (unsigned long long)sink);

    printf("TEST_BSWAP_C checks=%lu failures=%d -> %s\n",
           g_checks, g_fails, g_fails ? "FAIL" : "PASS");
    return g_fails ? 1 : 0;
}
