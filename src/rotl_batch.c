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
 * 批量 32 位循环左移（rotate left）。
 *
 * 语义与 p4_rotl 完全一致：k 先 & 31；k==0（含 k==32）原值返回。
 *
 * 三亿个值 = 1.2 GB 输入 + 1.2 GB 输出。任何实现都至少要搬 2.4 GB；
 * 本机实测有效带宽：普通 store 约 24–28 GB/s，非临时 store（不把要覆盖
 * 的输出行先读进来）约 30–40 GB/s。内核能做的只有：每值只读一次、
 * 只写一次；AVX-512 vprolvd 一条指令转 16 个；大缓冲按块分给多个线程。
 * 实测带宽顶在 30–40 GB/s，转三亿个约 60–80 ms，单线程约 70–140 ms。
 * 想再快只能换硬件。
 */

#define P4_ROTL_BLOCK_ELEMS ((size_t)1 << 20)   /* 每任务 4 MiB */

unsigned p4_rotl_workers(void) {
    static unsigned cached;
    if (cached == 0) {
        const char *e = getenv("P4_ROTL_WORKERS");
        long v;
        if (e && *e) {
            v = strtol(e, NULL, 10);
        } else {
            v = sysconf(_SC_NPROCESSORS_ONLN);
            if (v > 8) v = 8;        /* 内存带宽已饱和，更多线程无收益 */
        }
        if (v < 1) v = 1;
        cached = (unsigned)v;
    }
    return cached;
}

/* ---- 标量基准路径：与 p4_rotl 完全相同，直接循环 ---- */

void p4_rotl_array_scalar(uint32_t *p, size_t n, unsigned k) {
    k &= 31u;
    if (!k) return;
    for (size_t i = 0; i < n; i++) {
        uint32_t x = p[i];
        p[i] = (x << k) | (x >> (32 - k));
    }
}

/* ---- 当前 CPU 上的分派级别：2=AVX-512, 1=AVX2, 0=标量 ---- */

int p4_rotl_dispatch(void) {
#if defined(__x86_64__) || defined(__i386__)
    static int cached = -1;
    if (cached < 0) {
        __builtin_cpu_init();
        int has512 = __builtin_cpu_supports("avx512f");
        int has2 = __builtin_cpu_supports("avx2");
        const char *force = getenv("P4_ROTL_FORCE");
        if (force && *force) {
            if (strcmp(force, "scalar") == 0) cached = 0;
            else if (strcmp(force, "avx2") == 0) cached = has2 ? 1 : 0;
            else cached = has512 ? 2 : 0;
        } else {
            if (has512) cached = 2;
            else if (has2) cached = 1;
            else cached = 0;
        }
    }
    return cached;
#else
    return 0;
#endif
}

#if defined(__x86_64__) || defined(__i386__)

/* 16 个一组的原地旋转，两向量展开。 */
__attribute__((target("avx512f")))
static void rotl_inplace_avx512(uint32_t *p, size_t n, unsigned k) {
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
static void rotl_copy_avx512(uint32_t *restrict out, const uint32_t *restrict in,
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
static void rotl_inplace_avx2(uint32_t *p, size_t n, unsigned k) {
    if (!k) return;
    __m256i sl = _mm256_set1_epi32((int)k);
    __m256i sr = _mm256_set1_epi32((int)(32 - k));
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        __m256i v = _mm256_loadu_si256((const __m256i *)(p + i));
        __m256i r = _mm256_or_si256(_mm256_sllv_epi32(v, sl),
                                    _mm256_srlv_epi32(v, sr));
        _mm256_storeu_si256((__m256i *)(p + i), r);
    }
    for (; i < n; i++) p[i] = p4_rotl(p[i], k);
}

static void rotl_block_inplace(uint32_t *p, size_t n, unsigned k) {
    switch (p4_rotl_dispatch()) {
    case 2: rotl_inplace_avx512(p, n, k); break;
    case 1: rotl_inplace_avx2(p, n, k); break;
    default: p4_rotl_array_scalar(p, n, k); break;
    }
}

static void rotl_block_copy(uint32_t *out, const uint32_t *in, size_t n, unsigned k) {
    if (p4_rotl_dispatch() >= 2) rotl_copy_avx512(out, in, n, k);
    else for (size_t i = 0; i < n; i++) out[i] = p4_rotl(in[i], k);
}

#else  /* 非 x86：全部落到标量 */

int p4_rotl_dispatch(void) { return 0; }

static void rotl_block_inplace(uint32_t *p, size_t n, unsigned k) {
    p4_rotl_array_scalar(p, n, k);
}

static void rotl_block_copy(uint32_t *out, const uint32_t *in, size_t n, unsigned k) {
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
} rotl_ctx;

static void *rotl_worker(void *vp) {
    rotl_ctx *c = (rotl_ctx *)vp;
    for (;;) {
        pthread_mutex_lock(&c->mu);
        size_t base = c->next;
        c->next = base + P4_ROTL_BLOCK_ELEMS;
        pthread_mutex_unlock(&c->mu);
        if (base >= c->n) return NULL;
        size_t cnt = c->n - base;
        if (cnt > P4_ROTL_BLOCK_ELEMS) cnt = P4_ROTL_BLOCK_ELEMS;
        if (c->out == c->in) rotl_block_inplace(c->out + base, cnt, c->k);
        else rotl_block_copy(c->out + base, c->in + base, cnt, c->k);
    }
}

/* in 与 out 可同址；由调用方保证缓冲区有效、k 已归一（可含 0）。 */
static void rotl_run(uint32_t *out, const uint32_t *in, size_t n, unsigned k) {
    unsigned w = p4_rotl_workers();
    if (w <= 1 || n < P4_ROTL_BLOCK_ELEMS * 2 || p4_rotl_dispatch() == 0) {
        if (out == in) rotl_block_inplace(out, n, k);
        else rotl_block_copy(out, in, n, k);
        return;
    }
    rotl_ctx ctx;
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
        if (pthread_create(&th[t], NULL, rotl_worker, &ctx) == 0) created++;
        else break;
    }
    if (created == 0) {
        pthread_mutex_destroy(&ctx.mu);
        if (out == in) rotl_block_inplace(out, n, k);
        else rotl_block_copy(out, in, n, k);
        return;
    }
    rotl_worker(&ctx);            /* 主线程也领活，不空等 */
    for (unsigned t = 0; t < created; t++) pthread_join(th[t], NULL);
    pthread_mutex_destroy(&ctx.mu);
}

/* ---- 对外 ABI ---- */

uint32_t p4_rotl_u32(uint32_t x, unsigned k) { return p4_rotl(x, k); }

void p4_rotl_parallel(uint32_t *p, size_t n, unsigned k) {
    if (!p || !n) return;
    k &= 31u;
    rotl_run(p, p, n, k);
}

int p4_rotl_batch(const uint32_t *in, size_t n, uint32_t *out, unsigned k) {
    if (!in || !out) return -1;
    if (!n) return 0;
    rotl_run(out, in, n, k & 31u);
    return 0;
}
