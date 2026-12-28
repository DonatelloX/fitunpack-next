// Pinned-code prototype: no DLL entry/TLS callbacks, no sandbox. Caller pins SHA.
#include "pe_image.hpp"
#include <array>
#include <cerrno>
#include <condition_variable>
#include <mutex>
#include <thread>
#include <unordered_map>

#define MS __attribute__((ms_abi))
using Size = std::size_t;

static void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

static void* MS crt_malloc(Size n) { return std::malloc(n); }
static void* MS crt_calloc(Size n, Size size) { return std::calloc(n, size); }
static void* MS crt_realloc(void* p, Size n) { return std::realloc(p, n); }
static void MS crt_free(void* p) { std::free(p); }
static void* MS crt_memcpy(void* d, const void* s, Size n) { return std::memcpy(d, s, n); }
static void* MS crt_memmove(void* d, const void* s, Size n) { return std::memmove(d, s, n); }
static void* MS crt_memset(void* d, int c, Size n) { return std::memset(d, c, n); }
static int MS crt_memcmp(const void* a, const void* b, Size n) { return std::memcmp(a, b, n); }

// Only the synchronization calls reached by the pinned x7 compression core.
static std::mutex sync_mutex;
static std::unordered_map<void*, std::recursive_mutex> mutexes;
static std::unordered_map<void*, std::condition_variable_any> conditions;
static void MS init_mutex(void* key) {
    std::lock_guard<std::mutex> lock(sync_mutex);
    check(mutexes.try_emplace(key).second, "duplicate critical section");
}
static std::recursive_mutex& mutex_for(void* key) {
    std::lock_guard<std::mutex> lock(sync_mutex);
    return mutexes.at(key);
}
static void MS drop_mutex(void* key) {
    std::lock_guard<std::mutex> lock(sync_mutex);
    check(mutexes.erase(key) == 1, "unknown critical section");
}
static void MS enter_mutex(void* key) { mutex_for(key).lock(); }
static void MS leave_mutex(void* key) { mutex_for(key).unlock(); }
static void MS init_condition(void* key) {
    std::lock_guard<std::mutex> lock(sync_mutex);
    conditions.try_emplace(key);
}
static std::condition_variable_any& condition_for(void* key) {
    std::lock_guard<std::mutex> lock(sync_mutex);
    return conditions.at(key);
}
static int MS wait_condition(void* condition, void* mutex, unsigned timeout) {
    check(timeout == 0xffffffffu, "unsupported condition wait timeout");
    condition_for(condition).wait(mutex_for(mutex));
    return 1;
}
static void MS wake_one(void* key) { condition_for(key).notify_one(); }
static void MS wake_all(void* key) { condition_for(key).notify_all(); }
static void* MS begin_thread(void* security, unsigned stack, unsigned (MS *entry)(void*),
                            void* arg, unsigned flags, unsigned* id) {
    check(!security && !stack && !flags && !id, "unsupported thread creation options");
    return new std::thread([=] { entry(arg); });
}
static unsigned MS wait_thread(void* thread, unsigned timeout) {
    check(thread && timeout == 0xffffffffu, "unsupported thread wait");
    static_cast<std::thread*>(thread)->join();
    return 0;
}
static int MS close_thread(void* thread) {
    check(thread && !static_cast<std::thread*>(thread)->joinable(), "thread closed before join");
    delete static_cast<std::thread*>(thread);
    return 1;
}

static void* resolve(const std::string& dll, const std::string& name) {
    if (dll == "KERNEL32.dll") {
#define WIN(n, f) if (name == #n) return reinterpret_cast<void*>(&f)
        WIN(InitializeCriticalSection, init_mutex); WIN(DeleteCriticalSection, drop_mutex);
        WIN(EnterCriticalSection, enter_mutex); WIN(LeaveCriticalSection, leave_mutex);
        WIN(InitializeConditionVariable, init_condition); WIN(SleepConditionVariableCS, wait_condition);
        WIN(WakeConditionVariable, wake_one); WIN(WakeAllConditionVariable, wake_all);
        WIN(WaitForSingleObject, wait_thread); WIN(CloseHandle, close_thread);
#undef WIN
    }
    if (dll != "msvcrt.dll" && dll != "MSVCRT.dll") return nullptr;
    if (name == "_beginthreadex") return reinterpret_cast<void*>(&begin_thread);
#define CRT(n) if (name == #n) return reinterpret_cast<void*>(&crt_##n)
    CRT(malloc); CRT(calloc); CRT(realloc); CRT(free);
    CRT(memcpy); CRT(memmove); CRT(memset); CRT(memcmp);
#undef CRT
    return nullptr;
}

// Read only mapped PE metadata; every table/name/function RVA is range checked.
class Exports {
    PeImage& image;
    Size image_size, directory, directory_size, functions, names, ordinals;
    std::uint32_t function_count, name_count;

    void bounds(Size at, Size n) const {
        check(at <= image_size && n <= image_size - at, "export RVA out of bounds");
    }
    std::uint64_t word(Size at, Size n) const {
        bounds(at, n);
        std::uint64_t value = 0;
        std::memcpy(&value, image.address(at), n);
        return value;
    }
    std::string string(Size at) const {
        bounds(at, 1);
        const auto* start = static_cast<const char*>(image.address(at));
        const auto* end = static_cast<const char*>(std::memchr(start, 0, image_size - at));
        check(end != nullptr, "unterminated export name");
        return std::string(start, end);
    }
public:
    explicit Exports(PeImage& mapped) : image(mapped) {
        // PeImage already validated these fields; its address API bootstraps size.
        std::uint32_t pe;
        mapped.address(0x3f);
        std::memcpy(&pe, mapped.address(0x3c), 4);
        const Size opt = Size(pe) + 24;
        mapped.address(opt + 59);
        std::uint32_t size;
        std::memcpy(&size, mapped.address(opt + 56), 4);
        image_size = size;
        check(word(opt + 108, 4) >= 1, "missing export directory");
        directory = word(opt + 112, 4);
        directory_size = word(opt + 116, 4);
        check(directory != 0 && directory_size >= 40, "missing/truncated exports");
        bounds(directory, directory_size);
        function_count = word(directory + 20, 4);
        name_count = word(directory + 24, 4);
        functions = word(directory + 28, 4);
        names = word(directory + 32, 4);
        ordinals = word(directory + 36, 4);
        bounds(functions, Size(function_count) * 4);
        bounds(names, Size(name_count) * 4);
        bounds(ordinals, Size(name_count) * 2);
    }
    void* find(const std::string& wanted, bool required = true) const {
        for (Size i = 0; i < name_count; ++i) {
            if (string(word(names + i * 4, 4)) != wanted) continue;
            const auto ordinal = word(ordinals + i * 2, 2);
            check(ordinal < function_count, "bad export ordinal");
            const auto rva = word(functions + ordinal * 4, 4);
            check(rva && !(rva >= directory && rva - directory < directory_size),
                  "null or forwarded export unsupported");
            bounds(rva, 1);
            return image.address(rva);
        }
        if (required) throw std::runtime_error("missing export: " + wanted);
        return nullptr;
    }
};

static bool read_exact(void* buffer, Size size) {
    auto* p = static_cast<unsigned char*>(buffer);
    Size done = 0;
    while (done != size) {
        const auto n = ::read(STDIN_FILENO, p + done, size - done);
        if (n < 0 && errno == EINTR) continue;
        if (!n && !done) return false;
        check(n > 0, "short request or stdin read failure");
        done += n;
    }
    return true;
}

static void write_exact(const void* buffer, Size size) {
    const auto* p = static_cast<const unsigned char*>(buffer);
    for (Size done = 0; done != size;) {
        const auto n = ::write(STDOUT_FILENO, p + done, size - done);
        if (n < 0 && errno == EINTR) continue;
        check(n > 0, "stdout write failure");
        done += n;
    }
}

#include <zstd.h>

struct Buffer { void* data; Size size, pos; };
static_assert(sizeof(Buffer) == 24);

// x7 v01 uses one pledged-size streaming frame per file, not per read.
static void folder_frames(const char* path, unsigned level, Size chunk) {
    check(level >= 1 && level <= 22 && chunk && chunk <= (64u << 20), "invalid folder settings");
    PeImage image(path, resolve);
    auto create = reinterpret_cast<void* (MS *)()>(image.address(0xde80));
    auto release = reinterpret_cast<Size (MS *)(void*)>(image.address(0xe140));
    auto set = reinterpret_cast<Size (MS *)(void*, int, int)>(image.address(0xea90));
    auto pledge = reinterpret_cast<Size (MS *)(void*, std::uint64_t)>(image.address(0xef80));
    auto compress = reinterpret_cast<Size (MS *)(void*, Buffer*, Buffer*, int)>(image.address(0x198d0));
    auto is_error = reinterpret_cast<unsigned (MS *)(Size)>(image.address(0x5410));
    std::vector<unsigned char> in(chunk), out(131591);
    std::uint64_t size;
    while (read_exact(&size, sizeof(size))) {
        void* ctx = create();
        check(ctx != nullptr, "cannot allocate folder compressor");
        struct Owner {
            void* ctx;
            decltype(release) free;
            ~Owner() { free(ctx); }
        } owner{ctx, release};
        check(!is_error(set(ctx, 100, level)) && !is_error(set(ctx, 400, 1)) &&
              !is_error(set(ctx, 402, 6)) && !is_error(pledge(ctx, size)), "folder setup failed");
        auto feed = [&](Buffer& input, int mode) {
            Size pending;
            do {
                Buffer output{out.data(), out.size(), 0};
                const auto before = input.pos;
                pending = compress(ctx, &output, &input, mode);
                check(!is_error(pending) && output.pos <= out.size(), "folder compression failed");
                (void)before;
                write_exact(out.data(), output.pos);
            } while (input.pos < input.size || (mode == 2 && pending));
        };
        while (size) {
            const Size n = std::min<std::uint64_t>(size, chunk);
            check(read_exact(in.data(), n), "missing folder file payload");
            Buffer input{in.data(), n, 0};
            feed(input, 0);
            size -= n;
        }
        Buffer input{nullptr, 0, 0};
        feed(input, 2);
    }
}

int main(int argc, char** argv) {
    try {
        if (argc == 5 && std::string(argv[1]) == "--folder") {
            folder_frames(argv[2], std::stoul(argv[3]), std::stoull(argv[4]));
            return 0;
        }
        check(argc == 2, "usage: zstd_bridge LIBZSTD_DLL < requests > compressed_bytes");
        PeImage image(argv[1], resolve);
        Exports exports(image);
        using Create = void* (MS *)();
        using Free = Size (MS *)(void*);
        using Set = Size (MS *)(void*, int, int);
        using Compress = Size (MS *)(void*, void*, Size, const void*, Size);
        using Generic = Size (MS *)(void*, Buffer*, Buffer*, int);
        using IsError = unsigned (MS *)(Size);
        using ErrorName = const char* (MS *)(Size);
        const auto create = reinterpret_cast<Create>(exports.find("ZSTD_createCCtx"));
        const auto release = reinterpret_cast<Free>(exports.find("ZSTD_freeCCtx"));
        const auto set = reinterpret_cast<Set>(exports.find("ZSTD_CCtx_setParameter"));
        const auto compress = reinterpret_cast<Compress>(exports.find("ZSTD_compress2", false));
        const auto generic = reinterpret_cast<Generic>(exports.find("ZSTD_compress_generic", false));
        const auto is_error = reinterpret_cast<IsError>(exports.find("ZSTD_isError"));
        const auto error_name = reinterpret_cast<ErrorName>(exports.find("ZSTD_getErrorName"));
        check(compress || generic, "neither exact advanced compression export available");
        auto checked_result = [&](Size result) {
            if (is_error(result)) throw std::runtime_error(std::string("zstd: ") + error_name(result));
        };
        void* context = create();
        check(context != nullptr, "ZSTD_createCCtx failed");
        // Context lifetime ends before the mapped DLL. Free on protocol/errors too.
        struct Context {
            void* value;
            Free release;
            ~Context() { release(value); }
        } owner{context, release};
        std::fprintf(stderr, "zstd_bridge: ready, %s, base mapping only; no DLL startup\n",
                     compress ? "ZSTD_compress2" : "ZSTD_compress_generic");
        std::array<std::uint32_t, 3> request{};
        std::vector<unsigned char> input, output;
        while (read_exact(request.data(), sizeof(request))) {
            const auto old_size = request[0], new_size = request[1], option = request[2];
            check(new_size && old_size <= new_size && new_size <= 128u * 1024 * 1024,
                  "invalid request sizes (limit 128 MiB)");
            check((option & ~0x80003ff8u) == 0, "unsupported variant/streaming/reserved option bits");
            const bool patched = option >> 31;
            check(old_size || !patched, "correction requires an expected output size");
            int level = (option >> 3) & 31;
            if (option & 256) level = -level;
            input.resize(new_size);
            output.resize(old_size ? new_size : ZSTD_compressBound(new_size));
            check(read_exact(input.data(), input.size()), "missing request payload");
            std::vector<unsigned char> patch;
            if (patched) {
                std::uint32_t length;
                check(read_exact(&length, sizeof(length)) && length && length <= 64u * 1024 * 1024,
                      "invalid correction frame length");
                patch.resize(length);
                check(read_exact(patch.data(), length), "truncated correction frame");
            }
            checked_result(set(context, 100, level));
            checked_result(set(context, 101, (option >> 9) & 31));
            Size produced;
            if (compress) {
                produced = compress(context, output.data(), output.size(), input.data(), input.size());
                checked_result(produced);
            } else {
                Buffer out{output.data(), output.size(), 0};
                Buffer in{input.data(), input.size(), 0};
                const auto remaining = generic(context, &out, &in, 2);
                checked_result(remaining);
                check(remaining == 0 && in.pos == in.size && out.pos <= out.size,
                      "incomplete generic compression");
                produced = out.pos;
            }
            if (patched) {
                check(ZSTD_findFrameCompressedSize(patch.data(), patch.size()) == patch.size(),
                      "invalid correction frame");
                auto* decoder = ZSTD_createDCtx();
                check(decoder != nullptr, "cannot allocate correction decoder");
                std::vector<unsigned char> corrected(old_size);
                const auto size = ZSTD_decompress_usingDict(decoder, corrected.data(), corrected.size(),
                    patch.data(), patch.size(), output.data(), produced);
                ZSTD_freeDCtx(decoder);
                check(size == old_size, "correction failed or returned unexpected size");
                write_exact(corrected.data(), size);
                continue;
            }
            if (!old_size) {
                const auto length = static_cast<std::uint32_t>(produced);
                write_exact(&length, sizeof(length));
            } else if (produced != old_size) {
                throw std::runtime_error("size mismatch: expected " + std::to_string(old_size) +
                                         ", produced " + std::to_string(produced));
            }
            write_exact(output.data(), produced);
        }
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "zstd_bridge: %s\n", e.what());
        return 2;
    }
}
