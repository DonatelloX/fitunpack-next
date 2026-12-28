// Decoder for FreeArc "4x4:bNmb:bcm" streams.
//
// usage: bcm SOURCE OFFSET LENGTH TARGET MAXIMUM
//
// The BCM 1.25 model and inverse transform are derived from BCM, under this notice:
//
// Copyright (C) 2008-2016 Ilya Muravyov
//
// Permission is hereby granted, free of charge, to any person obtaining a copy of
// this software and associated documentation files (the "Software"), to deal in the
// Software without restriction, including without limitation the rights to use,
// copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the
// Software, and to permit persons to whom the Software is furnished to do so,
// subject to the following conditions:
//
// The above copyright notice and this permission notice shall be included in all
// copies or substantial portions of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
// FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
// COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN
// AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
// WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <vector>

namespace {

constexpr uint32_t MAX_BLOCK = 256u << 20;

[[noreturn]] void fail(const char *message) {
    std::fprintf(stderr, "bcm: %s\n", message);
    std::exit(1);
}

struct Input {
    const uint8_t *data;
    size_t size, position = 0;
    int byte() {
        // The range decoder reads at most a few bytes past a valid stream.
        if (position >= size) {
            if (++position > size + 8) fail("truncated block");
            return 0xff;
        }
        return data[position++];
    }
};

template <int RATE> struct Counter {
    uint16_t p = 1 << 15;
    void update(int bit) {
        if (bit) p += (p ^ 65535) >> RATE;
        else p -= p >> RATE;
    }
};

struct Model {
    Input &input;
    uint32_t low = 0, high = 0xffffffffu, code = 0;
    Counter<2> counter0[256];
    Counter<4> counter1[256][256];
    Counter<6> counter2[2][256][17];
    int c1 = 0, c2 = 0, run = 0;

    explicit Model(Input &source) : input(source) {
        for (auto &table : counter2)
            for (auto &row : table)
                for (int k = 0; k < 17; ++k) row[k].p = (k << 12) - (k == 16);
        for (int i = 0; i < 4; ++i) code = (code << 8) + input.byte();
    }

    int bit(uint32_t p) {
        const uint32_t mid =
            low + static_cast<uint32_t>((static_cast<uint64_t>(high - low) * (p << 14)) >> 32);
        const int result = code <= mid;
        if (result) high = mid;
        else low = mid + 1;
        while ((low ^ high) < (1u << 24)) {
            low <<= 8;
            high = (high << 8) + 255;
            code = (code << 8) + input.byte();
        }
        return result;
    }

    uint32_t number() {
        uint32_t n = 0;
        for (int i = 0; i < 32; ++i) n += n + bit(1 << 17);
        return n;
    }

    int symbol() {
        if (c1 == c2) ++run;
        else run = 0;
        const int f = run > 2;
        int context = 1;
        while (context < 256) {
            const int p0 = counter0[context].p;
            const int p1 = counter1[c1][context].p;
            const int p2 = counter1[c2][context].p;
            const int p = ((p0 + p1) * 7 + p2 + p2) >> 4;
            const int j = p >> 12;
            const int x1 = counter2[f][context][j].p;
            const int x2 = counter2[f][context][j + 1].p;
            const int sse = x1 + (((x2 - x1) * (p & 4095)) >> 12);
            const int value = bit(sse * 3 + p);
            counter0[context].update(value);
            counter1[c1][context].update(value);
            counter2[f][context][j].update(value);
            counter2[f][context][j + 1].update(value);
            context += context + value;
        }
        c2 = c1;
        return c1 = context & 255;
    }
};

struct Crc {
    uint32_t table[256], value = 0xffffffffu;
    Crc() {
        for (uint32_t i = 0; i < 256; ++i) {
            uint32_t r = i;
            for (int j = 0; j < 8; ++j) r = (r >> 1) ^ (0xedb88320u & (0u - (r & 1)));
            table[i] = r;
        }
    }
    void update(uint8_t c) { value = table[(value ^ c) & 255] ^ (value >> 8); }
    uint32_t result() const { return ~value; }
};

// One BCM file: "BCM!", blocks of (size, index, symbols), a zero size and the CRC32.
void decode_bcm(const uint8_t *data, size_t size, std::vector<uint8_t> &output, size_t expected) {
    if (size < 4 || std::memcmp(data, "BCM!", 4)) fail("block is not in BCM format");
    Input input{data + 4, size - 4};
    auto model = std::make_unique<Model>(input);
    Crc crc;
    std::vector<uint8_t> block;
    std::vector<uint32_t> next;
    output.clear();
    while (const uint32_t n = model->number()) {
        if (n > expected - output.size()) fail("block is larger than declared");
        const uint32_t index = model->number();
        if (index < 1 || index > n) fail("invalid transform index");
        block.resize(n);
        next.resize(n);
        uint32_t counts[257] = {0};
        for (uint32_t i = 0; i < n; ++i) ++counts[(block[i] = model->symbol()) + 1];
        for (int i = 1; i < 256; ++i) counts[i] += counts[i - 1];
        for (uint32_t i = 0; i < n; ++i) next[counts[block[i]]++] = i + (i >= index);
        const size_t start = output.size();
        for (uint32_t p = index; p;) {
            p = next[p - 1];
            const uint32_t at = p - (p >= index);
            if (at >= n || output.size() - start >= n) fail("corrupt transform");
            output.push_back(block[at]);
            crc.update(block[at]);
        }
        if (output.size() - start != n) fail("corrupt transform");
    }
    if (model->number() != crc.result()) fail("CRC error");
    if (output.size() != expected) fail("block is shorter than declared");
}

uint64_t number(const char *text) {
    char *end = nullptr;
    const unsigned long long value = std::strtoull(text, &end, 10);
    if (!*text || *end) fail("invalid argument");
    return value;
}

bool read32(std::FILE *stream, uint64_t &left, uint32_t &value) {
    uint8_t raw[4];
    if (left < 4 || std::fread(raw, 1, 4, stream) != 4) return false;
    left -= 4;
    value = raw[0] | raw[1] << 8 | raw[2] << 16 | static_cast<uint32_t>(raw[3]) << 24;
    return true;
}

}  // namespace

int main(int argc, char **argv) {
    if (argc != 6) fail("usage: bcm SOURCE OFFSET LENGTH TARGET MAXIMUM");
    const uint64_t offset = number(argv[2]), maximum = number(argv[5]);
    uint64_t left = number(argv[3]), written = 0;
    std::FILE *source = std::fopen(argv[1], "rb");
    if (!source || fseeko(source, static_cast<off_t>(offset), SEEK_SET)) fail("cannot read source");
    std::FILE *target = std::fopen(argv[4], "wbx");
    if (!target) fail("cannot create target");

    uint32_t version = 0;
    if (!read32(source, left, version) || version != 0) fail("unsupported 4x4 header");
    std::vector<uint8_t> packed, output;
    while (left) {
        uint32_t expected = 0, size = 0;
        if (!read32(source, left, expected) || !read32(source, left, size)) fail("truncated 4x4 header");
        const bool stored = expected == 0xffffffffu;
        if (!size || size > left || size > MAX_BLOCK + (MAX_BLOCK >> 3) ||
            (!stored && (!expected || expected > MAX_BLOCK)))
            fail("invalid 4x4 block size");
        packed.resize(size);
        if (std::fread(packed.data(), 1, size, source) != size) fail("truncated 4x4 block");
        left -= size;
        if (stored) output.swap(packed);
        else decode_bcm(packed.data(), packed.size(), output, expected);
        written += output.size();
        if (written > maximum) fail("output exceeds the declared limit");
        if (std::fwrite(output.data(), 1, output.size(), target) != output.size()) fail("write failed");
    }
    if (std::fclose(target)) fail("write failed");
    std::fclose(source);
    return 0;
}
