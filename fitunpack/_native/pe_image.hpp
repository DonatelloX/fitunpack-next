#pragma once

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <functional>
#include <stdexcept>
#include <string>
#include <vector>
#include <sys/mman.h>
#include <unistd.h>

#if !defined(__linux__) || !defined(__x86_64__) || !defined(MAP_FIXED_NOREPLACE)
#error "PeImage requires Linux x86-64 with MAP_FIXED_NOREPLACE headers"
#endif

// Prototype fixed-base AMD64 mapper, not a general PE loader or a sandbox.
// Maps RWX; never runs entry points/TLS callbacks. Caller pins the file hash and
// supplies Microsoft-x64-ABI hooks/imports, initialization and execution policy.
class PeImage {
public:
    using Resolver = std::function<void*(const std::string&, const std::string&)>;

    PeImage(const std::string& path, const Resolver& resolver) {
        try {
            std::ifstream file(path, std::ios::binary | std::ios::ate);
            const auto length = file.tellg();
            require(file && length > 0 && length <= static_cast<std::streamoff>(limit), "invalid file size/open");
            std::vector<std::uint8_t> bytes(static_cast<std::size_t>(length));
            file.seekg(0);
            require(bool(file.read(reinterpret_cast<char*>(bytes.data()), bytes.size())), "short file read");
            auto get = [&](std::size_t at, unsigned width) -> std::uint64_t {
                require(range(at, width, bytes.size()), "truncated PE field");
                std::uint64_t value = 0;
                for (unsigned i = 0; i < width; ++i) value |= std::uint64_t(bytes[at + i]) << (8 * i);
                return value;
            };
            require(get(0, 2) == 0x5a4d, "not MZ");
            const auto pe = static_cast<std::size_t>(get(0x3c, 4));
            require(get(pe, 4) == 0x4550 && get(pe + 4, 2) == 0x8664, "not AMD64 PE");
            const auto count = get(pe + 6, 2), optional_size = get(pe + 20, 2);
            require((get(pe + 22, 2) & 2) != 0, "not executable image");
            const auto opt = pe + 24;
            require(optional_size >= 128 && range(opt, optional_size, bytes.size()), "bad optional header");
            require(get(opt, 2) == 0x20b, "not PE32+");
            const auto directories = get(opt + 108, 4);
            require(directories >= 2 && directories <= (optional_size - 112) / 8, "bad directory count");
            // Exact preferred-base mapping needs no relocation, even if a table exists.
            size_ = static_cast<std::size_t>(get(opt + 56, 4));
            const auto headers = get(opt + 60, 4), preferred = get(opt + 24, 8);
            const auto page = ::sysconf(_SC_PAGESIZE);
            require(page > 0 && size_ && size_ <= limit && size_ % page == 0, "bad image size");
            require(preferred && preferred % page == 0 && preferred <= UINTPTR_MAX - size_, "bad image base");
            const auto sections = opt + static_cast<std::size_t>(optional_size);
            require(count && count <= 96 && range(sections, count * 40, headers), "bad section table");
            require(headers <= bytes.size() && headers <= size_, "bad header size");
            struct Section { std::size_t rva, size, raw, raw_size; };
            std::vector<Section> layout;
            for (std::size_t i = 0; i < count; ++i) {
                const auto s = sections + i * 40;
                Section section{static_cast<std::size_t>(get(s + 12, 4)),
                    static_cast<std::size_t>(std::max(get(s + 8, 4), get(s + 16, 4))),
                    static_cast<std::size_t>(get(s + 20, 4)), static_cast<std::size_t>(get(s + 16, 4))};
                require(range(section.rva, section.size, size_) && section.rva >= headers, "bad section RVA");
                require(range(section.raw, section.raw_size, bytes.size()), "bad section raw range");
                for (const auto& prior : layout)
                    require(!section.size || !prior.size || section.rva >= prior.rva + prior.size ||
                            prior.rva >= section.rva + section.size, "overlapping sections");
                layout.push_back(section);
            }
            void* wanted = reinterpret_cast<void*>(static_cast<std::uintptr_t>(preferred));
            void* mapped = ::mmap(wanted, size_, PROT_READ | PROT_WRITE | PROT_EXEC,
                                 MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
            require(mapped != MAP_FAILED, "cannot reserve preferred image base");
            if (mapped != wanted) { // Older kernels may ignore MAP_FIXED_NOREPLACE.
                ::munmap(mapped, size_);
                require(false, "kernel did not honor exact image base");
            }
            base_ = static_cast<std::uint8_t*>(mapped);
            std::memcpy(base_, bytes.data(), headers);
            for (const auto& s : layout)
                if (s.raw_size) std::memcpy(base_ + s.rva, bytes.data() + s.raw, s.raw_size);
            // Anonymous mappings already zero-fill section tails and image gaps.
            const auto imports = get(opt + 120, 4), import_size = get(opt + 124, 4);
            require(bool(imports) == bool(import_size), "inconsistent import directory");
            if (imports) {
                checked(imports, import_size);
                bool ended = false;
                for (std::size_t offset = 0; range(offset, 20, import_size); offset += 20) {
                    const auto d = static_cast<std::size_t>(imports) + offset;
                    bool empty = true;
                    for (unsigned i = 0; i < 20; ++i) empty &= base_[d + i] == 0;
                    if (empty) { ended = true; break; }
                    const auto dll = string(word(d + 12, 4));
                    const auto iat = word(d + 16, 4), original = word(d, 4);
                    require(iat != 0, "missing import address table");
                    std::size_t lookup = original ? original : iat, target = iat;
                    for (;;) {
                        const auto entry = word(lookup, 8);
                        checked(target, 8);
                        if (!entry) break;
                        std::string symbol;
                        if (entry >> 63) symbol = "ordinal:" + std::to_string(entry & 0xffff);
                        else {
                            require(entry <= UINT32_MAX, "bad import name RVA");
                            checked(entry, 2);
                            symbol = string(static_cast<std::size_t>(entry) + 2);
                        }
                        void* function = !(entry >> 63) && resolver ? resolver(dll, symbol) : nullptr;
                        if (!function) function = missing(dll + "!" + symbol);
                        const auto pointer = reinterpret_cast<std::uintptr_t>(function);
                        std::memcpy(base_ + target, &pointer, 8);
                        lookup += 8;
                        target += 8;
                    }
                }
                require(ended, "unterminated import descriptors");
            }
        } catch (...) { release(); throw; }
    }

    ~PeImage() { release(); }
    PeImage(const PeImage&) = delete;
    PeImage& operator=(const PeImage&) = delete;

    void* address(std::size_t rva) const { return checked(rva, 1); }
    void hook(std::size_t rva, void* callback) {
        require(callback != nullptr, "null hook");
        jump(checked(rva, 12), reinterpret_cast<std::uintptr_t>(callback));
    }

private:
    static constexpr std::size_t limit = 64 * 1024 * 1024;
    std::uint8_t* base_ = nullptr;
    std::size_t size_ = 0;
    struct Stub { void* pointer; std::size_t size; };
    std::vector<Stub> stubs_;
    static bool range(std::size_t at, std::size_t n, std::size_t total) {
        return at <= total && n <= total - at;
    }
    static void require(bool condition, const char* message) {
        if (!condition) throw std::runtime_error(std::string("PeImage: ") + message);
    }
    std::uint8_t* checked(std::size_t rva, std::size_t n) const {
        require(base_ && range(rva, n, size_), "RVA out of bounds");
        return base_ + rva;
    }
    std::uint64_t word(std::size_t rva, unsigned width) const {
        std::uint64_t result = 0;
        std::memcpy(&result, checked(rva, width), width);
        return result;
    }
    std::string string(std::size_t rva) const {
        const auto* start = checked(rva, 1);
        const auto* end = static_cast<const std::uint8_t*>(std::memchr(start, 0, size_ - rva));
        require(end != nullptr, "unterminated import string");
        return std::string(reinterpret_cast<const char*>(start), end - start);
    }
    [[noreturn]] static void __attribute__((sysv_abi)) fail(const char* name) {
        std::fprintf(stderr, "PeImage: unresolved import called: %s\n", name);
        std::abort();
    }
    static void jump(std::uint8_t* p, std::uintptr_t destination) {
        p[0] = 0x48; p[1] = 0xb8; // movabs rax, destination; jmp rax
        std::memcpy(p + 2, &destination, 8); p[10] = 0xff; p[11] = 0xe0;
    }
    void* missing(const std::string& name) {
        const auto page = static_cast<std::size_t>(::sysconf(_SC_PAGESIZE));
        const auto length = ((22 + name.size() + 1 + page - 1) / page) * page;
        stubs_.push_back({nullptr, length});
        void* p = ::mmap(nullptr, length, PROT_READ | PROT_WRITE | PROT_EXEC,
                         MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        require(p != MAP_FAILED, "cannot allocate import trap");
        stubs_.back().pointer = p;
        auto* code = static_cast<std::uint8_t*>(p);
        std::memcpy(code + 22, name.c_str(), name.size() + 1);
        const auto label = reinterpret_cast<std::uintptr_t>(code + 22);
        code[0] = 0x48; code[1] = 0xbf; // movabs rdi, name; tail-call SysV fail
        std::memcpy(code + 2, &label, 8);
        jump(code + 10, reinterpret_cast<std::uintptr_t>(&fail));
        return p;
    }
    void release() noexcept {
        for (const auto& stub : stubs_) if (stub.pointer) ::munmap(stub.pointer, stub.size);
        if (base_) ::munmap(base_, size_);
        base_ = nullptr;
    }
};
