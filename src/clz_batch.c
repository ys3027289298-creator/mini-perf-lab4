#include "perf4.h"

/*
 * 批量前导零：一次封送处理一整段连续内存。
 *
 * 前导零走硬件指令 —— 编译带 -mlzcnt 时 __builtin_clz 落成 lzcnt，
 * 否则落成 bsr 序列，二者结果一致。
 *
 * 零值约定返回 32。lzcnt 对 0 本来就给出 32；bsr 对 0 结果未定义，
 * 这里用分支无关写法保证任意编译器下 0 -> 32，与逐位判断完全一致：
 *   x == 0 时让内置函数去数 1（得 31），再加 1 = 32；
 *   x != 0 时数 x 本身。
 */
static inline unsigned clz32(uint32_t x) {
    return (unsigned)__builtin_clz((int)(x | (x == 0u))) + (x == 0u);
}

/* in / out 互不别名，n 为元素个数；返回元素个数。 */
size_t p4_clz_batch(const uint32_t *restrict in, uint32_t *restrict out, size_t n) {
    for (size_t i = 0; i < n; i++) {
        out[i] = clz32(in[i]);
    }
    return n;
}
