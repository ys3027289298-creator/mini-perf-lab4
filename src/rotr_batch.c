#include "perf4.h"

#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <pthread.h>

#if defined(__x86_64__) || defined(__i386__)
#include <immintrin.h>
#endif

/*
 * 批量 32 位循环右转（任务书口径）。
 *
 * 任务书原话：“转完之后最低五位是原来最高五位”。推广到任意 k：
 * 输出第 b 位 = 输入第 (b-k) mod 32 位，即
 *     y = (x << k) | (x >> (32 - k))，k 先 & 31。
 * 这与本仓库标量 p4_rotl 的公式完全一致（C 的位下标以最低位为 0，
 * 向高位方向移位在数值上是“左移”）；本文件按任务的“右转”命名，
 * 位接线以任务书为准，C 测试用逐位参考锁死该映射。
 *
 * 规模口径：三亿个 uint32 = 1.2 GB；原地旋转至少读 1.2 GB、写 1.2 GB。
 * 内核能做的只有每值只读一次、只写一次：AVX-512 一条 rolv 转 16 个，
 * AVX2 用 sllv+srlv+or 转 8 个，大缓冲按 4 MiB 块由多个线程领活；
 * 异址路径的输出用非临时 store，避免把整块输出先读进缓存。
 */

#define P4_ROTR_BLOCK_ELEMS ((size_t)1 << 20)   /* 每任务 4 MiB */

unsigned p4_rotr_workers(void) {
    static unsigned cached;
    if (cached == 0) {
        const char *e = getenv("P4_ROTR_WORKERS");
        long v;
        if (e && *e) {
            v = strtol(e, NULL, 10);
        } else {
            v = sysconf(_SC_NPROCESSORS_ONLN);
            if (v > 8) v = 8;        /* 带宽已饱和，更多线程无收益 */
        }
        if (v < 1) v = 1;
        cached = (unsigned)v;
    }
    return cached;
}

/* ---- 标量基准路径：与任务书口径（亦即 p4_rotl）完全相同 ---- */

void p4_rotr_array_scalar(uint32_t *p, size_t n, unsigned k) {
    k &= 31u;
    if (!k) return;
    for (size_t i = 0; i < n; i++) {
        uint32_t x = p[i];
        p[i] = (x << k) | (x >> (32 - k));
    }
}

uint32_t p4_rotr_task_u32(uint32_t x, unsigned k) { return p4_rotl(x, k); }

/* ---- 当前 CPU 上的分派级别：2=AVX-512, 1=AVX2, 0=标量 ---- */

int p4_rotr_dispatch(void) {
    static int cached = -1;
    if (cached >= 0) return cached;
#if defined(__x86_64__) || defined(__i386__)
    __builtin_cpu_init();
    int has512 = __builtin_cpu_supports("avx512f");
    int has2 = __builtin_cpu_supports("avx2");
    const char *force = getenv("P4_ROTR_FORCE");
    if (force && *force) {
        if (strcmp(force, "scalar") == 0) cached = 0;
        else if (strcmp(force, "avx2") == 0) cached = has2 ? 1 : 0;
        else cached = has512 ? 2 : 0;
    } else {
        cached = has512 ? 2 : (has2 ? 1 : 0);
    }
#else
    cached = 0;
#endif
    return cached;
}

#if defined(__x86_64__) || defined(__i386__)

/* 16 个一组的原地旋转，两向量展开。任务书映射 = 硬件 ROLV。 */
__attribute__((target("avx512f")))
static void rotr_inplace_avx512(uint32_t *p, size_t n, unsigned k) {
    if (!k) return;
    __m512i cnt = _mm512_set1_epi32((int)k);
    size_t i = 0;
    for (; i + 32 <= n; i += 32) {
        __m512i v0 = _mm512_loadu_si512((const void *)(p + i));
        __m512i v1 = _mm512_loadu_si512((const void *)(p + i + 16));
        _mm512_storeu_si512((void *)(p + i), _mm512_rolv_epi32(v0, cnt));
        _mm512_storeu_si512((void *)(p + i + 16), _mm512_rolv_epi32(v1, cnt));
    }
    for (; i + 16 <= n; i += 16) {
        __m512i v = _mm512_loadu_si512((const void *)(p + i));
        _mm512_storeu_si512((void *)(p + i), _mm512_rolv_epi32(v, cnt));
    }
    for (; i < n; i++) p[i] = p4_rotl(p[i], k);
}

/* 异址：普通 load + 非临时 store。in/out 不重叠。
 * 非临时写要求 64 字节对齐，这里先标量刮头对齐再进主循环。 */
__attribute__((target("avx512f")))
static void rotr_copy_avx512(uint32_t *restrict out, const uint32_t *restrict in,
                             size_t n, unsigned k) {
    size_t i = 0;
    if (!k) {
        for (; i < n; i++) out[i] = in[i];
        return;
    }
    while (i < n && ((uintptr_t)(out + i) & 63u) != 0) {
        out[i] = p4_rotl(in[i], k);
        i++;
    }
    __m512i cnt = _mm512_set1_epi32((int)k);
    for (; i + 32 <= n; i += 32) {
        __m512i v0 = _mm512_loadu_si512((const void *)(in + i));
        __m512i v1 = _mm512_loadu_si512((const void *)(in + i + 16));
        _mm512_stream_si512((void *)(out + i), _mm512_rolv_epi32(v0, cnt));
        _mm512_stream_si512((void *)(out + i + 16), _mm512_rolv_epi32(v1, cnt));
    }
    for (; i + 16 <= n; i += 16) {
        __m512i v = _mm512_loadu_si512((const void *)(in + i));
        _mm512_stream_si512((void *)(out + i), _mm512_rolv_epi32(v, cnt));
    }
    _mm_sfence();
    for (; i < n; i++) out[i] = p4_rotl(in[i], k);
}

__attribute__((target("avx2")))
static void rotr_inplace_avx2(uint32_t *p, size_t n, unsigned k) {
    if (!k) return;
    __m256i sl = _mm256_set1_epi32((int)k);
    __m256i sr = _mm256_set1_epi32((int)(32 - k));
    size_t i = 0;
    for (; i + 16 <= n; i += 16) {
        __m256i v0 = _mm256_loadu_si256((const __m256i *)(p + i));
        __m256i v1 = _mm256_loadu_si256((const __m256i *)(p + i + 8));
        __m256i r0 = _mm256_or_si256(_mm256_sllv_epi32(v0, sl),
                                     _mm256_srlv_epi32(v0, sr));
        __m256i r1 = _mm256_or_si256(_mm256_sllv_epi32(v1, sl),
                                     _mm256_srlv_epi32(v1, sr));
        _mm256_storeu_si256((__m256i *)(p + i), r0);
        _mm256_storeu_si256((__m256i *)(p + i + 8), r1);
    }
    for (; i + 8 <= n; i += 8) {
        __m256i v = _mm256_loadu_si256((const __m256i *)(p + i));
        __m256i r = _mm256_or_si256(_mm256_sllv_epi32(v, sl),
                                   _mm256_srlv_epi32(v, sr));
        _mm256_storeu_si256((__m256i *)(p + i), r);
    }
    for (; i < n; i++) p[i] = p4_rotl(p[i], k);
}

__attribute__((target("avx2")))
static void rotr_copy_avx2(uint32_t *restrict out, const uint32_t *restrict in,
                           size_t n, unsigned k) {
    if (!k) {
        for (size_t i = 0; i < n; i++) out[i] = in[i];
        return;
    }
    __m256i sl = _mm256_set1_epi32((int)k);
    __m256i sr = _mm256_set1_epi32((int)(32 - k));
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        __m256i v = _mm256_loadu_si256((const __m256i *)(in + i));
        __m256i r = _mm256_or_si256(_mm256_sllv_epi32(v, sl),
                                    _mm256_srlv_epi32(v, sr));
        _mm256_storeu_si256((__m256i *)(out + i), r);
    }
    for (; i < n; i++) out[i] = p4_rotl(in[i], k);
}

static void rotr_block_inplace(uint32_t *p, size_t n, unsigned k) {
    switch (p4_rotr_dispatch()) {
    case 2: rotr_inplace_avx512(p, n, k); break;
    case 1: rotr_inplace_avx2(p, n, k); break;
    default: p4_rotr_array_scalar(p, n, k); break;
    }
}

static void rotr_block_copy(uint32_t *out, const uint32_t *in, size_t n, unsigned k) {
    int d = p4_rotr_dispatch();
    if (d >= 2) rotr_copy_avx512(out, in, n, k);
    else if (d == 1) rotr_copy_avx2(out, in, n, k);
    else for (size_t i = 0; i < n; i++) out[i] = p4_rotl(in[i], k);
}

#else  /* 非 x86：全部落到标量 */

static void rotr_block_inplace(uint32_t *p, size_t n, unsigned k) {
    p4_rotr_array_scalar(p, n, k);
}

static void rotr_block_copy(uint32_t *out, const uint32_t *in, size_t n, unsigned k) {
    for (size_t i = 0; i < n; i++) out[i] = p4_rotl(in[i], k);
}

#endif

/* ---- 线程池：共享游标按块领活 ---- */

typedef struct {
    uint32_t *out;
    const uint32_t *in;
    size_t n;
    unsigned k;
    size_t next;
    pthread_mutex_t mu;
} rotr_ctx;

static void *rotr_worker(void *vp) {
    rotr_ctx *c = (rotr_ctx *)vp;
    for (;;) {
        pthread_mutex_lock(&c->mu);
        size_t base = c->next;
        c->next = base + P4_ROTR_BLOCK_ELEMS;
        pthread_mutex_unlock(&c->mu);
        if (base >= c->n) return NULL;
        size_t cnt = c->n - base;
        if (cnt > P4_ROTR_BLOCK_ELEMS) cnt = P4_ROTR_BLOCK_ELEMS;
        if (c->out == c->in) rotr_block_inplace(c->out + base, cnt, c->k);
        else rotr_block_copy(c->out + base, c->in + base, cnt, c->k);
    }
}

/* in 与 out 可同址；由调用方保证缓冲区有效、k 已归一（可含 0）。 */
static void rotr_run(uint32_t *out, const uint32_t *in, size_t n, unsigned k) {
    unsigned w = p4_rotr_workers();
    if (w <= 1 || n < P4_ROTR_BLOCK_ELEMS * 2 || p4_rotr_dispatch() == 0) {
        if (out == in) rotr_block_inplace(out, n, k);
        else rotr_block_copy(out, in, n, k);
        return;
    }
    rotr_ctx ctx;
    ctx.out = out;
    ctx.in = in;
    ctx.n = n;
    ctx.k = k;
    ctx.next = 0;
    pthread_mutex_init(&ctx.mu, NULL);

    pthread_t th[64];
    unsigned created = 0;
    if (w > 64) w = 64;
    for (unsigned t = 0; t < w; t++) {
        if (pthread_create(&th[t], NULL, rotr_worker, &ctx) == 0) created++;
        else break;
    }
    if (created == 0) {
        pthread_mutex_destroy(&ctx.mu);
        if (out == in) rotr_block_inplace(out, n, k);
        else rotr_block_copy(out, in, n, k);
        return;
    }
    rotr_worker(&ctx);            /* 主线程也领活，不空等 */
    for (unsigned t = 0; t < created; t++) pthread_join(th[t], NULL);
    pthread_mutex_destroy(&ctx.mu);
}

/* ---- 对外 ABI ---- */

void p4_rotr_parallel(uint32_t *p, size_t n, unsigned k) {
    if (!p || !n) return;
    k &= 31u;
    if (!k) return;              /* k=0/32：恒等，完全不碰内存 */
    rotr_run(p, p, n, k);
}

int p4_rotr_batch(const uint32_t *in, size_t n, uint32_t *out, unsigned k) {
    if (!in || !out) return -1;
    if (!n) return 0;
    k &= 31u;
    if (!k) {
        for (size_t i = 0; i < n; i++) out[i] = in[i];
        return 0;
    }
    rotr_run(out, in, n, k);
    return 0;
}
