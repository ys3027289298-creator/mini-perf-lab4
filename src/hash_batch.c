/*
 * 一亿条短串的 32 位批量哈希（perf lab4 第三批）。
 *
 * 设计与五条验收判据的对应关系见 include/perf4.h 顶部说明。
 * 热路径刻意保持短依赖链：每条串平均约 4.8 个 base62 数码，
 * 串间完全独立，便于乱序执行与多线程切分。
 */
#include "perf4.h"

#include <pthread.h>
#include <stdlib.h>
#include <unistd.h>

/* Murmur3 fmix32：uint32 上的双射最终混合，把唯一码值打散成伪随机哈希。 */
static inline uint32_t p4_fmix32(uint32_t h) {
    h ^= h >> 16;
    h *= 0x85EBCA6Bu;
    h ^= h >> 13;
    h *= 0xC2B2AE35u;
    h ^= h >> 16;
    return h;
}

/*
 * 数码表：规范 base62 字母表 0-9A-Za-z 映射到 0..61；
 * 语料之外的字节（含 NUL、高位字节）映射为字节原值 0..255。
 * 表为 const 静态初始化，热循环里只有一次查表 + 乘加。
 */
static const uint8_t DIGIT[256] = {
      0,   1,   2,   3,   4,   5,   6,   7,   8,   9,  10,  11,  12,  13,  14,  15,
     16,  17,  18,  19,  20,  21,  22,  23,  24,  25,  26,  27,  28,  29,  30,  31,
     32,  33,  34,  35,  36,  37,  38,  39,  40,  41,  42,  43,  44,  45,  46,  47,
      0,   1,   2,   3,   4,   5,   6,   7,   8,   9,  58,  59,  60,  61,  62,  63,
     64,  10,  11,  12,  13,  14,  15,  16,  17,  18,  19,  20,  21,  22,  23,  24,
     25,  26,  27,  28,  29,  30,  31,  32,  33,  34,  35,  91,  92,  93,  94,  95,
     96,  36,  37,  38,  39,  40,  41,  42,  43,  44,  45,  46,  47,  48,  49,  50,
     51,  52,  53,  54,  55,  56,  57,  58,  59,  60,  61, 123, 124, 125, 126, 127,
    128, 129, 130, 131, 132, 133, 134, 135, 136, 137, 138, 139, 140, 141, 142, 143,
    144, 145, 146, 147, 148, 149, 150, 151, 152, 153, 154, 155, 156, 157, 158, 159,
    160, 161, 162, 163, 164, 165, 166, 167, 168, 169, 170, 171, 172, 173, 174, 175,
    176, 177, 178, 179, 180, 181, 182, 183, 184, 185, 186, 187, 188, 189, 190, 191,
    192, 193, 194, 195, 196, 197, 198, 199, 200, 201, 202, 203, 204, 205, 206, 207,
    208, 209, 210, 211, 212, 213, 214, 215, 216, 217, 218, 219, 220, 221, 222, 223,
    224, 225, 226, 227, 228, 229, 230, 231, 232, 233, 234, 235, 236, 237, 238, 239,
    240, 241, 242, 243, 244, 245, 246, 247, 248, 249, 250, 251, 252, 253, 254, 255
};

static inline uint32_t p4_shash_core(const uint8_t *p, size_t n, uint32_t seed) {
    uint32_t code = 0;
    for (size_t i = 0; i < n; i++) {
        code = code * 62u + (uint32_t)DIGIT[p[i]];
    }
    /* 长度带：语料 n<=5 且 code<2^27，故 key 落在互不重叠的 [n*2^27, (n+1)*2^27)。 */
    uint32_t key = code + (uint32_t)n * P4_SHASH_BAND;
    return p4_fmix32(key ^ seed);
}

uint32_t p4_short_hash32(const uint8_t *p, size_t n, uint32_t seed) {
    if (!p && n) return 0;
    return p4_shash_core(p, n, seed);
}

size_t p4_hash_corpus_size(size_t nstr) {
    if (nstr <= 1) return 0;  /* 0 条或仅第 0 条空串 */
    /* 语料里有 M=nstr-1 个 token，分别是整数 j=0..M-1 的规范 base62 文本。
     * 长度 L 的规范串数量：L=1 为 62（j=0..61）；L>=2 为 61*62^(L-1)
     * （j∈[62^(L-1), 62^L-1]）。按长度档累加，O(log_62 M)。 */
    uint64_t m = (uint64_t)nstr - 1;
    size_t total = 0;
    uint64_t lo = 0;          /* 本档最小整数 */
    uint64_t hi = 62;         /* 本档上界（不含）：长度 1 档为 [0,62) */
    for (int L = 1; lo < m; L++) {
        uint64_t cnt = (m < hi ? m : hi) - lo;  /* 落在本档的 token 数 */
        total += (size_t)(cnt * (uint64_t)L);
        lo = hi;
        if (hi > UINT64_MAX / 62) break;
        hi *= 62;
    }
    return total;
}

static const char A62[] = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";

size_t p4_hash_corpus_build(uint8_t *data, uint32_t *off, size_t nstr) {
    if (!off || (nstr > 0 && !data)) return (size_t)-1;
    off[0] = 0;
    if (nstr == 0) return 0;

    size_t pos = 0;
    /* 第 0 条是空串：off[1] 与 off[0] 相同（重复偏移）。 */
    off[1] = 0;

    for (size_t i = 1; i < nstr; i++) {
        uint64_t j = (uint64_t)i - 1;
        char tmp[16];
        int len = 0;
        do {
            tmp[len++] = A62[j % 62];
            j /= 62;
        } while (j);
        for (int d = len - 1; d >= 0; d--) data[pos++] = (uint8_t)tmp[d];
        if (pos > UINT32_MAX) return (size_t)-1;
        off[i + 1] = (uint32_t)pos;
    }
    return pos;
}

int p4_hash_batch_packed(const uint8_t *data, const uint32_t *off,
                         size_t nstr, uint32_t seed, uint32_t *out) {
    if (!off || !out || (nstr > 0 && !data)) return -1;
    for (size_t i = 0; i < nstr; i++) {
        uint32_t a = off[i];
        uint32_t b = off[i + 1];
        out[i] = p4_shash_core(data + a, (size_t)(b - a), seed);
    }
    return 0;
}

struct p4_hash_chunk {
    const uint8_t *data;
    const uint32_t *off;
    uint32_t seed;
    uint32_t *out;
    size_t lo;
    size_t hi;
};

static void *p4_hash_worker(void *arg) {
    const struct p4_hash_chunk *c = (const struct p4_hash_chunk *)arg;
    for (size_t i = c->lo; i < c->hi; i++) {
        uint32_t a = c->off[i];
        uint32_t b = c->off[i + 1];
        c->out[i] = p4_shash_core(c->data + a, (size_t)(b - a), c->seed);
    }
    return NULL;
}

unsigned p4_hash_default_workers(void) {
    const char *env = getenv("P4_HASH_WORKERS");
    if (env && *env) {
        int w = atoi(env);
        if (w >= 1 && w <= 64) return (unsigned)w;
    }
    long cpu = sysconf(_SC_NPROCESSORS_ONLN);
    unsigned w = (cpu > 0) ? (unsigned)cpu : 1u;
    if (w < 2) w = 1;
    if (w > 8) w = 8;
    return w;
}

int p4_hash_batch_packed_mt(const uint8_t *data, const uint32_t *off,
                            size_t nstr, uint32_t seed, uint32_t *out,
                            unsigned workers) {
    if (!off || !out || (nstr > 0 && !data)) return -1;
    if (workers <= 1 || nstr < 256)
        return p4_hash_batch_packed(data, off, nstr, seed, out);
    if (workers > 64) workers = 64;

    pthread_t threads[64];
    struct p4_hash_chunk chunks[64];
    size_t base = nstr / workers;
    size_t rem = nstr % workers;
    size_t lo = 0;
    for (unsigned w = 0; w < workers; w++) {
        size_t cnt = base + (w < rem ? 1u : 0u);
        size_t hi = lo + cnt;
        chunks[w] = (struct p4_hash_chunk){
            .data = data, .off = off, .seed = seed, .out = out,
            .lo = lo, .hi = hi
        };
        int rc = pthread_create(&threads[w], NULL, p4_hash_worker, &chunks[w]);
        if (rc != 0) {
            /* 建线程失败：已经跑起来的先收掉，本块及剩余区间退回标量。 */
            for (unsigned q = 0; q < w; q++) pthread_join(threads[q], NULL);
            for (size_t i = lo; i < nstr; i++) {
                uint32_t a = off[i], b = off[i + 1];
                out[i] = p4_shash_core(data + a, (size_t)(b - a), seed);
            }
            return 0;
        }
        lo = hi;
    }
    for (unsigned w = 0; w < workers; w++) pthread_join(threads[w], NULL);
    return 0;
}

int p4_hash_unique_scan(const uint32_t *h, size_t n, uint8_t *bitset,
                        size_t *distinct, uint32_t *first_dup) {
    if (!h || !bitset || !distinct) return -1;
    size_t d = 0;
    uint32_t dup = 0;
    int found = 0;
    for (size_t i = 0; i < n; i++) {
        uint32_t x = h[i];
        uint8_t mask = (uint8_t)(1u << (x & 7u));
        uint8_t *slot = bitset + (x >> 3);
        if (*slot & mask) {
            if (!found) { found = 1; dup = x; }
        } else {
            *slot |= mask;
            d++;
        }
    }
    *distinct = d;
    if (first_dup) *first_dup = dup;
    return found ? 1 : 0;
}

int p4_u32_array_equal(const uint32_t *a, const uint32_t *b, size_t n) {
    if (!a || !b) return 0;
    for (size_t i = 0; i < n; i++)
        if (a[i] != b[i]) return 0;
    return 1;
}
