/* perf4_hex 快内核的 C 侧正确性 / ABI / 统计测试。
 * 构建：make build/plain/test_hex（make test 会自动跑）。 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "perf4.h"

static int failures = 0;

#define CHECK(cond, msg) do { \
    if (!(cond)) { printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, msg); failures++; } \
} while (0)

static const char HX[] = "0123456789abcdef";

/* 独立逐字节参考：直接按定义生成小写 hex。 */
static void bytewise_hex(const uint8_t *in, size_t n, char *out) {
    for (size_t i = 0; i < n; i++) {
        out[2 * i]     = HX[in[i] >> 4];
        out[2 * i + 1] = HX[in[i] & 15];
    }
}

static void compare_case(const uint8_t *data, size_t n, const char *tag) {
    char *fast = malloc(2 * n + 8);
    char *ref = malloc(2 * n + 8);
    char *naive = malloc(2 * n + 8);
    CHECK(fast && ref && naive, "malloc");
    memset(fast, 0xAB, 2 * n + 8);   /* 故意填脏，确认内核写满 2n */
    size_t kf = p4_hex_encode_fast(data, n, fast, 2 * n);
    size_t kn = p4_hex_encode(data, n, naive, 2 * n + 1);
    bytewise_hex(data, n, ref);
    CHECK(kf == 2 * n, tag);
    CHECK(kn == 2 * n, tag);
    CHECK(memcmp(fast, ref, 2 * n) == 0, tag);
    CHECK(memcmp(fast, naive, 2 * n) == 0, tag);
    /* 解码回原样：快解码器 + 原有解码器各走一遍 */
    uint8_t *back = malloc(n ? n : 1);
    int rd = p4_hex_decode_fast(fast, 2 * n, back, n);
    CHECK(rd == (int)n, tag);
    CHECK(n == 0 || memcmp(back, data, n) == 0, tag);
    int rn = p4_hex_decode(naive, 2 * n, back, n);
    CHECK(rn == (int)n, tag);
    CHECK(n == 0 || memcmp(back, data, n) == 0, tag);
    free(fast); free(ref); free(naive); free(back);
}

int main(void) {
    setbuf(stdout, NULL);
    printf("hex kernel kind: %u (1=scalar, 2=avx2)\n", p4_hex_kernel_kind());

    /* 固定向量 */
    {
        const uint8_t abc[3] = {0x61, 0x62, 0x63};
        char out[16];
        size_t k = p4_hex_encode_fast(abc, 3, out, sizeof out);
        CHECK(k == 6, "abc len");
        CHECK(memcmp(out, "616263", 6) == 0, "abc -> 616263");
        const uint8_t z[1] = {0x00}, f[1] = {0xFF};
        CHECK(p4_hex_encode_fast(z, 1, out, sizeof out) == 2 &&
              memcmp(out, "00", 2) == 0, "00 -> 00");
        CHECK(p4_hex_encode_fast(f, 1, out, sizeof out) == 2 &&
              memcmp(out, "ff", 2) == 0, "ff -> ff");
    }

    /* 空输入 */
    {
        char out[4] = "xxxx";
        CHECK(p4_hex_encode_fast((const uint8_t *)"", 0, out, sizeof out) == 0,
              "empty returns 0");
        uint8_t back[1];
        CHECK(p4_hex_decode_fast("", 0, back, sizeof back) == 0, "empty decode");
    }

    /* 容量不足：返回 0 且不写半成品（前 2n 之外不动） */
    {
        uint8_t data[4] = {1, 2, 3, 4};
        char out[8];
        memset(out, 'Z', sizeof out);
        CHECK(p4_hex_encode_fast(data, 4, out, 7) == 0, "cap<2n -> 0");
        CHECK(out[0] == 'Z' && out[7] == 'Z', "no partial write on cap fail");
    }

    /* 长度 0..300 全枚举 × 四种模式（覆盖 AVX2 的 32 字节边界与尾段） */
    for (size_t n = 0; n <= 300; n++) {
        uint8_t *d = malloc(n ? n : 1);
        for (size_t i = 0; i < n; i++) d[i] = 0;
        compare_case(d, n, "zero");
        for (size_t i = 0; i < n; i++) d[i] = 0xFF;
        compare_case(d, n, "ff");
        for (size_t i = 0; i < n; i++) d[i] = (uint8_t)((i * 37) % 256);
        compare_case(d, n, "seq");
        for (size_t i = 0; i < n; i++) d[i] = (uint8_t)((i * 131 + 17) & 0xFF);
        compare_case(d, n, "xor");
        free(d);
    }

    /* 任务规模点：4800 / 960000 / 10000000 只做一致性抽查（全量比对在 Python 验收） */
    {
        size_t sizes[3] = {4800, 960000, 10000000};
        for (int s = 0; s < 3; s++) {
            size_t n = sizes[s];
            uint8_t *d = malloc(n);
            char *o = malloc(2 * n);
            for (size_t i = 0; i < n; i++) d[i] = (uint8_t)((i * 37) % 256);
            size_t k = p4_hex_encode_fast(d, n, o, 2 * n);
            CHECK(k == 2 * n, "scale len");
            /* 抽查首尾与每 997 字节一处 */
            int ok = 1;
            for (size_t i = 0; i < n; i += 997) {
                if (o[2*i] != HX[d[i] >> 4] || o[2*i+1] != HX[d[i] & 15]) { ok = 0; break; }
            }
            if (o[2*(n-1)] != HX[d[n-1] >> 4] || o[2*(n-1)+1] != HX[d[n-1] & 15]) ok = 0;
            CHECK(ok, "scale spot check");
            free(d); free(o);
        }
    }

    /* 解码：大写、非法字符、奇数长度、容量不足 */
    {
        uint8_t out[8];
        CHECK(p4_hex_decode_fast("414243", 6, out, sizeof out) == 3 &&
              out[0] == 'A' && out[1] == 'B' && out[2] == 'C', "upper decode");
        CHECK(p4_hex_decode_fast("41", 2, out, 1) == 1 && out[0] == 0x41, "pair");
        CHECK(p4_hex_decode_fast("zz", 2, out, sizeof out) == -1, "bad char");
        CHECK(p4_hex_decode_fast("abc", 3, out, sizeof out) == -1, "odd len");
        CHECK(p4_hex_decode_fast("4142", 4, out, 1) == -1, "decode cap");
    }

    /* 边界统计：一次整批调用 = calls 1，字节数精确 */
    {
        p4_hex_reset_stats();
        uint8_t d[4800];
        char o[9600];
        memset(d, 0x5A, sizeof d);
        size_t k = p4_hex_encode_fast(d, sizeof d, o, sizeof o);
        uint64_t calls = 999, ib = 999, ob = 999;
        p4_hex_stats(&calls, &ib, &ob);
        CHECK(k == 9600, "stat call k");
        CHECK(calls == 1, "stats calls==1");
        CHECK(ib == 4800, "stats in bytes");
        CHECK(ob == 9600, "stats out bytes");
        /* 再来一次：累计为 2 次 */
        p4_hex_encode_fast(d, sizeof d, o, sizeof o);
        p4_hex_stats(&calls, &ib, &ob);
        CHECK(calls == 2 && ib == 9600 && ob == 19200, "stats accumulate");
        p4_hex_reset_stats();
        p4_hex_stats(&calls, &ib, &ob);
        CHECK(calls == 0 && ib == 0 && ob == 0, "stats reset");
    }

    if (failures == 0) {
        printf("test_hex: ALL PASS\n");
        return 0;
    }
    printf("test_hex: %d FAILURE(S)\n", failures);
    return 1;
}
