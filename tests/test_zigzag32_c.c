/* tests/test_zigzag32_c.c —— 32 位 ZigZag 无符号->有符号解码验收测试。
 *
 * 对应题面“五样”：
 *   G1 负数解完回到原值（正数同样必须对）；
 *   G2 零解完是零（编码/解码/批量都查）；
 *   G3 往来一趟结果不变：D(E(v))=v 且 E(D(u))=u（双射）；
 *   G4 最大无符号 0xFFFFFFFF 解完是它的负一半 INT32_MIN(-2^31)；
 *   G5 批量内核（标量/AVX2/AVX-512 分派 + 尾长 + 原地 + 参数）与
 *      单值规范内核逐值一致；性能门槛在 bench/zigzag32_bench.c。
 *
 * 用法：./test_zigzag32_c [--exhaustive]
 * 默认跑百万级确定性随机；--exhaustive 对全部 2^32 个取值做双向穷举。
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
        printf("ZZ32_C_FAIL line=%d: ", __LINE__); \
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

static int32_t ref_decode(uint32_t u) {
    return (int32_t)((u >> 1) ^ (0u - (u & 1u)));
}
static uint32_t ref_encode(int32_t v) {
    uint32_t u = (uint32_t)v;
    return (u << 1) ^ (0u - (u >> 31));
}

static void test_vectors(void) {
    struct { uint32_t u; int32_t want; const char *name; } dec[] = {
        {0x00000000u, 0,            "zero"},
        {0x00000001u, -1,           "u1 -> -1"},
        {0x00000002u, 1,            "u2 -> +1"},
        {0x00000003u, -2,           "u3 -> -2"},
        {0x00000004u, 2,            "u4 -> +2"},
        {0xFFFFFFFEu, 2147483647,   "max encoded positive INT_MAX"},
        {0xFFFFFFFFu, INT32_MIN,    "UINT_MAX -> -2^31 (负一半)"},
    };
    for (size_t i = 0; i < sizeof(dec) / sizeof(dec[0]); i++) {
        int32_t got = p4_zz32_decode(dec[i].u);
        CHECK(got == dec[i].want, "%s: decode(0x%08" PRIx32 ")=%d want %d",
              dec[i].name, dec[i].u, (int)got, (int)dec[i].want);
        CHECK(got == ref_decode(dec[i].u), "%s 与纯标量参考不一致", dec[i].name);
    }
    struct { int32_t v; uint32_t want; const char *name; } enc[] = {
        {0,            0x00000000u, "encode 0"},
        {-1,           0x00000001u, "encode -1"},
        {1,            0x00000002u, "encode +1"},
        {-2,           0x00000003u, "encode -2"},
        {2147483647,   0xFFFFFFFEu, "encode INT_MAX"},
        {INT32_MIN,    0xFFFFFFFFu, "encode INT_MIN -> UINT_MAX"},
    };
    for (size_t i = 0; i < sizeof(enc) / sizeof(enc[0]); i++) {
        uint32_t got = p4_zz32_encode(enc[i].v);
        CHECK(got == enc[i].want, "%s: encode(%d)=0x%08" PRIx32 " want 0x%08" PRIx32,
              enc[i].name, (int)enc[i].v, got, enc[i].want);
        CHECK(got == ref_encode(enc[i].v), "%s 与纯标量参考不一致", enc[i].name);
    }
    printf("ok   向量表：题面采样点（正/负/零）与 32 位边界全部正确\n");
}

/* G1 + G3 的 D(E(v))=v 方向：边界负数 + 大量确定性随机 int32 */
static void test_negative_and_roundtrip_v(void) {
    const int32_t special[] = {
        0, 1, -1, 2, -2, 3, -3, 100, -100, 1000000, -1000000,
        2147483647, -2147483647, INT32_MIN
    };
    for (size_t i = 0; i < sizeof(special) / sizeof(special[0]); i++) {
        int32_t v = special[i];
        uint32_t e = p4_zz32_encode(v);
        int32_t back = p4_zz32_decode(e);
        CHECK(back == v, "D(E(%d))=%d（边界值）", (int)v, (int)back);
    }
    /* 连续负整数：题面“负数解完回到原值”最直接的采样 */
    enum { NEG_N = 2000000 };
    int32_t *vs = malloc((size_t)NEG_N * sizeof(int32_t));
    uint32_t *es = malloc((size_t)NEG_N * sizeof(uint32_t));
    int32_t *back = malloc((size_t)NEG_N * sizeof(int32_t));
    CHECK(vs && es && back, "malloc 负数组失败");
    if (vs && es && back) {
        for (long i = 0; i < NEG_N; i++) vs[i] = -(int32_t)(i + 1); /* -1 .. -2000000 */
        int rc = p4_zz32_encode32_batch_scalar(vs, es, (size_t)NEG_N);
        CHECK(rc == 0, "负数组批量编码 rc=%d", rc);
        rc = p4_zz32_decode32_batch(es, back, (size_t)NEG_N);
        CHECK(rc == 0, "负数组批量解码 rc=%d", rc);
        for (long i = 0; i < NEG_N; i++)
            CHECK(back[i] == vs[i], "连续负数第 %ld 个：原值 %d 解回 %d（编码 0x%08x）",
                  i, (int)vs[i], (int)back[i], es[i]);
        printf("ok   G1 负数往返：-1..-%d 共 %d 个逐项回到原值\n", NEG_N, NEG_N);

        /* 全范围随机 int32（正负各半），走分派批量接口 */
        for (long i = 0; i < NEG_N; i++) vs[i] = (int32_t)rng_u32();
        p4_zz32_encode32_batch(vs, es, (size_t)NEG_N);
        p4_zz32_decode32_batch(es, back, (size_t)NEG_N);
        for (long i = 0; i < NEG_N; i++)
            CHECK(back[i] == vs[i], "随机 int32 第 %ld 个往返失败：%d -> 0x%08x -> %d",
                  i, (int)vs[i], es[i], (int)back[i]);
        printf("ok   G1/G3 D(E(v))=v：%d 个全范围随机 int32 批量往返一致\n", NEG_N);
    }
    free(vs); free(es); free(back);
}

/* G2：零在单值、批量、原地三条路径上都必须解回 0 */
static void test_zero(void) {
    CHECK(p4_zz32_encode(0) == 0u, "E(0) 必须是 0");
    CHECK(p4_zz32_decode(0u) == 0, "D(0) 必须是 0（旧 bug 会得到 -1）");
    enum { ZN = 4096 };
    uint32_t z[ZN];
    int32_t o[ZN];
    memset(z, 0, sizeof z);
    memset(o, 0x5A, sizeof o); /* 故意填脏，确认写出 */
    int rc = p4_zz32_decode32_batch(z, o, ZN);
    CHECK(rc == 0, "零批量解码 rc=%d", rc);
    for (int i = 0; i < ZN; i++) CHECK(o[i] == 0, "零批量第 %d 项=%d", i, (int)o[i]);
    rc = p4_zz32_decode32_inplace(z, ZN);
    CHECK(rc == 0, "零原地解码 rc=%d", rc);
    for (int i = 0; i < ZN; i++) CHECK(z[i] == 0u, "零原地第 %d 项=0x%08x", i, z[i]);
    printf("ok   G2 零值：单值/批量/原地 D(0)=0，不再出现 -1\n");
}

/* G3 反方向 E(D(u))=u：随机 uint32 经解码再编码必须复原 */
static void test_roundtrip_u(void) {
    enum { N = 2000000 };
    uint32_t *us = malloc((size_t)N * sizeof(uint32_t));
    int32_t *ds = malloc((size_t)N * sizeof(int32_t));
    uint32_t *again = malloc((size_t)N * sizeof(uint32_t));
    CHECK(us && ds && again, "malloc u 往返数组失败");
    if (us && ds && again) {
        for (long i = 0; i < N; i++) us[i] = rng_u32();
        /* 把 0 和 UINT_MAX 钉在最前面，保证边界也在批量路径里 */
        us[0] = 0; us[1] = 1; us[2] = 0xFFFFFFFFu;
        int rc = p4_zz32_decode32_batch(us, ds, (size_t)N);
        CHECK(rc == 0, "u 批量解码 rc=%d", rc);
        rc = p4_zz32_encode32_batch(ds, again, (size_t)N);
        CHECK(rc == 0, "d 批量编码 rc=%d", rc);
        for (long i = 0; i < N; i++)
            CHECK(again[i] == us[i], "E(D(u)) 第 %ld 项失败：u=0x%08x D=%d E=0x%08x",
                  i, us[i], (int)ds[i], again[i]);
        printf("ok   G3 E(D(u))=u：%d 个随机 uint32（含 0/1/FFFFFFFF）往来复原\n", N);
    }
    free(us); free(ds); free(again);
}

/* G4：题面原话——最大那个无符号数解完是它的负一半 */
static void test_max_unsigned_half(void) {
    int32_t dmax = p4_zz32_decode(0xFFFFFFFFu);
    CHECK(dmax == INT32_MIN, "D(0xFFFFFFFF)=%d，期望 INT32_MIN=%d（-2^31，无符号域的负一半）",
          (int)dmax, (int)INT32_MIN);
    CHECK((uint32_t)dmax == 0x80000000u, "D(0xFFFFFFFF) 位模式应为 0x80000000，实际 0x%08x",
          (uint32_t)dmax);
    /* “负一半”的算术含义：无符号跨度的一半是 2^31，负值为 -2^31 */
    CHECK((int64_t)dmax == -(int64_t)(1LL << 31), "结果应等于 -(1<<31)");
    printf("ok   G4 D(0xFFFFFFFF)=%d = -2147483648（最大无符号数的负一半）\n", (int)dmax);
}

/* G5：所有内核路径在各种长度（含向量尾）上与标量参考一致 */
static void test_kernels_and_edges(void) {
    printf("ZZ32_C_FAST_PATH=%s (level=%d)\n", p4_zz32_fast_path_name(), p4_zz32_fast_path());
    const size_t lens[] = {0, 1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 31, 32, 33,
                           63, 64, 65, 127, 128, 129, 255, 256, 257, 1000, 4096};
    int level = p4_zz32_fast_path();
    for (size_t li = 0; li < sizeof(lens) / sizeof(lens[0]); li++) {
        size_t n = lens[li];
        uint32_t *in = malloc(n ? n * sizeof(uint32_t) : 1);
        int32_t *ref = malloc(n ? n * sizeof(int32_t) : 1);
        int32_t *o1 = malloc(n ? n * sizeof(int32_t) : 1);
        int32_t *o2 = malloc(n ? n * sizeof(int32_t) : 1);
        int32_t *o3 = malloc(n ? n * sizeof(int32_t) : 1);
        CHECK(in && ref && o1 && o2 && o3, "malloc kernel 对照失败 n=%zu", n);
        if (!in || !ref || !o1 || !o2 || !o3) continue;
        for (size_t i = 0; i < n; i++) in[i] = rng_u32();
        p4_zz32_decode32_batch_scalar(in, ref, n);
        CHECK(p4_zz32_decode32_batch_scalar(in, o1, n) == 0, "scalar n=%zu rc", n);
        CHECK(p4_zz32_decode32_batch(in, o2, n) == 0, "dispatch n=%zu rc", n);
        for (size_t i = 0; i < n; i++) {
            CHECK(o1[i] == ref[i], "scalar 内核 n=%zu i=%zu 不一致", n, i);
            CHECK(o2[i] == ref[i], "分派内核 n=%zu i=%zu 不一致", n, i);
        }
        if (level >= 2) {
            CHECK(p4_zz32_decode32_batch_avx2(in, o3, n) == 0, "avx2 n=%zu rc", n);
            for (size_t i = 0; i < n; i++)
                CHECK(o3[i] == ref[i], "AVX2 内核 n=%zu i=%zu got=%d want=%d",
                      n, i, (int)o3[i], (int)ref[i]);
        }
        if (level >= 5) {
            CHECK(p4_zz32_decode32_batch_avx512(in, o3, n) == 0, "avx512 n=%zu rc", n);
            for (size_t i = 0; i < n; i++)
                CHECK(o3[i] == ref[i], "AVX-512 内核 n=%zu i=%zu got=%d want=%d",
                      n, i, (int)o3[i], (int)ref[i]);
        }
        /* 原地路径：复制一份输入，就地解后与参考比位模式 */
        uint32_t *pin = malloc(n ? n * sizeof(uint32_t) : 1);
        if (pin) {
            memcpy(pin, in, n * sizeof(uint32_t));
            CHECK(p4_zz32_decode32_inplace(pin, n) == 0, "inplace n=%zu rc", n);
            for (size_t i = 0; i < n; i++)
                CHECK(pin[i] == (uint32_t)ref[i], "原地 n=%zu i=%zu 不一致", n, i);
            free(pin);
        }
        free(in); free(ref); free(o1); free(o2); free(o3);
    }
    /* 参数校验 */
    int32_t dummy[4] = {0};
    uint32_t udummy[4] = {0};
    CHECK(p4_zz32_decode32_batch(NULL, dummy, 4) == -1, "NULL in 应返回 -1");
    CHECK(p4_zz32_decode32_batch(udummy, NULL, 4) == -1, "NULL out 应返回 -1");
    CHECK(p4_zz32_decode32_batch(NULL, NULL, 0) == 0, "n=0 即使指针为 NULL 也应返回 0");
    CHECK(p4_zz32_decode32_inplace(NULL, 4) == -1, "inplace NULL 应返回 -1");
    CHECK(p4_zz32_encode32_batch(NULL, udummy, 4) == -1, "encode NULL in 应返回 -1");
    CHECK(p4_zz32_encode32_batch(dummy, NULL, 4) == -1, "encode NULL out 应返回 -1");
    printf("ok   G5 批量/尾长/AVX2/AVX-512/原地/参数：全部与标量参考逐值一致\n");
}

/* 全 2^32 空间双向穷举（耗时较长，仅 --exhaustive 时运行） */
static int run_exhaustive(void) {
    unsigned long long checked = 0;
    /* E(D(u))=u：遍历所有 uint32 */
    for (uint64_t b = 0; b <= 0xFFFFFFFFULL; b++) {
        uint32_t u = (uint32_t)b;
        int32_t d = p4_zz32_decode(u);
        uint32_t e = p4_zz32_encode(d);
        if (e != u) {
            printf("ZZ32_EXHAUSTIVE_FAIL E(D(0x%08x))=0x%08x\n", u, e);
            return 1;
        }
        checked++;
        if ((checked & 0xFFFFFFFULL) == 0)
            printf("exhaustive E(D(u)) progress %llu/4294967296\n", checked);
    }
    /* D(E(v))=v：遍历所有 int32 位模式 */
    for (uint64_t b = 0; b <= 0xFFFFFFFFULL; b++) {
        int32_t v = (int32_t)(uint32_t)b;
        uint32_t e = p4_zz32_encode(v);
        int32_t d = p4_zz32_decode(e);
        if (d != v) {
            printf("ZZ32_EXHAUSTIVE_FAIL D(E(%d))=%d (e=0x%08x)\n", (int)v, (int)d, e);
            return 1;
        }
        checked++;
        if ((checked & 0xFFFFFFFULL) == 0)
            printf("exhaustive D(E(v)) progress %llu/8589934592\n", checked);
    }
    printf("ZZ32_EXHAUSTIVE_PASS checked=%llu (2^32 双向双射)\n", checked);
    return 0;
}

int main(int argc, char **argv) {
    setbuf(stdout, NULL);
    if (argc > 1 && strcmp(argv[1], "--exhaustive") == 0)
        return run_exhaustive();

    printf("== test_zigzag32_c ==\n");
    test_vectors();
    test_zero();
    test_max_unsigned_half();
    test_negative_and_roundtrip_v();
    test_roundtrip_u();
    test_kernels_and_edges();

    printf("TEST_ZZ32_C checks=%lu failures=%lu -> %s\n",
           g_checks, g_failures, g_failures == 0 ? "PASS" : "FAIL");
    return g_failures == 0 ? 0 : 1;
}
