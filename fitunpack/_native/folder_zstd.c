#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "zstd.h"

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    if (strcmp(argv[1], "--zstd-version") == 0) {
        printf("%u\n", ZSTD_versionNumber());
        return 0;
    }
    if (ZSTD_versionNumber() != 10400) {
        fputs("folder reconstruction requires Zstandard 1.4.0\n", stderr);
        return 2;
    }
    int level = atoi(argv[1]);
    if (level < 1 || level > 22) return 2;
    static unsigned char in[131072], out[131591];
    uint64_t size;
    size_t got;
    while ((got = fread(&size, 1, sizeof(size), stdin)) == sizeof(size)) {
        ZSTD_CCtx *ctx = ZSTD_createCCtx();
        if (!ctx || ZSTD_isError(ZSTD_CCtx_setParameter(ctx, ZSTD_c_compressionLevel, level)) ||
            ZSTD_isError(ZSTD_CCtx_setParameter(ctx, ZSTD_c_nbWorkers, 1)) ||
            ZSTD_isError(ZSTD_CCtx_setParameter(ctx, ZSTD_c_overlapLog, 6)) ||
            ZSTD_isError(ZSTD_CCtx_setPledgedSrcSize(ctx, size))) return 2;
        for (;;) {
            size_t n = size < sizeof(in) ? size : sizeof(in);
            if (fread(in, 1, n, stdin) != n) return 2;
            size -= n;
            ZSTD_inBuffer src = {in, n, 0};
            size_t pending;
            do {
                ZSTD_outBuffer dst = {out, sizeof(out), 0};
                pending = ZSTD_compressStream2(ctx, &dst, &src, n ? ZSTD_e_continue : ZSTD_e_end);
                if (ZSTD_isError(pending) || fwrite(out, 1, dst.pos, stdout) != dst.pos) return 2;
            } while (src.pos < n || (!n && pending));
            if (!n) break;
        }
        ZSTD_freeCCtx(ctx);
    }
    return got || ferror(stdin) || fflush(stdout) ? 2 : 0;
}
