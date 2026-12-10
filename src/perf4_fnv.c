/* FNV-1a 的精确并行实现。
 *
 * 数学依据：对任意字节块 B（长度 n），FNV-1a 的状态转移可以写成
 *     T_B(s) = s * P^n + C_B[s & 0xFF]   (mod 2^32)
 * 其中 C_B 是 256 项的表。原因：每步 (h ^ b) * P 里，异只影响低 8 位，
 * 而 h_i 的低字节只由 s 的低字节决定，非线性全部收敛到这张表里。
 * C_B[l] 用“从初始状态 l 实跑一遍”再减去 l * P^n 得到。
 *
 * 于是把输入切成 K 块，每块并行地算出 C_B（256 条车道，AVX-512 下
 * 正好 16 个 zmm 累加器），主线程按 s = s*P^n_k + C_k[s & 0xFF]
 * 顺序合并，结果与逐字节标量计算逐位一致。
 */
#include "perf4.h"

#if defined(__AVX512F__)
#include <immintrin.h>
#include <omp.h>

#define FNV_PRIME 16777619u
#define FNV_BASIS 2166136261u

static uint32_t pow32(uint32_t base, size_t e) {
    uint32_t r = 1;
    while (e) {
        if (e & 1) r *= base;
        base *= base;
        e >>= 1;
    }
    return r;
}

/* 算块 [p, p+n) 的转移表：C[l] = T_block(l) - l * P^n (mod 2^32)。
 * 256 条车道 = 16 个 zmm，每条车道的初始状态就是车道号 l。
 * 用命名的累加器（而非数组），保证 16 个状态全程留在 zmm 寄存器里。 */
#define LANE_INIT(j)                                                        \
    _mm512_setr_epi32(j * 16 + 0, j * 16 + 1, j * 16 + 2, j * 16 + 3,       \
                      j * 16 + 4, j * 16 + 5, j * 16 + 6, j * 16 + 7,       \
                      j * 16 + 8, j * 16 + 9, j * 16 + 10, j * 16 + 11,     \
                      j * 16 + 12, j * 16 + 13, j * 16 + 14, j * 16 + 15)
#define LANE_STEP(j) acc##j = _mm512_mullo_epi32(_mm512_xor_si512(acc##j, b), prime);
#define LANE_ALL(OP) OP(0) OP(1) OP(2) OP(3) OP(4) OP(5) OP(6) OP(7) \
                     OP(8) OP(9) OP(10) OP(11) OP(12) OP(13) OP(14) OP(15)

static void chunk_map(const uint8_t *p, size_t n, uint32_t *C, uint32_t pn) {
    __m512i acc0 = LANE_INIT(0),   acc1 = LANE_INIT(1);
    __m512i acc2 = LANE_INIT(2),   acc3 = LANE_INIT(3);
    __m512i acc4 = LANE_INIT(4),   acc5 = LANE_INIT(5);
    __m512i acc6 = LANE_INIT(6),   acc7 = LANE_INIT(7);
    __m512i acc8 = LANE_INIT(8),   acc9 = LANE_INIT(9);
    __m512i acc10 = LANE_INIT(10), acc11 = LANE_INIT(11);
    __m512i acc12 = LANE_INIT(12), acc13 = LANE_INIT(13);
    __m512i acc14 = LANE_INIT(14), acc15 = LANE_INIT(15);
    const __m512i prime = _mm512_set1_epi32((int)FNV_PRIME);
    size_t i = 0;
    for (; i + 4 <= n; i += 4) {
        __m512i b;
        b = _mm512_set1_epi32((int)p[i]);     LANE_ALL(LANE_STEP);
        b = _mm512_set1_epi32((int)p[i + 1]); LANE_ALL(LANE_STEP);
        b = _mm512_set1_epi32((int)p[i + 2]); LANE_ALL(LANE_STEP);
        b = _mm512_set1_epi32((int)p[i + 3]); LANE_ALL(LANE_STEP);
    }
    for (; i < n; i++) {
        const __m512i b = _mm512_set1_epi32((int)p[i]);
        LANE_ALL(LANE_STEP);
    }
    uint32_t lanes[256];
#define LANE_STORE(j) _mm512_storeu_si512((void *)(lanes + j * 16), acc##j);
    LANE_ALL(LANE_STORE)
    for (int l = 0; l < 256; l++)
        C[l] = lanes[l] - (uint32_t)l * pn;
}

uint32_t p4_fnv1a_fast(const uint8_t *p, size_t n) {
    /* 小输入走标量：并行版的固定开销（256 车道 + 线程调度）不划算 */
    if (n < 262144) return p4_fnv1a(p, n);
    if (!__builtin_cpu_supports("avx512f")) return p4_fnv1a(p, n);

    int T = omp_get_max_threads();
    /* SMT 兄弟线程共享向量单元，超过物理核数反而剧慢； cap 在 8 */
    if (T > 8) T = 8;
    /* 块数取线程数的数倍 + 动态调度：机器上有别的负载时，
     * 被抢占的线程只拖累当前小块，不会拖住整个大块的尾巴 */
    size_t K = n / 32768;
    if (K > (size_t)T * 4) K = (size_t)T * 4;
    if (K < 1) K = 1;

    uint32_t C[32][256];
    uint32_t pn[32];
#pragma omp parallel for num_threads(T) schedule(dynamic, 1)
    for (long k = 0; k < (long)K; k++) {
        size_t lo = n * (size_t)k / K, hi = n * (size_t)(k + 1) / K;
        uint32_t pnk = pow32(FNV_PRIME, hi - lo);
        pn[k] = pnk;
        chunk_map(p + lo, hi - lo, C[k], pnk);
    }

    uint32_t s = FNV_BASIS;
    for (size_t k = 0; k < K; k++)
        s = s * pn[k] + C[k][s & 0xFFu];
    return s;
}

#else  /* 无 AVX-512：退回标量，结果一致只是慢 */

uint32_t p4_fnv1a_fast(const uint8_t *p, size_t n) {
    return p4_fnv1a(p, n);
}

#endif
