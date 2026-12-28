// Yaz0 greedy token encoder with oldest-match tie breaking.
#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <memory>
#include <vector>

namespace {
constexpr std::size_t max_input = 160u << 20;
constexpr int largest_window = 4096;
constexpr int buckets = 1 << 16;

class Matches {
    const std::uint8_t* input;
    int window;
    int indexed = 0;
    std::array<int, buckets> first;
    std::array<int, buckets> last;
    std::array<int, largest_window> next;

    unsigned key(int position) const {
        const auto* bytes = input + position;
        unsigned value = (unsigned(bytes[0]) << 16) | (unsigned(bytes[1]) << 8) | bytes[2];
        return (value * 0x9e3779b1u) >> 16;
    }

public:
    Matches(const std::uint8_t* bytes, int range) : input(bytes), window(range) {
        first.fill(-1);
        last.fill(-1);
    }

    void advance(int position) {
        while (indexed < position) {
            const int expired = indexed - window;
            if (expired >= 0) {
                unsigned bucket = key(expired);
                first[bucket] = next[expired % largest_window];
                if (first[bucket] < 0) {
                    last[bucket] = -1;
                }
            }

            unsigned bucket = key(indexed);
            if (last[bucket] >= 0) {
                next[last[bucket] % largest_window] = indexed;
            } else {
                first[bucket] = indexed;
            }
            last[bucket] = indexed;
            next[indexed % largest_window] = -1;
            ++indexed;
        }
    }

    int begin(int position) const { return first[key(position)]; }
    int after(int position) const { return next[position % largest_window]; }
};
constexpr std::size_t max_match = 273;

bool compress_yaz0(const std::vector<std::uint8_t>& input, std::FILE* output, int window) {
    std::array<std::uint8_t, 16> header{'Y', 'a', 'z', '0'};
    for (unsigned byte = 0; byte < 4; ++byte) {
        header[7 - byte] = static_cast<std::uint8_t>(input.size() >> (8 * byte));
    }
    if (std::fwrite(header.data(), 1, header.size(), output) != header.size()) {
        return false;
    }

    Matches matches(input.data(), window);
    std::size_t position = 0;
    while (position < input.size()) {
        std::array<std::uint8_t, 25> group{};
        std::size_t used = 1;
        for (unsigned token = 0; token < 8 && position < input.size(); ++token) {
            const auto* current = input.data() + position;
            const auto limit = std::min(max_match, input.size() - position);
            std::size_t length = 2;
            std::size_t distance = 0;
            if (limit > length) {
                matches.advance(static_cast<int>(position));
                for (int index = matches.begin(static_cast<int>(position));
                     index >= 0 && limit > length; index = matches.after(index)) {
                    const auto* candidate = input.data() + index;
                    if (candidate[length] != current[length] || std::memcmp(candidate, current, 3) != 0) {
                        continue;
                    }
                    std::size_t matched = 3;
                    while (matched < limit && candidate[matched] == current[matched]) {
                        ++matched;
                    }
                    if (matched > length) {
                        length = matched;
                        distance = current - candidate - 1;
                    }
                }
            }

            if (length < 3) {
                group[0] |= 0x80u >> token;
                group[used++] = input[position++];
                continue;
            }

            const auto size_code = length <= 17 ? (length - 2) << 4 : 0;
            group[used++] = static_cast<std::uint8_t>(size_code | (distance >> 8));
            group[used++] = static_cast<std::uint8_t>(distance);
            if (length > 17) {
                group[used++] = static_cast<std::uint8_t>(length - 18);
            }
            position += length;
        }
        if (std::fwrite(group.data(), 1, used, output) != used) {
            return false;
        }
    }
    return std::fflush(output) == 0;
}
}  // namespace

int main(int argc, char** argv) {
    if (argc != 3 && (argc != 4 || std::strcmp(argv[3], "9") != 0)) {
        std::fputs("usage: yaz0_level1 INPUT OUTPUT [9]\n", stderr);
        return 2;
    }
    std::ifstream source(argv[1], std::ios::binary | std::ios::ate);
    const auto size = source.tellg();
    if (size < 0 || static_cast<std::uint64_t>(size) > max_input) {
        std::fputs("Yaz0 source unavailable or exceeds 160 MiB\n", stderr);
        return 1;
    }
    source.seekg(0);
    std::vector<std::uint8_t> input(static_cast<std::size_t>(size));
    if (size && !source.read(reinterpret_cast<char*>(input.data()), size)) {
        std::fputs("truncated Yaz0 source\n", stderr);
        return 1;
    }
    using File = std::unique_ptr<std::FILE, decltype(&std::fclose)>;
    File output(std::fopen(argv[2], "wbx"), &std::fclose);
    if (!output || !compress_yaz0(input, output.get(), argc == 4 ? largest_window : 256) || std::fclose(output.release()) != 0) {
        std::fputs("could not write Yaz0 output\n", stderr);
        return 1;
    }
    return 0;
}
