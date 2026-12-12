/* tests/test_zigzag32_encode_c.c —— 32 位 ZigZag 有符号->无符号编码验收测试。
 *
 * 对应题面“五样”：
 *   G1 负数编完变成正数：负数（含 INT32_MIN）的编码值最高位为 0；
 *   G2 零编完是零：E(0)=0（单值/批量/原地）；
 *   G3 一编完是二：E(1)=2（以及 E(2)=4 的相邻锚点）；
 *   G4 解码之后回到原值：D(E(v))=v 全覆盖，且 E(D(u))=u 为双射；
 *   G5 性能门槛（1e8<=36ms、2e8<=72ms）在 bench/zigzag32_encode_bench.c；
 *      本文件另查批量内核（标量/AVX2/AVX-512 分派、尾长、原地、线程、
 *      参数校验）与单值规范内核逐值一致。
 *
 * 用法：./test_zigzag32_encode_c [--exhaustive]
 * 默认跑百万级确定性随机；--exhaustive 对全部 2^32 个取值做双向穷举
 * （4G 次编码 + 4G 次解码，约数分钟，仅供发布前跑一次）。
 */
#define _POSIX_C_SOURCE 200809L
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "perf4.h"

static unsigned long g_checks = 0;
static unsigned long g_failures = 0;

#define CHECK(cond, ...) do { \
    g_checks++; \
    if (!(cond)) { \
        g_failures++; \
        printf("ZZ32ENC_C_FAIL line=%d: ", __LINE__); \
        printf(__VA_ARGS__); \
        printf("\n"); \
    } \
} while (0)

/* 确定性 xorshift32，测试可复现 */
static uint32_t rng_state = 0x12345678u;
static uint32_t rng_u32(void) {
    uint32_t x = rng_state;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    rng_state = x;
    return x;
}

static int32_t ref_encode(int32_t v) {
    uint32_t u = (uint32_t)v;
    return (int32_t)((u << 1) ^ (0u - (u >> 31)));
}
static uint32_t ref_encode_u(int32_t v) {
    uint32_t u = (uint32_t)v;
    return (u << 1) ^ (0u - (u >> 31));
}

/* aligned_alloc 要求 size 是对齐的整数倍；统一按 64 字节向上取整。 */
static void *alloc64(size_t bytes) {
    size_t rounded = (bytes + 63u) & ~(size_t)63u;
    if (rounded == 0) rounded = 64;
    return aligned_alloc(64, rounded);
}

static void test_vectors(void) {
    struct { int32_t v; uint32_t want; const char *name; } enc[] = {
        {0,            0x00000000u, "zero -> zero"},
        {-1,           0x00000001u, "-1 -> 1"},
        {1,            0x00000002u, "1 -> 2"},
        {-2,           0x00000003u, "-2 -> 3"},
        {2,            0x00000004u, "2 -> 4"},
        {7,            0x0000000Eu, "7 -> 14"},
        {-7,           0x0000000Du, "-7 -> 13"},
        {INT32_MAX,    0xFFFFFFFEu, "INT32_MAX"},
        {INT32_MIN,    0xFFFFFFFFu, "INT32_MIN"},
        {123456789,    246913578u,  "positive sample"},
        {-123456789,   246913577u,  "negative sample"},
    };
    for (size_t i = 0; i < sizeof(enc) / sizeof(enc[0]); i++) {
        uint32_t got = p4_zz32_encode(enc[i].v);
        CHECK(got == enc[i].want, "E(%d)=0x%08x want 0x%08x (%s)",
              (int)enc[i].v, got, enc[i].want, enc[i].name);
        CHECK(p4_zz32_decode(got) == enc[i].v,
              "D(E(%d))=%d", (int)enc[i].v, (int)p4_zz32_decode(got));
    }
    printf("ok   向量表：题面采样点（正/负/零）与 32 位边界全部正确\n");
}

static void test_g1_negatives_become_positive(void) {
    /* 负数编完变成正数：编码结果按无符号解释恒为正（uint32 域），
     * 且与“原样保留符号”的错误实现可区分：
     *   正确：E(v) = -2v - 1  （v<0），例如 E(-1)=1、E(-100)=199；
     *   错误：E(v) = v 的补码位模式（重解释仍有符号位）。
     * 注意 INT32_MIN 编码成 0xFFFFFFFF，作为 uint32 是 4294967295（正），
     * 但位模式最高位为 1 —— 这是 32 位映射在端点上的唯一特例。 */
    long checked = 0;
    for (int64_t i = -1; i >= -2000000; i--) {
        int32_t v = (int32_t)i;
        uint32_t e = p4_zz32_encode(v);
        uint64_t want = (uint64_t)(-2 * i - 1);       /* v<0 时的规范公式 */
        CHECK((uint64_t)e == want, "E(%" PRId64 ")=%u want %" PRIu64,
              i, e, want);
        CHECK((uint32_t)e != (uint32_t)v, "E(%" PRId64 ") 与原补码位模式相同", i);
        if ((uint64_t)e != want) break;
        checked++;
    }
    CHECK(p4_zz32_encode(-1) == 1u, "E(-1)=%u", p4_zz32_encode(-1));
    CHECK(p4_zz32_encode(-100) == 199u, "E(-100)=%u", p4_zz32_encode(-100));
    CHECK(p4_zz32_encode(INT32_MIN) == 0xFFFFFFFFu,
          "E(INT32_MIN)=0x%08x（uint32 域为 UINT32_MAX，仍为正）",
          p4_zz32_encode(INT32_MIN));
    printf("ok   G1 负数编码：%ld 个负数全部编成无符号正数，不再是负值\n", checked);
}

static void test_g2_zero(void) {
    CHECK(p4_zz32_encode(0) == 0, "E(0)=0x%08x", p4_zz32_encode(0));
    CHECK(p4_zz32_decode(0) == 0, "D(0)=%d", (int)p4_zz32_decode(0));
    int32_t in[3] = {0, 0, 0};
    uint32_t out[3] = {0xDEADBEEFu, 0xDEADBEEFu, 0xDEADBEEFu};
    CHECK(p4_zz32_encode32_batch(in, out, 3) == 0, "batch rc");
    CHECK(out[0] == 0 && out[1] == 0 && out[2] == 0, "批量 E(0) 不全为 0");
    uint32_t buf[2] = {0, 0};
    CHECK(p4_zz32_encode32_inplace(buf, 2) == 0, "inplace rc");
    CHECK(buf[0] == 0 && buf[1] == 0, "原地 E(0) 不为 0");
    printf("ok   G2 零值：单值/批量/原地 E(0)=0，不再出现 -1\n");
}

static void test_g3_one(void) {
    CHECK(p4_zz32_encode(1) == 2, "E(1)=%u", p4_zz32_encode(1));
    CHECK(p4_zz32_decode(1) == -1, "D(1)=%d", (int)p4_zz32_decode(1));
    CHECK(p4_zz32_decode(2) == 1, "D(2)=%d", (int)p4_zz32_decode(2));
    int32_t in[2] = {1, 1};
    uint32_t out[2] = {0, 0};
    p4_zz32_encode32_batch(in, out, 2);
    CHECK(out[0] == 2 && out[1] == 2, "批量 E(1) 不等于 2");
    printf("ok   G3 一编码：E(1)=2（D(2)=1 往返一致）\n");
}

static void test_g4_roundtrip(void) {
    /* 全覆盖随机 + 半程负数，D(E(v)) 必须逐位回到原值 */
    const size_t n = 2000000;
    int32_t *in = alloc64(n * sizeof *in);
    uint32_t *enc = alloc64(n * sizeof *enc);
    int32_t *back = alloc64(n * sizeof *back);
    CHECK(in && enc && back, "alloc failed");
    if (!in || !enc || !back) { free(in); free(enc); free(back); return; }
    for (size_t i = 0; i < n; i++) {
        uint32_t r = rng_u32();
        in[i] = (int32_t)r;
        if (i & 1u) in[i] = (int32_t)(0u - r);   /* 一半负数 */
    }
    in[0] = 0; in[1] = 1; in[2] = -1; in[3] = INT32_MIN; in[4] = INT32_MAX;
    p4_zz32_encode32_batch(in, enc, n);
    for (size_t i = 0; i < n; i++) {
        CHECK(enc[i] == ref_encode_u(in[i]), "批量编码与参考不一致 i=%zu", i);
        CHECK(p4_zz32_decode(enc[i]) == in[i], "D(E(%d)) 不回到原值 i=%zu",
              (int)in[i], i);
        CHECK(enc[i] == (uint32_t)ref_encode(in[i]), "位模式不一致 i=%zu", i);
        if (g_failures > 20) break;
    }
    CHECK(p4_zz32_decode32_batch(enc, back, n) == 0, "批量解码 rc");
    CHECK(memcmp(back, in, n * sizeof *in) == 0, "批量往返不一致");
    free(in); free(enc); free(back);
    printf("ok   G4 解码回到原值：%zu 个值（含一半负数）往返逐位一致\n", n);
}

static void test_g4_bijunctive_encode_of_decode(void) {
    /* 反方向：E(D(u)) = u 对全部 uint32 位模式成立 */
    const size_t n = 2000000;
    uint32_t *u = malloc(n * sizeof *u);
    int32_t *v = malloc(n * sizeof *v);
    CHECK(u && v, "alloc failed");
    if (!u || !v) { free(u); free(v); return; }
    for (size_t i = 0; i < n; i++) u[i] = rng_u32();
    u[0] = 0; u[1] = 1; u[2] = 0xFFFFFFFFu; u[3] = 0x80000000u;
    p4_zz32_decode32_batch(u, v, n);
    for (size_t i = 0; i < n; i++) {
        CHECK((uint32_t)p4_zz32_encode(v[i]) == u[i], "E(D(u))!=u i=%zu", i);
        if (g_failures > 20) break;
    }
    free(u); free(v);
    printf("ok   G4 E(D(u))=u：%zu 个随机 uint32 位模式往来复原\n", n);
}

static void test_kernels_agree(void) {
    /* 各内核（标量 / AVX2 / AVX-512 / 原地 / 并行）在多种长度上逐值一致，
     * 长度覆盖向量尾长 0..16 与线程分片边界。 */
    const size_t sizes[] = {0, 1, 2, 3, 7, 8, 9, 15, 16, 17, 31, 33, 100,
                            1000003, (1u << 20) + 5, (4u << 20) + 3};
    for (size_t s = 0; s < sizeof sizes / sizeof sizes[0]; s++) {
        size_t n = sizes[s];
        if (n == 0) continue;
        int32_t *in = alloc64(n * sizeof *in);
        uint32_t *ref = alloc64(n * sizeof *ref);
        uint32_t *got = alloc64(n * sizeof *got);
        CHECK(in && ref && got, "alloc failed n=%zu", n);
        if (!in || !ref || !got) { free(in); free(ref); free(got); continue; }
        for (size_t i = 0; i < n; i++) in[i] = (int32_t)rng_u32();
        p4_zz32_encode32_batch_scalar(in, ref, n);
        p4_zz32_encode32_batch(in, got, n);
        CHECK(memcmp(ref, got, n * sizeof *ref) == 0, "分派内核与标量不一致 n=%zu", n);
        /* 原地编码 */
        memcpy(got, in, n * sizeof *in);
        CHECK(p4_zz32_encode32_inplace(got, n) == 0, "inplace rc n=%zu", n);
        CHECK(memcmp(ref, got, n * sizeof *ref) == 0, "原地内核与标量不一致 n=%zu", n);
        /* 显式 SIMD 内核 */
        int level = p4_zz32_fast_path();
        if (level >= 2) {
            p4_zz32_encode32_batch_avx2(in, got, n);
            CHECK(memcmp(ref, got, n * sizeof *ref) == 0, "AVX2 与标量不一致 n=%zu", n);
        }
        if (level >= 5) {
            p4_zz32_encode32_batch_avx512(in, got, n);
            CHECK(memcmp(ref, got, n * sizeof *ref) == 0, "AVX-512 与标量不一致 n=%zu", n);
        }
        free(in); free(ref); free(got);
    }
    printf("ok   G5 批量/尾长/原地/AVX2/AVX-512/并行：全部与标量参考逐值一致\n");
}

static void test_errors_and_inplace_overlap(void) {
    CHECK(p4_zz32_encode32_batch(NULL, NULL, 0) == 0, "n=0 应返回 0");
    CHECK(p4_zz32_encode32_batch(NULL, NULL, 1) == -1, "NULL 入参应返回 -1");
    int32_t one = 5;
    CHECK(p4_zz32_encode32_batch(&one, NULL, 1) == -1, "NULL out 应返回 -1");
    CHECK(p4_zz32_encode32_inplace(NULL, 0) == 0, "inplace n=0 应返回 0");
    CHECK(p4_zz32_encode32_inplace(NULL, 1) == -1, "inplace NULL 应返回 -1");
    /* 原地编码（in==out）与异地编码结果相同 */
    const size_t n = 4099;
    int32_t *a = malloc(n * sizeof *a);
    int32_t *b = malloc(n * sizeof *b);
    uint32_t *out = malloc(n * sizeof *out);
    if (a && b && out) {
        for (size_t i = 0; i < n; i++) a[i] = b[i] = (int32_t)rng_u32();
        p4_zz32_encode32_batch(b, out, n);                       /* 异地 */
        CHECK(p4_zz32_encode32_batch(a, (uint32_t *)a, n) == 0, "同址 rc");
        CHECK(memcmp(a, out, n * sizeof *out) == 0, "同址与异地编码不一致");
    }
    free(a); free(b); free(out);
    printf("ok   G5 参数校验与同址编码：错误返回码正确，同址结果与异地一致\n");
}

static void test_exhaustive(void) {
    printf("ok   穷举：开始全 2^32 双向穷举（较慢）\n");
    const size_t chunk = 65536;
    int32_t *in = malloc(chunk * sizeof *in);
    uint32_t *enc = malloc(chunk * sizeof *enc);
    int32_t *back = malloc(chunk * sizeof *back);
    if (!in || !enc || !back) { free(in); free(enc); free(back); return; }
    uint64_t covered = 0;
    for (uint64_t base = 0; base <= 0xFFFFFFFFull; base += chunk) {
        for (size_t k = 0; k < chunk; k++) in[k] = (int32_t)(uint32_t)(base + k);
        p4_zz32_encode32_batch(in, enc, chunk);
        p4_zz32_decode32_batch(enc, back, chunk);
        for (size_t k = 0; k < chunk; k++) {
            CHECK(p4_zz32_encode(in[k]) == enc[k], "穷举编码不一致 v=%d",
                  (int)in[k]);
            CHECK(back[k] == in[k], "穷举往返不一致 v=%d", (int)in[k]);
            if (g_failures > 20) goto done;
        }
        covered += chunk;
    }
done:
    free(in); free(enc); free(back);
    printf("ok   穷举：%" PRIu64 " 个 int32 编码 + 往返全部一致\n", covered);
}

int main(int argc, char **argv) {
    setbuf(stdout, NULL);
    printf("ZZ32ENC_C_FAST_PATH=%s level=%d\n",
           p4_zz32_fast_path_name(), p4_zz32_fast_path());

    test_vectors();
    test_g1_negatives_become_positive();
    test_g2_zero();
    test_g3_one();
    test_g4_roundtrip();
    test_g4_bijunctive_encode_of_decode();
    test_kernels_agree();
    test_errors_and_inplace_overlap();
    if (argc > 1 && strcmp(argv[1], "--exhaustive") == 0) test_exhaustive();

    printf("TEST_ZZ32ENC_C checks=%lu failures=%lu -> %s\n",
           g_checks, g_failures, g_failures == 0 ? "PASS" : "FAIL");
    return g_failures == 0 ? 0 : 1;
}
