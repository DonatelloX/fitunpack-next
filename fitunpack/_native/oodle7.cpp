#include "pe_image.hpp"

#include <array>
#include <asm/prctl.h>
#include <chrono>
#include <iostream>
#include <pthread.h>
#include <sys/syscall.h>

#define MS __attribute__((ms_abi))

using Size = std::size_t;
constexpr Size max_record = 32 * 1024 * 1024;

static void set_guest_stack_limit() {
    // The pinned MSVC stack probe reads NT_TIB.StackLimit through GS:0x10.
    alignas(64) static std::array<void*, 3> tib{};
    pthread_attr_t attributes;
    if (pthread_getattr_np(pthread_self(), &attributes))
        throw std::runtime_error("cannot inspect native thread stack");
    Size size = 0;
    const auto error = pthread_attr_getstack(&attributes, &tib[2], &size);
    pthread_attr_destroy(&attributes);
    if (error || ::syscall(SYS_arch_prctl, ARCH_SET_GS, tib.data()))
        throw std::runtime_error("cannot set guest stack limit");
}

static void* MS allocate(Size size, int alignment) {
    void* memory = nullptr;
    if (::posix_memalign(&memory, std::max(alignment, 8), size)) return nullptr;
    return memory;
}

static void MS deallocate(void* memory) { std::free(memory); }
static void* MS copy(void* destination, const void* source, Size size) {
    return std::memcpy(destination, source, size);
}
static void* MS move(void* destination, const void* source, Size size) {
    return std::memmove(destination, source, size);
}
static void* MS fill(void* destination, int value, Size size) {
    return std::memset(destination, value, size);
}
static int MS performance_counter(std::int64_t* value) {
    *value = std::chrono::steady_clock::now().time_since_epoch().count();
    return 1;
}

static void* resolve(const std::string& library, const std::string& name) {
    if (library == "VCRUNTIME140.dll") {
        if (name == "memcpy") return reinterpret_cast<void*>(copy);
        if (name == "memmove") return reinterpret_cast<void*>(move);
        if (name == "memset") return reinterpret_cast<void*>(fill);
    }
    if (library == "api-ms-win-crt-heap-l1-1-0.dll" && name == "free")
        return reinterpret_cast<void*>(deallocate);
    if (library == "KERNEL32.dll" && name == "QueryPerformanceCounter")
        return reinterpret_cast<void*>(performance_counter);
    return nullptr;
}

int main(int argc, char** argv) {
    try {
        if (argc != 2) throw std::runtime_error("expected pinned DLL path");

        // These entry points are for the DLL digest checked by the Python caller.
        PeImage image(argv[1], resolve);
        set_guest_stack_limit();
        using Allocators = void (MS *)(decltype(&allocate), decltype(&deallocate));
        using Bound = Size (MS *)(int, Size);
        using Compress = Size (MS *)(int, const void*, Size, void*, int, void*, void*, void*, void*, Size);
        reinterpret_cast<Allocators>(image.address(0x706e0))(allocate, deallocate);
        const auto bound = reinterpret_cast<Bound>(image.address(0x73ea0));
        const auto compress = reinterpret_cast<Compress>(image.address(0x725c0));
        std::vector<char> input, output;
        std::array<std::int32_t, 3> request{};
        while (std::cin.read(reinterpret_cast<char*>(request.data()), sizeof(request))) {
            const auto [codec, level, size] = request;
            if ((codec != 8 && codec != 9) || size <= 0 || Size(size) > max_record)
                throw std::runtime_error("unsupported Oodle record parameters");
            input.resize(size);
            if (!std::cin.read(input.data(), size))
                throw std::runtime_error("truncated Oodle record input");
            const auto capacity = bound(codec, size);
            if (capacity < Size(size) || capacity > Size(size) * 2 + 65536)
                throw std::runtime_error("invalid Oodle output bound");
            output.resize(capacity);
            const auto written = compress(
                codec, input.data(), size, output.data(), level, nullptr, nullptr, nullptr, nullptr, 0
            );
            if (!written || written > output.size())
                throw std::runtime_error("Oodle compression failed");
            const std::uint32_t length = written;
            std::cout.write(reinterpret_cast<const char*>(&length), sizeof(length));
            if (!std::cout.write(output.data(), written).flush())
                throw std::runtime_error("cannot write Oodle record");
        }
        if (std::cin.gcount() || !std::cin.eof())
            throw std::runtime_error("truncated Oodle request");
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "oodle7: " << error.what() << '\n';
        return 3;
    }
}
