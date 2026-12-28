#include <cstddef>
#include <cstdint>
#include <cstring>

// Slicing-by-8 for any reflected polynomial. The caller passes its byte table.
extern "C" std::uint32_t fitunpack_crc(const unsigned char* data, std::size_t size,
                                       std::uint32_t previous, const std::uint32_t* table) {
    auto value = ~previous;
#if __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
    if (size >= 16384) {  // Below this, deriving the tables costs more than it saves.
        std::uint32_t slice[8][256];
        for (int i = 0; i < 256; ++i) {
            slice[0][i] = table[i];
            for (int k = 1; k < 8; ++k)
                slice[k][i] = (slice[k - 1][i] >> 8) ^ table[slice[k - 1][i] & 255];
        }
        for (; size >= 8; size -= 8, data += 8) {
            std::uint32_t low, high;
            std::memcpy(&low, data, 4);
            std::memcpy(&high, data + 4, 4);
            low ^= value;
            value = slice[7][low & 255] ^ slice[6][low >> 8 & 255]
                  ^ slice[5][low >> 16 & 255] ^ slice[4][low >> 24]
                  ^ slice[3][high & 255] ^ slice[2][high >> 8 & 255]
                  ^ slice[1][high >> 16 & 255] ^ slice[0][high >> 24];
        }
    }
#endif
    for (std::size_t i = 0; i < size; ++i)
        value = (value >> 8) ^ table[(value ^ data[i]) & 255];
    return ~value;
}
