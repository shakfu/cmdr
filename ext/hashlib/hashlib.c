/* SHA-256 digests, as Python's hashlib.sha256(...).hexdigest(). The
 * algorithm is FIPS 180-4's; cmdr links no crypto library. */
#define _POSIX_C_SOURCE 200809L
#include "cmdr.h"

#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define COMMAND(name) \
    static int name(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv, \
                    cmdr_value *result, char **error)

typedef struct {
    uint32_t state[8];
    uint64_t length; /* Bytes hashed so far. */
    unsigned char block[64];
    size_t used;     /* Bytes waiting in block. */
} sha256;

static const uint32_t k[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
};

static uint32_t rotr(uint32_t x, int n) { return x >> n | x << (32 - n); }

static void compress(sha256 *h, const unsigned char *p)
{
    uint32_t w[64], s[8];
    for (int i = 0; i < 16; ++i)
        w[i] = (uint32_t)p[4 * i] << 24 | (uint32_t)p[4 * i + 1] << 16 | (uint32_t)p[4 * i + 2] << 8 | p[4 * i + 3];
    for (int i = 16; i < 64; ++i) {
        uint32_t s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ w[i - 15] >> 3;
        uint32_t s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ w[i - 2] >> 10;
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    memcpy(s, h->state, sizeof(s));
    for (int i = 0; i < 64; ++i) {
        uint32_t t1 = s[7] + (rotr(s[4], 6) ^ rotr(s[4], 11) ^ rotr(s[4], 25))
                      + ((s[4] & s[5]) ^ (~s[4] & s[6])) + k[i] + w[i];
        uint32_t t2 = (rotr(s[0], 2) ^ rotr(s[0], 13) ^ rotr(s[0], 22))
                      + ((s[0] & s[1]) ^ (s[0] & s[2]) ^ (s[1] & s[2]));
        memmove(s + 1, s, 7 * sizeof(*s));
        s[4] += t1;
        s[0] = t1 + t2;
    }
    for (int i = 0; i < 8; ++i) h->state[i] += s[i];
}

static void start(sha256 *h)
{
    static const uint32_t initial[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                                        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
    memcpy(h->state, initial, sizeof(initial));
    h->length = 0;
    h->used = 0;
}

static void update(sha256 *h, const unsigned char *data, size_t n)
{
    h->length += n;
    while (n) {
        size_t take = 64 - h->used < n ? 64 - h->used : n;
        memcpy(h->block + h->used, data, take);
        h->used += take;
        data += take;
        n -= take;
        if (h->used == 64) {
            compress(h, h->block);
            h->used = 0;
        }
    }
}

/* The digest as 64 lowercase hex digits. */
static cmdr_value finish(sha256 *h)
{
    uint64_t bits = h->length * 8;
    unsigned char pad[72] = {0x80};
    size_t n = (h->used < 56 ? 56 : 120) - h->used;
    for (int i = 0; i < 8; ++i) pad[n + i] = (unsigned char)(bits >> (56 - 8 * i));
    update(h, pad, n + 8);
    char hex[65];
    for (int i = 0; i < 32; ++i) snprintf(hex + 2 * i, 3, "%02x", (unsigned)(h->state[i / 4] >> (24 - 8 * (i % 4)) & 255));
    return cmdr_text(hex, 64);
}

COMMAND(sha256_command)
{
    if (argc != 1) return cmdr_error(error, "usage: hashlib.sha256 TEXT");
    const char *text = cmdr_text_of(&argv[0]);
    sha256 h;
    start(&h);
    update(&h, (const unsigned char *)text, strlen(text));
    *result = finish(&h);
    return 0;
}

COMMAND(sha256_file_command)
{
    if (argc != 1) return cmdr_error(error, "usage: hashlib.sha256-file PATH");
    const char *path = cmdr_text_of(&argv[0]);
    FILE *file = fopen(path, "rb");
    if (!file) return cmdr_error(error, "hashlib.sha256-file %s: %s", path, strerror(errno));
    sha256 h;
    start(&h);
    unsigned char chunk[4096];
    size_t n;
    while ((n = fread(chunk, 1, sizeof(chunk), file))) update(&h, chunk, n);
    int failed = ferror(file);
    fclose(file);
    if (failed) return cmdr_error(error, "hashlib.sha256-file %s: read failed", path);
    *result = finish(&h);
    return 0;
}

static const cmdr_command commands[] = {
    {.name = "sha256", .usage = "sha256 TEXT", .args = CMDR_ARGS(1, 1), .docstring = "Return TEXT's SHA-256 digest in hex",
     .run = sha256_command, .text = 1},
    {.name = "sha256-file", .usage = "sha256-file PATH", .args = CMDR_ARGS(1, 1), .docstring = "Return a file's SHA-256 digest in hex",
     .run = sha256_file_command, .text = 1},
};
const cmdr cmdr_ext_hashlib = {commands, sizeof(commands) / sizeof(commands[0]), NULL};
