#include "perf4.h"
#include <string.h>

unsigned p4_popcount(uint32_t x) {
    unsigned c = 0;
    for (int i = 0; i < 32; i++) if (x & (1u << i)) c++;
    return c;
}

unsigned p4_clz(uint32_t x) {
    unsigned c = 0;
    for (int i = 31; i >= 0; i--) { if (x & (1u << i)) break; c++; }
    return c;
}

unsigned p4_ctz(uint32_t x) {
    if (!x) return 32;
    unsigned c = 0;
    for (int i = 0; i < 32; i++) { if (x & (1u << i)) break; c++; }
    return c;
}

uint32_t p4_reverse_bits(uint32_t x) {
    uint32_t r = 0;
    for (int i = 0; i < 32; i++) if (x & (1u << i)) r |= 1u << (31 - i);
    return r;
}

uint32_t p4_swap16(uint32_t x) {
    return ((x & 0x000000FFu) << 24) | ((x & 0x0000FF00u) << 8)
         | ((x & 0x00FF0000u) >> 8) | ((x & 0xFF000000u) >> 24);
}

int p4_parity(uint32_t x) { return (int)(p4_popcount(x) & 1u); }

unsigned p4_next_pow2(unsigned x) {
    unsigned p = 1;
    while (p < x) p <<= 1;
    return p;
}

int p4_is_pow2(unsigned x) { return x && !(x & (x - 1)); }

size_t p4_bitmap_count(const uint8_t *bm, size_t nbits) {
    size_t c = 0;
    for (size_t i = 0; i < nbits; i++) if (bm[i / 8] & (1u << (i % 8))) c++;
    return c;
}

long p4_bitmap_first_zero(const uint8_t *bm, size_t nbits) {
    for (size_t i = 0; i < nbits; i++) if (!(bm[i / 8] & (1u << (i % 8)))) return (long)i;
    return -1;
}

void p4_bitmap_set(uint8_t *bm, size_t i) { bm[i / 8] |= (uint8_t)(1u << (i % 8)); }
void p4_bitmap_clear(uint8_t *bm, size_t i) { bm[i / 8] &= (uint8_t)~(1u << (i % 8)); }

size_t p4_bitmap_and(const uint8_t *a, const uint8_t *b, uint8_t *out, size_t nbits) {
    size_t c = 0;
    for (size_t i = 0; i < nbits; i++) {
        int va = (a[i / 8] & (1u << (i % 8))) ? 1 : 0;
        int vb = (b[i / 8] & (1u << (i % 8))) ? 1 : 0;
        if (va && vb) { out[i / 8] |= (uint8_t)(1u << (i % 8)); c++; }
    }
    return c;
}

/* CRC：逐位算，不用查表 */
uint32_t p4_crc32_slow(const uint8_t *p, size_t n) {
    uint32_t c = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; i++) {
        c ^= p[i];
        for (int b = 0; b < 8; b++) {
            if (c & 1u) c = (c >> 1) ^ 0xEDB88320u;
            else c >>= 1;
        }
    }
    return c ^ 0xFFFFFFFFu;
}

/* CRC32/ISO-HDLC 快速路径：编译期常量查找表。
 *
 * 表项由反射多项式 0xEDB88320 的逐位递推预先算好（与 p4_crc32_slow
 * 同一定义：初值 0xFFFFFFFF，结果再异或 0xFFFFFFFF；空输入自然得 0）。
 * 每次调用不再重建表；内核只读常量表与栈，不做任何堆分配，
 * 额外堆占用与输入长度无关。整段缓冲只产生一次 ctypes 边界调用。
 */
static const uint32_t CRC32_TAB[256] = {
    0x00000000u, 0x77073096u, 0xEE0E612Cu, 0x990951BAu, 0x076DC419u, 0x706AF48Fu, 0xE963A535u, 0x9E6495A3u,
    0x0EDB8832u, 0x79DCB8A4u, 0xE0D5E91Eu, 0x97D2D988u, 0x09B64C2Bu, 0x7EB17CBDu, 0xE7B82D07u, 0x90BF1D91u,
    0x1DB71064u, 0x6AB020F2u, 0xF3B97148u, 0x84BE41DEu, 0x1ADAD47Du, 0x6DDDE4EBu, 0xF4D4B551u, 0x83D385C7u,
    0x136C9856u, 0x646BA8C0u, 0xFD62F97Au, 0x8A65C9ECu, 0x14015C4Fu, 0x63066CD9u, 0xFA0F3D63u, 0x8D080DF5u,
    0x3B6E20C8u, 0x4C69105Eu, 0xD56041E4u, 0xA2677172u, 0x3C03E4D1u, 0x4B04D447u, 0xD20D85FDu, 0xA50AB56Bu,
    0x35B5A8FAu, 0x42B2986Cu, 0xDBBBC9D6u, 0xACBCF940u, 0x32D86CE3u, 0x45DF5C75u, 0xDCD60DCFu, 0xABD13D59u,
    0x26D930ACu, 0x51DE003Au, 0xC8D75180u, 0xBFD06116u, 0x21B4F4B5u, 0x56B3C423u, 0xCFBA9599u, 0xB8BDA50Fu,
    0x2802B89Eu, 0x5F058808u, 0xC60CD9B2u, 0xB10BE924u, 0x2F6F7C87u, 0x58684C11u, 0xC1611DABu, 0xB6662D3Du,
    0x76DC4190u, 0x01DB7106u, 0x98D220BCu, 0xEFD5102Au, 0x71B18589u, 0x06B6B51Fu, 0x9FBFE4A5u, 0xE8B8D433u,
    0x7807C9A2u, 0x0F00F934u, 0x9609A88Eu, 0xE10E9818u, 0x7F6A0DBBu, 0x086D3D2Du, 0x91646C97u, 0xE6635C01u,
    0x6B6B51F4u, 0x1C6C6162u, 0x856530D8u, 0xF262004Eu, 0x6C0695EDu, 0x1B01A57Bu, 0x8208F4C1u, 0xF50FC457u,
    0x65B0D9C6u, 0x12B7E950u, 0x8BBEB8EAu, 0xFCB9887Cu, 0x62DD1DDFu, 0x15DA2D49u, 0x8CD37CF3u, 0xFBD44C65u,
    0x4DB26158u, 0x3AB551CEu, 0xA3BC0074u, 0xD4BB30E2u, 0x4ADFA541u, 0x3DD895D7u, 0xA4D1C46Du, 0xD3D6F4FBu,
    0x4369E96Au, 0x346ED9FCu, 0xAD678846u, 0xDA60B8D0u, 0x44042D73u, 0x33031DE5u, 0xAA0A4C5Fu, 0xDD0D7CC9u,
    0x5005713Cu, 0x270241AAu, 0xBE0B1010u, 0xC90C2086u, 0x5768B525u, 0x206F85B3u, 0xB966D409u, 0xCE61E49Fu,
    0x5EDEF90Eu, 0x29D9C998u, 0xB0D09822u, 0xC7D7A8B4u, 0x59B33D17u, 0x2EB40D81u, 0xB7BD5C3Bu, 0xC0BA6CADu,
    0xEDB88320u, 0x9ABFB3B6u, 0x03B6E20Cu, 0x74B1D29Au, 0xEAD54739u, 0x9DD277AFu, 0x04DB2615u, 0x73DC1683u,
    0xE3630B12u, 0x94643B84u, 0x0D6D6A3Eu, 0x7A6A5AA8u, 0xE40ECF0Bu, 0x9309FF9Du, 0x0A00AE27u, 0x7D079EB1u,
    0xF00F9344u, 0x8708A3D2u, 0x1E01F268u, 0x6906C2FEu, 0xF762575Du, 0x806567CBu, 0x196C3671u, 0x6E6B06E7u,
    0xFED41B76u, 0x89D32BE0u, 0x10DA7A5Au, 0x67DD4ACCu, 0xF9B9DF6Fu, 0x8EBEEFF9u, 0x17B7BE43u, 0x60B08ED5u,
    0xD6D6A3E8u, 0xA1D1937Eu, 0x38D8C2C4u, 0x4FDFF252u, 0xD1BB67F1u, 0xA6BC5767u, 0x3FB506DDu, 0x48B2364Bu,
    0xD80D2BDAu, 0xAF0A1B4Cu, 0x36034AF6u, 0x41047A60u, 0xDF60EFC3u, 0xA867DF55u, 0x316E8EEFu, 0x4669BE79u,
    0xCB61B38Cu, 0xBC66831Au, 0x256FD2A0u, 0x5268E236u, 0xCC0C7795u, 0xBB0B4703u, 0x220216B9u, 0x5505262Fu,
    0xC5BA3BBEu, 0xB2BD0B28u, 0x2BB45A92u, 0x5CB36A04u, 0xC2D7FFA7u, 0xB5D0CF31u, 0x2CD99E8Bu, 0x5BDEAE1Du,
    0x9B64C2B0u, 0xEC63F226u, 0x756AA39Cu, 0x026D930Au, 0x9C0906A9u, 0xEB0E363Fu, 0x72076785u, 0x05005713u,
    0x95BF4A82u, 0xE2B87A14u, 0x7BB12BAEu, 0x0CB61B38u, 0x92D28E9Bu, 0xE5D5BE0Du, 0x7CDCEFB7u, 0x0BDBDF21u,
    0x86D3D2D4u, 0xF1D4E242u, 0x68DDB3F8u, 0x1FDA836Eu, 0x81BE16CDu, 0xF6B9265Bu, 0x6FB077E1u, 0x18B74777u,
    0x88085AE6u, 0xFF0F6A70u, 0x66063BCAu, 0x11010B5Cu, 0x8F659EFFu, 0xF862AE69u, 0x616BFFD3u, 0x166CCF45u,
    0xA00AE278u, 0xD70DD2EEu, 0x4E048354u, 0x3903B3C2u, 0xA7672661u, 0xD06016F7u, 0x4969474Du, 0x3E6E77DBu,
    0xAED16A4Au, 0xD9D65ADCu, 0x40DF0B66u, 0x37D83BF0u, 0xA9BCAE53u, 0xDEBB9EC5u, 0x47B2CF7Fu, 0x30B5FFE9u,
    0xBDBDF21Cu, 0xCABAC28Au, 0x53B39330u, 0x24B4A3A6u, 0xBAD03605u, 0xCDD70693u, 0x54DE5729u, 0x23D967BFu,
    0xB3667A2Eu, 0xC4614AB8u, 0x5D681B02u, 0x2A6F2B94u, 0xB40BBE37u, 0xC30C8EA1u, 0x5A05DF1Bu, 0x2D02EF8Du
};

/* 整批边界计数：验收“一兆整批只过两次封送”时在 Python 侧读取。
 * 一次 p4_crc32 进入 = 一次 ctypes 批量调用（输入缓冲交入 + 标量结果交回）。 */
static uint64_t g_crc32_batches = 0;
static uint64_t g_crc32_bytes = 0;
static uint64_t g_crc32_block_batches = 0;
static uint64_t g_crc32_block_values = 0;

uint32_t p4_crc32(const uint8_t *p, size_t n) {
    g_crc32_batches++;
    g_crc32_bytes += n;
    uint32_t c = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; i++)
        c = CRC32_TAB[(c ^ p[i]) & 0xFFu] ^ (c >> 8);
    return c ^ 0xFFFFFFFFu;
}

/* 服务端“每块一个校验值”路径：整段连续输入按固定步长 block 切块，
 * 每块独立做 CRC32，结果写入 out（容量需 >= ceil(n/block)）。
 * 整个 1MB 批次只有一次 C 调用：输入缓冲一次封送进、结果数组一次封送出。
 * 最后一块不足 block 时按实际长度计算；n=0 时写出 0 个值。 */
size_t p4_crc32_blocks(const uint8_t *p, size_t n, size_t block,
                       uint32_t *out, size_t cap) {
    if (!p || !out || block == 0) return 0;
    size_t nblocks = (n + block - 1) / block;
    if (nblocks > cap) return 0;
    g_crc32_block_batches++;
    g_crc32_block_values += nblocks;
    for (size_t i = 0; i < nblocks; i++) {
        size_t off = i * block;
        size_t len = n - off;
        if (len > block) len = block;
        uint32_t c = 0xFFFFFFFFu;
        for (size_t j = 0; j < len; j++)
            c = CRC32_TAB[(c ^ p[off + j]) & 0xFFu] ^ (c >> 8);
        out[i] = c ^ 0xFFFFFFFFu;
    }
    return nblocks;
}

void p4_crc32_reset_stats(void) {
    g_crc32_batches = 0;
    g_crc32_bytes = 0;
    g_crc32_block_batches = 0;
    g_crc32_block_values = 0;
}

void p4_crc32_stats(uint64_t *batches, uint64_t *bytes,
                    uint64_t *block_batches, uint64_t *block_values) {
    if (batches) *batches = g_crc32_batches;
    if (bytes) *bytes = g_crc32_bytes;
    if (block_batches) *block_batches = g_crc32_block_batches;
    if (block_values) *block_values = g_crc32_block_values;
}

uint32_t p4_adler32(const uint8_t *p, size_t n) {
    uint32_t a = 1, b = 0;
    for (size_t i = 0; i < n; i++) { a = (a + p[i]) % 65521u; b = (b + a) % 65521u; }
    return (b << 16) | a;
}

uint32_t p4_murmur_mix(uint32_t h) {
    h ^= h >> 16; h *= 0x85EBCA6Bu;
    h ^= h >> 13; h *= 0xC2B2AE35u;
    h ^= h >> 16;
    return h;
}

uint32_t p4_base64_len(size_t n) { return (uint32_t)((n + 2) / 3 * 4); }

static const char B64[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

size_t p4_base64_encode(const uint8_t *in, size_t n, char *out, size_t cap) {
    size_t k = 0;
    for (size_t i = 0; i < n; i += 3) {
        uint32_t v = (uint32_t)in[i] << 16;
        if (i + 1 < n) v |= (uint32_t)in[i + 1] << 8;
        if (i + 2 < n) v |= (uint32_t)in[i + 2];
        char c0 = B64[(v >> 18) & 63], c1 = B64[(v >> 12) & 63];
        char c2 = (i + 1 < n) ? B64[(v >> 6) & 63] : '=';
        char c3 = (i + 2 < n) ? B64[v & 63] : '=';
        if (k + 4 < cap) { out[k++] = c0; out[k++] = c1; out[k++] = c2; out[k++] = c3; }
        else break;
    }
    if (cap) out[k < cap ? k : cap - 1] = 0;
    return k;
}

size_t p4_hex_encode(const uint8_t *in, size_t n, char *out, size_t cap) {
    static const char HX[] = "0123456789abcdef";
    size_t k = 0;
    for (size_t i = 0; i < n; i++) {
        if (k + 2 >= cap) break;
        out[k++] = HX[in[i] >> 4];
        out[k++] = HX[in[i] & 15];
    }
    if (cap) out[k < cap ? k : cap - 1] = 0;
    return k;
}

static int hexv(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

int p4_hex_decode(const char *in, size_t n, uint8_t *out, size_t cap) {
    if (n % 2) return -1;
    size_t m = n / 2;
    if (m > cap) return -1;
    for (size_t i = 0; i < m; i++) {
        int h = hexv(in[2 * i]), l = hexv(in[2 * i + 1]);
        if (h < 0 || l < 0) return -1;
        out[i] = (uint8_t)((h << 4) | l);
    }
    return (int)m;
}

unsigned p4_gray_encode(unsigned x) { return x ^ (x >> 1); }
unsigned p4_gray_decode(unsigned x) {
    unsigned r = 0;
    while (x) { r ^= x; x >>= 1; }
    return r;
}


/* ================= 第二批 37 个 ================= */

uint32_t p4_rotl(uint32_t x, unsigned k) {
    k &= 31u;
    if (!k) return x;
    return (x << k) | (x >> (32 - k));
}

uint32_t p4_rotr(uint32_t x, unsigned k) {
    k &= 31u;
    if (!k) return x;
    return (x >> k) | (x << (32 - k));
}

uint32_t p4_set_range(uint32_t x, unsigned lo, unsigned hi) {
    for (unsigned i = lo; i <= hi && i < 32; i++) x |= 1u << i;
    return x;
}

uint32_t p4_clear_range(uint32_t x, unsigned lo, unsigned hi) {
    for (unsigned i = lo; i <= hi && i < 32; i++) x &= ~(1u << i);
    return x;
}

uint32_t p4_toggle_range(uint32_t x, unsigned lo, unsigned hi) {
    for (unsigned i = lo; i <= hi && i < 32; i++) x ^= 1u << i;
    return x;
}

unsigned p4_count_range(uint32_t x, unsigned lo, unsigned hi) {
    unsigned c = 0;
    for (unsigned i = lo; i <= hi && i < 32; i++) if (x & (1u << i)) c++;
    return c;
}

unsigned p4_hamming(uint32_t a, uint32_t b) { return p4_popcount(a ^ b); }

unsigned p4_next_set(uint32_t x, unsigned from) {
    for (unsigned i = from; i < 32; i++) if (x & (1u << i)) return i;
    return 32;
}

unsigned p4_prev_set(uint32_t x, unsigned from) {
    if (from >= 32) from = 31;
    for (int i = (int)from; i >= 0; i--) if (x & (1u << i)) return (unsigned)i;
    return 32;
}

uint32_t p4_bit_floor(uint32_t x) {
    if (!x) return 0;
    uint32_t p = 1;
    while ((p << 1) <= x && p < 0x80000000u) p <<= 1;
    return p;
}

uint32_t p4_bit_ceil(uint32_t x) { return x ? p4_next_pow2(x) : 1u; }

uint32_t p4_spread_bits(uint32_t x) {
    uint32_t r = 0;
    for (unsigned i = 0; i < 16; i++) if (x & (1u << i)) r |= 1u << (2 * i);
    return r;
}

uint32_t p4_compress_bits(uint32_t x) {
    uint32_t r = 0;
    unsigned k = 0;
    for (unsigned i = 0; i < 32; i++) if (x & (1u << i)) r |= 1u << (k++);
    return r;
}

uint32_t p4_to_le32(uint32_t x) {
    return ((x & 0x000000FFu) << 24) | ((x & 0x0000FF00u) << 8)
         | ((x & 0x00FF0000u) >> 8) | ((x & 0xFF000000u) >> 24);
}
uint32_t p4_to_be32(uint32_t x) { return p4_to_le32(x); }
uint32_t p4_from_le32(uint32_t x) { return p4_to_le32(x); }
uint32_t p4_from_be32(uint32_t x) { return p4_to_le32(x); }

size_t p4_varint_encode(uint64_t v, uint8_t *out, size_t cap) {
    size_t k = 0;
    do {
        if (k >= cap) return 0;
        uint8_t b = (uint8_t)(v & 0x7Fu);
        v >>= 7;
        if (v) b |= 0x80u;
        out[k++] = b;
    } while (v);
    return k;
}

size_t p4_varint_decode(const uint8_t *in, size_t n, uint64_t *out) {
    uint64_t v = 0;
    unsigned shift = 0;
    for (size_t i = 0; i < n && i < 10; i++) {
        v |= (uint64_t)(in[i] & 0x7Fu) << shift;
        shift += 7;
        if (!(in[i] & 0x80u)) { *out = v; return i + 1; }
    }
    return 0;
}

uint64_t p4_zigzag_encode(int64_t v) { return ((uint64_t)v << 1) ^ (uint64_t)(v >> 63); }
int64_t p4_zigzag_decode(uint64_t v) { return (int64_t)((v >> 1) ^ (~(v & 1) + 1)); }

size_t p4_rle_bytes(const uint8_t *in, size_t n, uint8_t *out, size_t cap) {
    size_t k = 0;
    for (size_t i = 0; i < n; ) {
        uint8_t c = in[i];
        size_t j = i;
        while (j < n && in[j] == c && j - i < 255) j++;
        if (k + 2 > cap) break;
        out[k++] = (uint8_t)(j - i);
        out[k++] = c;
        i = j;
    }
    return k;
}

size_t p4_rle_unbytes(const uint8_t *in, size_t n, uint8_t *out, size_t cap) {
    size_t k = 0;
    for (size_t i = 0; i + 1 < n; i += 2) {
        uint8_t cnt = in[i], c = in[i + 1];
        for (uint8_t r = 0; r < cnt && k < cap; r++) out[k++] = c;
    }
    return k;
}

size_t p4_pack_bits(const uint8_t *in, size_t nbits, uint8_t *out, size_t cap) {
    size_t bytes = (nbits + 7) / 8;
    if (bytes > cap) return 0;
    for (size_t i = 0; i < bytes; i++) out[i] = 0;
    for (size_t i = 0; i < nbits; i++) if (in[i]) out[i / 8] |= (uint8_t)(1u << (i % 8));
    return bytes;
}

size_t p4_unpack_bits(const uint8_t *in, size_t nbits, uint8_t *out, size_t cap) {
    if (nbits > cap) return 0;
    for (size_t i = 0; i < nbits; i++) out[i] = (uint8_t)((in[i / 8] >> (i % 8)) & 1u);
    return nbits;
}

uint32_t p4_fnv1a(const uint8_t *p, size_t n) {
    uint32_t h = 2166136261u;
    for (size_t i = 0; i < n; i++) { h ^= p[i]; h *= 16777619u; }
    return h;
}

uint32_t p4_murmur3_32(const uint8_t *p, size_t n, uint32_t seed) {
    uint32_t h = seed;
    size_t i = 0;
    for (; i + 4 <= n; i += 4) {
        uint32_t k = (uint32_t)p[i] | ((uint32_t)p[i+1] << 8)
                   | ((uint32_t)p[i+2] << 16) | ((uint32_t)p[i+3] << 24);
        k *= 0xCC9E2D51u; k = p4_rotl(k, 15); k *= 0x1B873593u;
        h ^= k; h = p4_rotl(h, 13); h = h * 5u + 0xE6546B64u;
    }
    uint32_t k = 0;
    switch (n - i) {
    case 3: k ^= (uint32_t)p[i+2] << 16; /* fallthrough */
    case 2: k ^= (uint32_t)p[i+1] << 8;  /* fallthrough */
    case 1: k ^= (uint32_t)p[i];
            k *= 0xCC9E2D51u; k = p4_rotl(k, 15); k *= 0x1B873593u; h ^= k;
    }
    h ^= (uint32_t)n;
    h ^= h >> 16; h *= 0x85EBCA6Bu;
    h ^= h >> 13; h *= 0xC2B2AE35u;
    h ^= h >> 16;
    return h;
}

uint32_t p4_djb2_bytes(const uint8_t *p, size_t n) {
    uint32_t h = 5381u;
    for (size_t i = 0; i < n; i++) h = ((h << 5) + h) + p[i];
    return h;
}

uint16_t p4_crc16(const uint8_t *p, size_t n) {
    uint16_t c = 0xFFFFu;
    for (size_t i = 0; i < n; i++) {
        c ^= (uint16_t)p[i] << 8;
        for (int b = 0; b < 8; b++) c = (c & 0x8000u) ? (uint16_t)((c << 1) ^ 0x1021u) : (uint16_t)(c << 1);
    }
    return c;
}

size_t p4_base32_encode(const uint8_t *in, size_t n, char *out, size_t cap) {
    static const char B32[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    size_t k = 0;
    uint32_t buf = 0;
    unsigned bits = 0;
    for (size_t i = 0; i < n; i++) {
        buf = (buf << 8) | in[i];
        bits += 8;
        while (bits >= 5) {
            if (k + 1 >= cap) { if (cap) out[k] = 0; return k; }
            out[k++] = B32[(buf >> (bits - 5)) & 31u];
            bits -= 5;
        }
    }
    if (bits) {
        if (k + 1 >= cap) { if (cap) out[k] = 0; return k; }
        out[k++] = B32[(buf << (5 - bits)) & 31u];
    }
    if (cap) out[k < cap ? k : cap - 1] = 0;
    return k;
}

size_t p4_hex_upper(const uint8_t *in, size_t n, char *out, size_t cap) {
    static const char HX[] = "0123456789ABCDEF";
    size_t k = 0;
    for (size_t i = 0; i < n; i++) {
        if (k + 2 >= cap) break;
        out[k++] = HX[in[i] >> 4];
        out[k++] = HX[in[i] & 15];
    }
    if (cap) out[k < cap ? k : cap - 1] = 0;
    return k;
}

size_t p4_bin_str(uint32_t x, char *out, size_t cap) {
    size_t k = 0;
    for (int i = 31; i >= 0; i--) {
        if (k + 1 >= cap) break;
        out[k++] = (x & (1u << i)) ? '1' : '0';
    }
    if (cap) out[k < cap ? k : cap - 1] = 0;
    return k;
}

void p4_bit_transpose32(uint32_t *rows) {
    for (int i = 0; i < 32; i++) {
        for (int j = i + 1; j < 32; j++) {
            uint32_t a = (rows[i] >> j) & 1u;
            uint32_t b = (rows[j] >> i) & 1u;
            if (a != b) {
                rows[i] ^= 1u << j;
                rows[j] ^= 1u << i;
            }
        }
    }
}

uint32_t p4_gray_to_bin(uint32_t g) {
    uint32_t r = 0;
    while (g) { r ^= g; g >>= 1; }
    return r;
}

unsigned p4_bit_width(uint32_t x) {
    unsigned w = 0;
    while (x) { w++; x >>= 1; }
    return w;
}

unsigned p4_popcount64(uint64_t x) {
    unsigned c = 0;
    for (int i = 0; i < 64; i++) if (x & (1ull << i)) c++;
    return c;
}
