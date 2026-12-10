/*
 * 批量变长整数编码（流水表归档管线）。
 *
 * 线格式与 src/perf4.c 中的单值 p4_varint_encode / p4_varint_decode 完全相同：
 *   - 无符号 LEB128：每字节低 7 位承载数据，最高位 1 表示后续还有字节；
 *   - 0 -> 单字节 0x00；
 *   - uint64_t 最多 10 字节（第 10 字节只有 1 个有效位）。
 *
 * 批量接口把整段输入放进一次 C 调用，热循环里没有 Python 封送、
 * 没有逐字节对象分配，输出缓冲由调用方按 p4_varint_bound(n) 预留。
 */
#include "perf4.h"

#include <stdint.h>
#include <stddef.h>

size_t p4_varint_bound(size_t n) {
    if (n > (size_t)-1 / 10) return (size_t)-1;
    return n * 10;
}

/* 带逐字节容量检查的慢路径，语义与单值 p4_varint_encode 一致。 */
static size_t p4_encode_checked(const uint64_t *in, size_t n,
                                 uint8_t *out, size_t cap) {
    size_t k = 0;
    for (size_t i = 0; i < n; i++) {
        uint64_t v = in[i];
        do {
            if (k >= cap) return 0;
            uint8_t b = (uint8_t)(v & 0x7Fu);
            v >>= 7;
            if (v) b |= 0x80u;
            out[k++] = b;
        } while (v);
    }
    return k;
}

size_t p4_varint_encode_batch(const uint64_t *restrict in, size_t n,
                              uint8_t *restrict out, size_t cap) {
    if (n == 0) return 0;
    if (in == NULL || out == NULL) return 0;

    /* 调用方按最坏上界给缓冲：走无检查的紧循环（验收热路径）。 */
    if (cap >= p4_varint_bound(n)) {
        size_t k = 0;
        for (size_t i = 0; i < n; i++)
            k += p4_varint_emit_one(in[i], out + k);
        return k;
    }
    return p4_encode_checked(in, n, out, cap);
}

size_t p4_varint_count_terms(const uint8_t *restrict in, size_t n) {
    size_t c = 0;
    for (size_t i = 0; i < n; i++)
        if ((in[i] & 0x80u) == 0) c++;
    return c;
}

/* 解码一个连续 LEB128 流。严格校验截断、超长与第 10 字节溢出。 */
static size_t p4_decode_uleb(const uint8_t *restrict in, size_t nbytes,
                             uint64_t *restrict out, size_t maxn) {
    size_t i = 0, cnt = 0;
    while (i < nbytes) {
        if (cnt >= maxn) return (size_t)-1;
        uint64_t v = 0;
        unsigned shift = 0;
        unsigned len = 0;
        for (;;) {
            if (i >= nbytes) return (size_t)-1;          /* 流在值中间结束 */
            uint8_t b = in[i++];
            len++;
            if (len > 10) return (size_t)-1;            /* 超过 uint64 上限 */
            if (len == 10 && (b & 0x7Fu) > 1u)
                return (size_t)-1;                      /* 第 10 字节只有 bit0 有效 */
            v |= (uint64_t)(b & 0x7Fu) << shift;
            if ((b & 0x80u) == 0) break;                /* 终止字节 */
            shift += 7;
        }
        out[cnt++] = v;
    }
    return cnt;
}

size_t p4_varint_decode_batch(const uint8_t *restrict in, size_t nbytes,
                              uint64_t *restrict out, size_t maxn) {
    if (nbytes == 0) return 0;
    if (in == NULL || out == NULL) return (size_t)-1;
    return p4_decode_uleb(in, nbytes, out, maxn);
}

static inline int64_t p4_zigzag_dec(uint64_t v) {
    /* v 为奇数时掩码必须是 64 位全 1（-(int64_t)1 转 uint64），
     * 不能用 32 位的 0u 相减后再零扩展。 */
    return (int64_t)((v >> 1) ^ (uint64_t)(-(int64_t)(v & 1u)));
}

size_t p4_zigzag_encode_batch(const int64_t *restrict in, size_t n,
                              uint8_t *restrict out, size_t cap) {
    if (n == 0) return 0;
    if (in == NULL || out == NULL) return 0;
    if (cap >= p4_varint_bound(n)) {
        size_t k = 0;
        for (size_t i = 0; i < n; i++)
            k += p4_varint_emit_one(p4_zigzag_enc64(in[i]), out + k);
        return k;
    }
    /* 紧缓冲慢路径：先 zigzag 成 u64 再逐字节检查。 */
    size_t k = 0;
    for (size_t i = 0; i < n; i++) {
        uint64_t v = p4_zigzag_enc64(in[i]);
        do {
            if (k >= cap) return 0;
            uint8_t b = (uint8_t)(v & 0x7Fu);
            v >>= 7;
            if (v) b |= 0x80u;
            out[k++] = b;
        } while (v);
    }
    return k;
}

size_t p4_zigzag_decode_batch(const uint8_t *restrict in, size_t nbytes,
                              int64_t *restrict out, size_t maxn) {
    if (nbytes == 0) return 0;
    if (in == NULL || out == NULL) return (size_t)-1;

    size_t i = 0, cnt = 0;
    while (i < nbytes) {
        if (cnt >= maxn) return (size_t)-1;
        uint64_t v = 0;
        unsigned shift = 0;
        unsigned len = 0;
        for (;;) {
            if (i >= nbytes) return (size_t)-1;
            uint8_t b = in[i++];
            len++;
            if (len > 10) return (size_t)-1;
            if (len == 10 && (b & 0x7Fu) > 1u) return (size_t)-1;
            v |= (uint64_t)(b & 0x7Fu) << shift;
            if ((b & 0x80u) == 0) break;
            shift += 7;
        }
        out[cnt++] = p4_zigzag_dec(v);
    }
    return cnt;
}
