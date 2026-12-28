// Experimental bridge for the exact Razor image pinned by razor_probe.py.
// Calls decoder routines directly; never starts the Windows executable.
#include "pe_image.hpp"
#include <array>
#include <cerrno>
#include <fcntl.h>
#include <iostream>
#include <sys/stat.h>
#include <sys/resource.h>
#include <condition_variable>
#include <mutex>
#include <chrono>
#include <thread>

#define MS __attribute__((ms_abi))
using U64 = std::uint64_t;
static int last_error;
static const char* input_path;
static int input_fd = -1;
static U64 virtual_position;
static U64 razor_size;
static bool seekable_input;
using Cleanup = void (MS *)();
static std::vector<Cleanup> cleanups;
static int MS register_cleanup(Cleanup cleanup) { cleanups.push_back(cleanup); return 0; }
struct RunCleanups {
    ~RunCleanups() { for (auto it = cleanups.rbegin(); it != cleanups.rend(); ++it) (*it)(); }
};
[[noreturn]] static void failure(const char* message);
struct Semaphore {
    std::mutex mutex;
    std::condition_variable changed;
    int count, maximum;
};
static std::vector<Semaphore*> semaphores;
static void* MS create_semaphore(void*, int initial, int maximum, const char* name) {
    if (name || maximum <= 0 || initial < 0 || initial > maximum)
        failure("unsupported or invalid semaphore");
    auto* semaphore = new Semaphore;
    semaphore->count = initial; semaphore->maximum = maximum;
    semaphores.push_back(semaphore);
    return semaphore;
}
static int MS release_semaphore(Semaphore* semaphore, int count, int* previous) {
    std::lock_guard<std::mutex> lock(semaphore->mutex);
    if (count <= 0 || count > semaphore->maximum - semaphore->count) {
        last_error = 298; return 0;
    }
    if (previous) *previous = semaphore->count;
    semaphore->count += count;
    semaphore->changed.notify_all();
    return 1;
}
static unsigned MS wait_semaphore(Semaphore* semaphore, unsigned timeout) {
    std::unique_lock<std::mutex> lock(semaphore->mutex);
    if (timeout == 0xffffffff) semaphore->changed.wait(lock, [&] { return semaphore->count > 0; });
    else if (!semaphore->changed.wait_for(lock, std::chrono::milliseconds(timeout),
                                         [&] { return semaphore->count > 0; })) return 258;
    --semaphore->count;
    return 0;
}
static int MS close_handle(void* handle) {
    auto found = std::find(semaphores.begin(), semaphores.end(), handle);
    if (found != semaphores.end()) {
        delete *found; semaphores.erase(found); return 1;
    }
    const auto fd = reinterpret_cast<std::intptr_t>(handle);
    if (fd < 0 || fd > INT32_MAX) { last_error = 6; return 0; }
    if (::close(int(fd))) { last_error = errno; return 0; }
    if (fd == input_fd) input_fd = -1;
    return 1;
}

[[noreturn]] static void failure(const char* message) {
    std::fprintf(stderr, "razor bridge: %s\n", message);
    std::exit(2);
}
static void* MS allocate(U64 size) {
    if (size > 512 * 1024 * 1024) failure("allocation exceeds prototype limit");
    void* result = nullptr;
    if (posix_memalign(&result, 64, std::max<U64>(size, 64))) failure("allocation failed");
    std::memset(result, 0, size);
    return result;
}
static void MS deallocate(void* pointer) { std::free(pointer); }
static void* MS zero_allocate(U64 count, U64 size) {
    if (size && count > (512 * 1024 * 1024) / size) failure("calloc exceeds prototype limit");
    void* result = std::calloc(count, size);
    if (!result) failure("calloc failed");
    return result;
}
static void* MS heap_allocate(U64 size) { return zero_allocate(1, size); }
static void* MS copy(void* out, const void* in, U64 size) { return std::memcpy(out, in, size); }
static void* MS move(void* out, const void* in, U64 size) { return std::memmove(out, in, size); }
static void* MS fill(void* out, int value, U64 size) { return std::memset(out, value, size); }
static int MS message(const char* text) { return std::puts(text); }
static void MS guest_exit(int code) { std::exit(code ? code : 2); }
static int MS get_error() { return last_error; }
static void MS sleep_thread(unsigned milliseconds) {
    if (!milliseconds) std::this_thread::yield();
    else std::this_thread::sleep_for(std::chrono::milliseconds(milliseconds));
}
static int MS to_utf16(unsigned codepage, unsigned flags, const char* text, int length,
                       char16_t* output, int capacity) {
    if ((codepage != 0 && codepage != 65001) || flags || length < -1)
        failure("unsupported filename conversion");
    if (length == -1) length = std::strlen(text) + 1;
    for (int i = 0; i < length; ++i)
        if (static_cast<unsigned char>(text[i]) > 127)
            failure("non-ASCII filename in bootstrap stream");
    if (!output || !capacity) return length;
    if (capacity < length) { last_error = 122; return 0; }
    for (int i = 0; i < length; ++i) output[i] = text[i];
    return length;
}
static std::uint32_t MS seek(U64 fd, std::int32_t low, std::int32_t* high, int origin) {
    const std::int64_t offset = high ? (std::int64_t(*high) * (1LL << 32) + std::uint32_t(low)) : low;
    if (int(fd) == input_fd && !seekable_input) {
        // STDIO replays reads sequentially; seeks update a separate cursor.
        if (origin == 0) virtual_position = offset;
        else if (origin == 1) virtual_position += offset;
        else if (origin == 2) virtual_position = razor_size + offset;
        else failure("invalid seek origin");
        last_error = 0;
        return std::uint32_t(virtual_position);
    }
    const auto result = ::lseek(int(fd), offset, origin);
    last_error = result < 0 ? errno : 0;
    if (high && result >= 0) *high = std::uint64_t(result) >> 32;
    return result < 0 ? 0xffffffff : std::uint32_t(result);
}
static int MS read_file(U64 fd, void* data, std::uint32_t size, std::uint32_t* actual, void*) {
    ssize_t result;
    do { result = ::read(int(fd), data, size); } while (result < 0 && errno == EINTR);
    *actual = result < 0 ? 0 : std::uint32_t(result);
    last_error = result < 0 ? errno : 0;
    return result >= 0;
}
static int MS write_file(U64 fd, const void* data, std::uint32_t size, std::uint32_t* actual, void*) {
    ssize_t result;
    do { result = ::write(int(fd), data, size); } while (result < 0 && errno == EINTR);
    *actual = result < 0 ? 0 : std::uint32_t(result);
    last_error = result < 0 ? errno : 0;
    return result >= 0;
}
static int MS open_stream(U64* stream, const void*, int mode, char) {
    int fd = -1;
    if (mode == 0) input_fd = fd = ::open(input_path, O_RDONLY);
    else if (mode == 3) {
        FILE* temporary = std::tmpfile();
        if (temporary) { fd = ::dup(fileno(temporary)); std::fclose(temporary); }
    } else failure("unexpected file creation requested");
    stream[0] = 0; stream[1] = fd; stream[2] = 0;
    return fd >= 0;
}
using Compare = int (MS *)(const void*, const void*);
static void MS sort(void* base, U64 count, U64 size, Compare compare) {
    // The actual comparator must be called with the guest ABI, not libc's ABI.
    static thread_local Compare comparator;
    comparator = compare;
    std::qsort(base, count, size, [](const void* a, const void* b) { return comparator(a, b); });
}
static void* resolve(const std::string& dll, const std::string& symbol) {
    (void)dll;
#define IMPORT(name, callback) if (symbol == name) return reinterpret_cast<void*>(&callback)
    IMPORT("memcpy", copy); IMPORT("memmove", move); IMPORT("memset", fill);
    IMPORT("puts", message); IMPORT("exit", guest_exit); IMPORT("qsort", sort);
    IMPORT("calloc", zero_allocate); IMPORT("free", deallocate);
    IMPORT("malloc", heap_allocate);
    IMPORT("CloseHandle", close_handle);
    IMPORT("Sleep", sleep_thread);
    IMPORT("ReadFile", read_file); IMPORT("WriteFile", write_file);
    IMPORT("SetFilePointer", seek); IMPORT("GetLastError", get_error);
    IMPORT("CreateSemaphoreA", create_semaphore);
    IMPORT("ReleaseSemaphore", release_semaphore);
    IMPORT("WaitForSingleObject", wait_semaphore);
    IMPORT("MultiByteToWideChar", to_utf16);
#undef IMPORT
    return nullptr;
}

int main(int argc, char** argv) {
    seekable_input = argc == 6 && std::strcmp(argv[5], "--rzwb") == 0;
    if (argc != 5 && !seekable_input) {
        std::fprintf(stderr, "usage: razor IMAGE INPUT SIZE OUTPUT [--rzwb]\n");
        return 2;
    }
    try {
        input_path = argv[2];
        razor_size = std::stoull(argv[3]);
        if (seekable_input) {
            struct stat input_stat{};
            if (!razor_size || razor_size > (256u << 20) ||
                ::stat(input_path, &input_stat) || !S_ISREG(input_stat.st_mode) ||
                static_cast<U64>(input_stat.st_size) != razor_size)
                failure("invalid rzwb input size");
            constexpr rlim_t address_space = 1u << 30;
            const struct rlimit memory_limit{address_space, address_space};
            if (::setrlimit(RLIMIT_AS, &memory_limit)) failure("cannot set memory limit");
        }
        PeImage image(argv[1], resolve);
        RunCleanups cleanup;
        image.hook(0x1b8f0, reinterpret_cast<void*>(&allocate));
        image.hook(0x1daa0, reinterpret_cast<void*>(&allocate));
        image.hook(0x1b3c0, reinterpret_cast<void*>(&deallocate));
        image.hook(0x17780, reinterpret_cast<void*>(&open_stream));
        image.hook(0x26e20, reinterpret_cast<void*>(&register_cleanup));
        // Initialize the codec's probability models, without CRT/EXE startup.
        reinterpret_cast<void (MS *)()>(image.address(0x28760))();
        alignas(64) std::array<std::uint8_t, 0x5000> archive{};
        auto open = reinterpret_cast<U64 (MS *)(void*, unsigned, const void*, char)>(image.address(0x1ee30));
        if (!open(archive.data() + 0x30, 0, nullptr, 1)) failure("cannot open Razor stream");
        std::fprintf(stderr, "Razor stream opened\n");
        // Read the header through the original decoder, with its original CRC checks.
        auto header = reinterpret_cast<void (MS *)(void*)>(image.address(0x1d550));
        header(archive.data());
        std::uint32_t window, files;
        std::memcpy(&window, archive.data() + 0x4100, 4);
        std::memcpy(&files, archive.data() + 0x40c0, 4);
        std::fprintf(stderr, "Razor header: window=%u files=%u\n", window, files);
        if (files != (seekable_input ? 2u : 1u) || window > 512 * 1024 * 1024)
            failure("unsupported bootstrap header");
        auto file_at = reinterpret_cast<unsigned char* (MS *)(void*, unsigned)>(image.address(0x1bae0));
        auto* file = file_at(archive.data() + 0xa0, seekable_input ? 1 : 0);
        if (seekable_input) {
            auto* directory = file_at(archive.data() + 0xa0, 0);
            std::uint32_t directory_flags, file_flags;
            U64 directory_size;
            std::memcpy(&directory_flags, directory + 0x220, 4);
            std::memcpy(&directory_size, directory + 0x208, 8);
            std::memcpy(&file_flags, file + 0x220, 4);
            if (!(directory_flags & 0x10) || directory_size || (file_flags & 0x10))
                failure("unsupported rzwb directory/file layout");
        }
        U64 size;
        std::uint32_t expected_crc;
        std::memcpy(&size, file + 0x208, 8);
        std::memcpy(&expected_crc, file + 0x218, 4);
        if (!size || size > 512 * 1024 * 1024) failure("unsupported bootstrap output size");
        auto initialize = reinterpret_cast<void (MS *)(void*, int, void*, unsigned, unsigned)>(image.address(0xebf0));
        initialize(archive.data(), 0, archive.data() + 0x30, window, 0);
        auto decode = reinterpret_cast<void (MS *)(void*, void*, unsigned)>(image.address(0x1570));
        FILE* output = std::fopen(argv[4], "wbx");
        if (!output) failure("cannot create output (existing files are refused)");
        std::array<unsigned char, 65536> buffer;
        std::uint32_t crc = ~0u;
        for (U64 remaining = size; remaining;) {
            const unsigned count = std::min<U64>(remaining, buffer.size());
            decode(archive.data(), buffer.data(), count);
            for (unsigned i = 0; i < count; ++i) {
                crc ^= buffer[i];
                for (unsigned bit = 0; bit < 8; ++bit)
                    crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
            }
            if (std::fwrite(buffer.data(), 1, count, output) != count) failure("output write failed");
            remaining -= count;
        }
        if (std::fclose(output)) failure("output close failed");
        if (~crc != expected_crc) failure("decoded file CRC mismatch");
        std::fprintf(stderr, "Razor payload decoded: %llu bytes, CRC32 %08x verified\n",
                     static_cast<unsigned long long>(size), expected_crc);
        return 0;
    } catch (const std::exception& error) { std::fprintf(stderr, "%s\n", error.what()); return 2; }
}
