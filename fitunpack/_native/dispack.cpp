// FreeArc dispack070 framing around the original bounds-checked DisUnFilter.
#define FREEARC_UNIX
#define FREEARC_INTEL_BYTE_ORDER
#define FREEARC_64BIT
#define FREEARC_DECOMPRESS_ONLY
#include <Compression/DisPack/DisPack.cpp>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <vector>

static void read_exact(FILE* file, void* data, size_t size) {
    if (std::fread(data, 1, size, file) != size) throw std::runtime_error("truncated dispack stream");
}
static std::uint32_t word(FILE* file) {
    unsigned char b[4]; read_exact(file, b, 4);
    return b[0] | (unsigned(b[1]) << 8) | (unsigned(b[2]) << 16) | (unsigned(b[3]) << 24);
}
int main(int argc, char** argv) {
    if (argc != 3) { std::fprintf(stderr, "usage: dispack INPUT OUTPUT\n"); return 2; }
    FILE* input = std::fopen(argv[1], "rb");
    FILE* output = std::fopen(argv[2], "wbx");
    if (!input || !output) { std::fprintf(stderr, "cannot open input/create new output\n"); return 2; }
    try {
        constexpr unsigned limit = 8 * 1024 * 1024, data_tag = 0xc71b3ae1;
        const unsigned chunk = word(input);
        if (!chunk || chunk > limit) throw std::runtime_error("invalid dispack chunk size");
        unsigned address = 1u << 30;
        while (std::fgetc(input) != EOF) {
            if (std::fseek(input, -1, SEEK_CUR)) throw std::runtime_error("input seek failed");
            unsigned tag = word(input), size, packed, skip = 0;
            std::vector<unsigned char> data, decoded;
            if ((tag ^ data_tag) >= 16 || tag == data_tag) {
                size = tag == data_tag ? word(input) : chunk;
                skip = tag == data_tag ? 0 : 4;
                if (size < skip || size > limit) throw std::runtime_error("invalid dispack data size");
                data.resize(size);
                if (skip) std::memcpy(data.data(), &tag, 4);
                read_exact(input, data.data() + skip, size - skip);
            } else if (tag == data_tag + 1) {
                size = word(input); packed = word(input);
                if (!size || size > limit || packed > limit + limit / 4 + 1024)
                    throw std::runtime_error("invalid dispack executable size");
                data.resize(packed); decoded.resize(size);
                read_exact(input, data.data(), packed);
                if (!DisUnFilter(data.data(), packed, decoded.data(), size, address))
                    throw std::runtime_error("invalid dispack executable streams");
                data.swap(decoded);
            } else throw std::runtime_error("unsupported dispack tag");
            if (std::fwrite(data.data(), 1, size, output) != size)
                throw std::runtime_error("dispack output write failed");
            address += size;
            if (address >= 3u << 30) address -= 2u << 30;
        }
        if (std::ferror(input)) throw std::runtime_error("dispack input read failed");
        std::fclose(input);
        if (std::fclose(output)) throw std::runtime_error("dispack output close failed");
        return 0;
    } catch (const std::exception& error) {
        std::fprintf(stderr, "%s\n", error.what()); return 2;
    }
}
