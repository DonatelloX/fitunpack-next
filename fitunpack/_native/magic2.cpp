// Pinned-image research prototype: RWX guest code is not sandboxed.
// No EXE startup, CLS IPC, Wine, or Windows CRT initialization is performed.
#include "pe_image.hpp"
#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <condition_variable>
#include <csignal>
#include <fcntl.h>
#include <memory>
#include <mutex>
#include <thread>
#include <unordered_map>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <asm/prctl.h>
#include <pthread.h>

#define MS __attribute__((ms_abi))
using U64 = std::uint64_t;
static U64 output_limit = 64ULL << 20;
static constexpr U64 memory_limit = 2ULL << 30;
static int input_fd = -1, output_fd = -1;
static std::atomic<U64> input_position{0}, input_remaining{0}, output_count{0};
static thread_local unsigned last_error;
static int window_fd = -1;
static U64 window_position;
static std::string window_path;
static void remove_window() { if (window_fd >= 0) ::unlink(window_path.c_str()); }
[[noreturn]] static void fail(const char* reason) {
    std::fprintf(stderr, "magic2: %s (read-position=%llu remaining=%llu output=%llu)\n", reason,
        (unsigned long long)input_position, (unsigned long long)input_remaining,
        (unsigned long long)output_count);
    std::fflush(stderr); remove_window(); std::_Exit(2);
}
static void guest_thread_environment() {
    // The pinned CRT's stack probe reads NT_TIB.StackLimit through GS:0x10.
    alignas(64) static thread_local std::array<unsigned char, 4096> tib{};
    pthread_attr_t attr;
    void* stack = nullptr; std::size_t size = 0;
    if (pthread_getattr_np(pthread_self(), &attr)) fail("cannot inspect native thread stack");
    const int error = pthread_attr_getstack(&attr, &stack, &size);
    pthread_attr_destroy(&attr);
    if (error) fail("cannot obtain native stack bounds");
    void* top = static_cast<char*>(stack) + size;
    void* self = tib.data();
    std::memcpy(tib.data() + 8, &top, 8);
    std::memcpy(tib.data() + 16, &stack, 8);
    std::memcpy(tib.data() + 48, &self, 8);
    if (::syscall(SYS_arch_prctl, ARCH_SET_GS, tib.data())) fail("cannot set guest GS record");
}
static std::mutex io_mutex;
// Large streams make the decoder page its window to a temporary file through the
// C runtime of the EXE. That runtime was never started, so these replace its
// five file functions. The one "stream" is the file next to the output.
static int MS window_open(void** stream, const char*, const char*) {
    std::lock_guard<std::mutex> lock(io_mutex);
    if (!stream || window_fd >= 0) fail("unsupported temporary file request");
    ::unlink(window_path.c_str());
    window_fd = ::open(window_path.c_str(), O_RDWR | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (window_fd < 0) fail("cannot create the temporary window file");
    *stream = &window_fd;
    return 0;
}
static int MS window_seek(void* stream, long long offset, int origin) {
    std::lock_guard<std::mutex> lock(io_mutex);
    if (stream != &window_fd || offset < 0 || origin != 0) fail("unsupported temporary file seek");
    window_position = offset;
    return 0;
}
static std::size_t window_transfer(void* buffer, std::size_t size, std::size_t count, void* stream, bool write) {
    std::lock_guard<std::mutex> lock(io_mutex);
    if (stream != &window_fd || !size || count > memory_limit / size) fail("unsupported temporary file transfer");
    const std::size_t total = size * count;
    std::size_t done = 0, chunk = 1 << 20;
    unsigned refused = 0;
    while (done < total) {
        auto* at = static_cast<char*>(buffer) + done;
        const auto part = std::min(chunk, total - done);
        const auto n = write ? ::pwrite(window_fd, at, part, window_position)
                             : ::pread(window_fd, at, part, window_position);
        if (n < 0 && errno == EINTR) continue;
        // Writes to Windows drives from WSL2 can lack memory for large requests.
        if (n < 0 && errno == ENOMEM && ++refused < 20) { chunk = 16 << 10; ::usleep(100000); continue; }
        if (n < 0 || (write && !n)) fail("temporary window file transfer failed");
        if (!n) break;
        done += n; window_position += n;
    }
    return done / size;
}
static std::size_t MS window_read(void* buffer, std::size_t size, std::size_t count, void* stream) {
    return window_transfer(buffer, size, count, stream, false);
}
static std::size_t MS window_write(const void* buffer, std::size_t size, std::size_t count, void* stream) {
    return window_transfer(const_cast<void*>(buffer), size, count, stream, true);
}
static int MS window_flush(void* stream) {
    if (stream != &window_fd) fail("unsupported temporary file flush");
    return 0;
}
// The decoder deletes its temporary file by name. Only the window file exists.
static int MS delete_file(const char*) { return 1; }
// mov rax, target; jmp rax
static void redirect(void* function, const void* target) {
    unsigned char code[12] = {0x48, 0xb8, 0, 0, 0, 0, 0, 0, 0, 0, 0xff, 0xe0};
    std::memcpy(code + 2, &target, 8);
    std::memcpy(function, code, sizeof(code));
}
static int MS read_file(void* handle, void* buffer, unsigned count, unsigned* actual, void* overlap) {
    std::lock_guard<std::mutex> lock(io_mutex);
    if (overlap || std::intptr_t(handle) != input_fd || !actual) fail("unsupported ReadFile");
    *actual = 0;
    count = std::min<U64>(count, input_remaining);
    while (*actual < count) {
        auto n = ::pread(input_fd, static_cast<char*>(buffer) + *actual, count - *actual, input_position);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) { last_error = 30; return 0; }
        if (!n) break;
        input_position += n; input_remaining -= n; *actual += n;
    }
    std::fprintf(stderr, "ReadFile requested/completed=%u/%u\n", count, *actual);
    return 1;
}
static int MS write_file(void* handle, const void* buffer, unsigned count, unsigned* actual, void* overlap) {
    std::lock_guard<std::mutex> lock(io_mutex);
    if (overlap || std::intptr_t(handle) != output_fd || !actual) fail("unsupported WriteFile");
    *actual = 0;
    const auto allowed = std::min<U64>(count, output_limit - output_count);
    while (*actual < allowed) {
        auto n = ::write(output_fd, static_cast<const char*>(buffer) + *actual, allowed - *actual);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) fail("output write failed");
        *actual += n; output_count += n;
    }
    std::fprintf(stderr, "decoded output=%llu\n", (unsigned long long)output_count);
    if (allowed < count || output_count == output_limit) fail("output cap reached; partial output only");
    return 1;
}
struct Allocation { std::size_t size; bool virtual_memory; };
static std::mutex allocation_mutex;
static std::unordered_map<void*, Allocation> allocations;
static U64 allocated;
static void* allocate(std::size_t size, bool zero, bool virtual_memory) {
    std::lock_guard<std::mutex> lock(allocation_mutex);
    size = std::max<std::size_t>(size, 1);
    if (virtual_memory) {
        if (size > memory_limit) fail("virtual allocation exceeds budget");
        size = (size + 4095) & ~std::size_t(4095);
    }
    if (size > memory_limit - allocated) fail("2 GiB aggregate allocation cap reached");
    if (size >= (1 << 20)) std::fprintf(stderr, "allocate %zu bytes; aggregate=%llu\n", size,
        (unsigned long long)(allocated + size));
    void* p = virtual_memory ? ::mmap(nullptr, size, PROT_READ | PROT_WRITE,
        MAP_PRIVATE | MAP_ANONYMOUS, -1, 0) : (zero ? std::calloc(1, size) : std::malloc(size));
    if (!p || p == MAP_FAILED) fail("allocation failed");
    allocations.emplace(p, Allocation{size, virtual_memory}); allocated += size;
    return p;
}
static int release(void* p, bool virtual_memory, void* caller) {
    std::lock_guard<std::mutex> lock(allocation_mutex);
    auto it = allocations.find(p);
    const char* reason = !p ? "null-address" : it == allocations.end() ?
        "untracked-or-already-freed" : it->second.virtual_memory != virtual_memory ?
        "allocation-family-mismatch" : nullptr;
    if (reason) {
        last_error = 487; // ERROR_INVALID_ADDRESS; bridge rejects without freeing anything.
        std::fprintf(stderr, "magic2: %s failed: %s pointer=%p expected=%s tracked=%s caller=%p error=%u\n",
            virtual_memory ? "VirtualFree" : "HeapFree", reason, p,
            virtual_memory ? "VM" : "heap", it == allocations.end() ? "none" :
            it->second.virtual_memory ? "VM" : "heap", caller, last_error);
        return 0;
    }
    if (virtual_memory && ::munmap(p, it->second.size)) {
        const int host_error = errno;
        last_error = 487;
        std::fprintf(stderr, "magic2: VirtualFree failed: munmap pointer=%p size=%zu caller=%p errno=%d error=%u\n",
            p, it->second.size, caller, host_error, last_error);
        return 0;
    }
    if (!virtual_memory) std::free(p);
    allocated -= it->second.size;
    allocations.erase(it);
    return 1;
}
static void* MS process_heap() { return reinterpret_cast<void*>(1); }
static void* MS heap_alloc(void* heap, unsigned flags, std::size_t size) {
    if (heap != process_heap() || (flags & ~8u)) fail("unsupported HeapAlloc flags/heap");
    return allocate(size, flags & 8, false);
}
static int MS heap_free(void* heap, unsigned flags, void* p) {
    if (heap != process_heap() || flags) {
        last_error = heap != process_heap() ? 6 : 87;
        std::fprintf(stderr, "magic2: HeapFree failed: invalid heap/flags heap=%p flags=%#x pointer=%p caller=%p error=%u\n",
            heap, flags, p, __builtin_return_address(0), last_error);
        return 0;
    }
    // HeapFree explicitly permits NULL, unlike VirtualFree(MEM_RELEASE).
    return p ? release(p, false, __builtin_return_address(0)) : 1;
}
static std::size_t MS heap_size(void* heap, unsigned flags, void* p) {
    std::lock_guard<std::mutex> lock(allocation_mutex);
    auto it = allocations.find(p);
    if (heap != process_heap() || flags || it == allocations.end() || it->second.virtual_memory)
        fail("unsupported HeapSize");
    return it->second.size;
}
static void* MS heap_realloc(void* heap, unsigned flags, void* p, std::size_t size) {
    const auto old = heap_size(heap, 0, p);
    if (flags & ~8u) fail("unsupported HeapReAlloc flags");
    void* result = heap_alloc(heap, flags, size);
    std::memcpy(result, p, std::min(old, size)); heap_free(heap, 0, p); return result;
}
static void* MS virtual_alloc(void* address, std::size_t size, unsigned type, unsigned protection) {
    if (address || !size || type != 0x3000 || protection != 4) fail("unsupported VirtualAlloc");
    return allocate(size, true, true);
}
static int MS virtual_free(void* p, std::size_t size, unsigned type) {
    if (size || type != 0x8000) {
        last_error = type == 0x4000 ? 50 : 87; // Decommit is not implemented.
        std::fprintf(stderr, "magic2: VirtualFree failed: unsupported size/type pointer=%p size=%zu type=%#x caller=%p error=%u\n",
            p, size, type, __builtin_return_address(0), last_error);
        return 0;
    }
    return release(p, true, __builtin_return_address(0));
}
// Keep synchronization state outside Windows-layout structures.
static std::mutex critical_mutex;
static std::unordered_map<void*, std::unique_ptr<std::recursive_mutex>> criticals;
static void MS initialize_critical(void* key) {
    std::lock_guard<std::mutex> lock(critical_mutex);
    if (!criticals.emplace(key, std::make_unique<std::recursive_mutex>()).second) fail("critical section initialized twice");
}
static std::recursive_mutex& critical(void* key) {
    std::lock_guard<std::mutex> lock(critical_mutex);
    auto it = criticals.find(key);
    if (it == criticals.end()) fail("uninitialized critical section");
    return *it->second;
}
static void MS enter_critical(void* key) { critical(key).lock(); }
static void MS leave_critical(void* key) { critical(key).unlock(); }
static void MS delete_critical(void* key) {
    std::lock_guard<std::mutex> lock(critical_mutex);
    if (!criticals.erase(key)) fail("invalid critical section delete");
}
struct Object {
    bool thread = false, manual = false, signaled = false;
};
static std::mutex state_mutex;
static std::condition_variable state_changed;
static std::mutex objects_mutex;
static std::unordered_map<void*, std::shared_ptr<Object>> objects;
static void* add_object(std::shared_ptr<Object> object) {
    std::lock_guard<std::mutex> lock(objects_mutex);
    void* key = object.get(); objects.emplace(key, std::move(object)); return key;
}
static std::shared_ptr<Object> object(void* key) {
    std::lock_guard<std::mutex> lock(objects_mutex);
    auto it = objects.find(key);
    if (it == objects.end()) fail("invalid synchronization handle");
    return it->second;
}
static void* MS create_event(void* security, int manual, int initial, const char* name) {
    if (security || name) fail("named/security events unsupported");
    auto p = std::make_shared<Object>(); p->manual = manual; p->signaled = initial; return add_object(p);
}
static int MS set_event(void* handle) {
    auto p = object(handle); std::lock_guard<std::mutex> lock(state_mutex);
    if (p->thread) fail("SetEvent on thread");
    p->signaled = true;
    state_changed.notify_all();
    return 1;
}
static unsigned MS wait_single(void* handle, unsigned timeout) {
    auto p = object(handle); std::unique_lock<std::mutex> lock(state_mutex);
    if (timeout == 0xffffffff) state_changed.wait(lock, [&] { return p->signaled; });
    else if (!state_changed.wait_for(lock, std::chrono::milliseconds(timeout), [&] { return p->signaled; })) return 258;
    if (!p->thread && !p->manual) p->signaled = false;
    return 0;
}
static unsigned MS wait_multiple(unsigned count, void* const* handles, int all, unsigned timeout) {
    if (!count || count > 64) fail("unsupported wait handle count");
    std::vector<std::shared_ptr<Object>> items;
    for (unsigned i = 0; i < count; ++i) {
        for (unsigned j = 0; j < i; ++j) if (handles[i] == handles[j]) fail("duplicate wait handle");
        items.push_back(object(handles[i]));
    }
    auto ready = [&] {
        return all ? std::all_of(items.begin(), items.end(), [](auto& p) { return p->signaled; })
                   : std::any_of(items.begin(), items.end(), [](auto& p) { return p->signaled; });
    };
    std::unique_lock<std::mutex> lock(state_mutex);
    if (timeout == 0xffffffff) state_changed.wait(lock, ready);
    else if (!state_changed.wait_for(lock, std::chrono::milliseconds(timeout), ready)) return 258;
    for (unsigned i = 0; i < count; ++i) if (items[i]->signaled) {
        if (!items[i]->thread && !items[i]->manual) items[i]->signaled = false;
        if (!all) return i;
    }
    return 0;
}
using ThreadEntry = unsigned (MS *)(void*);
static void* MS create_thread(void* security, std::size_t stack, ThreadEntry entry, void* argument,
                              unsigned flags, unsigned* id) {
    if (security || stack || flags || !entry) fail("unsupported CreateThread options");
    auto p = std::make_shared<Object>(); p->thread = true;
    void* key = add_object(p);
    static std::atomic<unsigned> next{1}; if (id) *id = next++;
    std::thread([p, entry, argument] {
        guest_thread_environment();
        entry(argument);
        std::lock_guard<std::mutex> lock(state_mutex); p->signaled = true; state_changed.notify_all();
    }).detach();
    return key;
}
static int MS close_handle(void* key) {
    std::lock_guard<std::mutex> lock(objects_mutex);
    if (!objects.erase(key)) fail("unsupported CloseHandle");
    return 1;
}
static int MS set_priority(void*, int) { last_error = 50; return 0; } // Explicitly unsupported, not success.
static unsigned MS get_error() { return last_error; }
static void MS set_error(unsigned value) { last_error = value; }
static void MS system_info(void* destination) {
    struct Info {
        std::uint16_t architecture, reserved;
        unsigned page;
        U64 minimum, maximum, mask;
        unsigned processors, type, granularity;
        std::uint16_t level, revision;
    };
    static_assert(sizeof(Info) == 48);
    const unsigned cpus = std::min<long>(64, std::max<long>(1, ::sysconf(_SC_NPROCESSORS_ONLN)));
    const Info info{9, 0, unsigned(::sysconf(_SC_PAGESIZE)), 65536, 0x7ffffffeffff,
        cpus == 64 ? ~U64(0) : (U64(1) << cpus) - 1, cpus, 8664, 65536, 0, 0};
    std::memcpy(destination, &info, sizeof(info));
}
static int MS memory_status(void* destination) {
    struct Status { unsigned length, load; U64 physical, available, commit, free_commit, virtual_size, free_virtual, extended; };
    static_assert(sizeof(Status) == 64);
    unsigned length;
    std::memcpy(&length, destination, 4);
    if (length != sizeof(Status)) { last_error = 87; return 0; }
    const long pages = ::sysconf(_SC_PHYS_PAGES), available = ::sysconf(_SC_AVPHYS_PAGES);
    if (pages <= 0 || available < 0) fail("cannot inspect host memory");
    const U64 total = U64(pages) * ::sysconf(_SC_PAGESIZE);
    const U64 free = std::min(total, U64(available) * ::sysconf(_SC_PAGESIZE));
    std::lock_guard<std::mutex> lock(allocation_mutex);
    const U64 remaining = memory_limit - allocated;
    // Commit/virtual availability is restricted to this prototype's allocation budget.
    const Status status{64, unsigned(100 - free * 100 / total), total, free,
        memory_limit, std::min(free, remaining), memory_limit, remaining, 0};
    std::memcpy(destination, &status, sizeof(status)); return 1;
}
static void* MS std_handle(unsigned which) {
    if (which != 0xfffffff4) fail("unexpected GetStdHandle");
    return reinterpret_cast<void*>(2);
}
static int MS console_write(void* h, const char* data, unsigned count, unsigned* actual, void* reserved) {
    if (h != reinterpret_cast<void*>(2) || reserved || !actual) fail("unsupported WriteConsoleA");
    *actual = std::fwrite(data, 1, count, stderr); return *actual == count;
}
static unsigned MS profile(const char*, const char* key, const char* fallback, char* out, unsigned capacity, const char*) {
    const char* value = fallback ? fallback : "";
    if (!std::strcmp(key, "MaxThreadsUsage")) value = "1";
    if (!std::strcmp(key, "MaxMemoryUsage") || !std::strcmp(key, "ldmfMaxMemoryUsage")) value = "512m";
    if (!capacity) return 0;
    const unsigned n = std::min<std::size_t>(std::strlen(value), capacity - 1);
    std::memcpy(out, value, n); out[n] = 0; return n;
}
static void* resolve(const std::string& dll, const std::string& symbol) {
    if (dll != "KERNEL32.dll" && dll != "kernel32.dll") return nullptr;
#define IMPORT(name, callback) if (symbol == name) return reinterpret_cast<void*>(&callback)
    IMPORT("ReadFile", read_file); IMPORT("WriteFile", write_file);
    IMPORT("DeleteFileA", delete_file);
    IMPORT("GetProcessHeap", process_heap); IMPORT("HeapAlloc", heap_alloc);
    IMPORT("HeapFree", heap_free); IMPORT("HeapReAlloc", heap_realloc); IMPORT("HeapSize", heap_size);
    IMPORT("VirtualAlloc", virtual_alloc); IMPORT("VirtualFree", virtual_free);
    IMPORT("InitializeCriticalSection", initialize_critical); IMPORT("DeleteCriticalSection", delete_critical);
    IMPORT("EnterCriticalSection", enter_critical); IMPORT("LeaveCriticalSection", leave_critical);
    IMPORT("CreateEventA", create_event); IMPORT("SetEvent", set_event); IMPORT("WaitForSingleObject", wait_single);
    IMPORT("WaitForMultipleObjects", wait_multiple);
    IMPORT("CreateThread", create_thread); IMPORT("CloseHandle", close_handle); IMPORT("SetThreadPriority", set_priority);
    IMPORT("GetLastError", get_error); IMPORT("SetLastError", set_error);
    IMPORT("GetSystemInfo", system_info);
    IMPORT("GlobalMemoryStatusEx", memory_status);
    IMPORT("GetStdHandle", std_handle); IMPORT("WriteConsoleA", console_write);
    IMPORT("GetPrivateProfileStringA", profile);
#undef IMPORT
    return nullptr;
}
static U64 number(const char* text) {
    if (!*text) throw std::runtime_error("empty number");
    for (const char* p = text; *p; ++p) if (*p < '0' || *p > '9') throw std::runtime_error("expected decimal number");
    return std::stoull(text);
}
// CPU time stops while the process is suspended, unlike the alarm clock. The
// caller limits the active time, and the worker must not outlive it.
static void limit_cpu_time(U64 seconds) {
    itimerval limit{};
    limit.it_value.tv_sec = time_t(seconds);
    if (::setitimer(ITIMER_PROF, &limit, nullptr)) fail("cannot set the CPU time limit");
}
int main(int argc, char** argv) {
    if (argc != 6 && argc != 8) { std::fprintf(stderr, "usage: magic2 IMAGE INPUT OFFSET PACKED_LENGTH OUTPUT [OUTPUT_LIMIT CPU_SECONDS]\n"); return 2; }
    try {
        if (argc == 8 && ::prctl(PR_SET_PDEATHSIG, SIGKILL)) fail("cannot follow the parent process");
        const U64 offset = number(argv[3]), length = number(argv[4]);
        const U64 seconds = argc == 8 ? number(argv[7]) : 30;
        if (argc == 8) output_limit = number(argv[6]);
        if (!output_limit || output_limit > (256ULL << 30) || !seconds || seconds > 86400)
            throw std::runtime_error("invalid output/time limit");
        input_fd = ::open(argv[2], O_RDONLY | O_CLOEXEC);
        struct stat st{};
        if (input_fd < 0 || ::fstat(input_fd, &st) || !S_ISREG(st.st_mode) || st.st_size < 0 ||
            length < 9 || offset > U64(st.st_size) || length > U64(st.st_size) - offset) fail("invalid bounded input");
        input_position = offset; input_remaining = length;
        PeImage image(argv[1], resolve); // Caller must SHA-256-pin this exact helper before launch.
        output_fd = ::open(argv[5], O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
        if (output_fd < 0) fail("cannot exclusively create output");
        if (argc == 8) limit_cpu_time(seconds); else ::alarm(seconds);
        window_path = std::string(argv[5]) + ".window";
        const auto hook = [&](unsigned rva, auto* function) {
            redirect(reinterpret_cast<void*>(image.address(rva)), reinterpret_cast<const void*>(function));
        };
        hook(0x45830, &window_open);
        hook(0x4529c, &window_seek);
        hook(0x45c34, &window_read);
        hook(0x454e4, &window_write);
        hook(0x4571c, &window_flush);
        guest_thread_environment();
        alignas(64) std::array<unsigned char, 0x2a0> context{};
        int mode = 1;
        void* input = reinterpret_cast<void*>(std::intptr_t(input_fd));
        void* output = reinterpret_cast<void*>(std::intptr_t(output_fd));
        std::memcpy(context.data() + 0x28c, &mode, 4);
        std::memcpy(context.data() + 0x290, &input, 8);
        std::memcpy(context.data() + 0x298, &output, 8);
        std::memcpy(context.data() + 0x178, "magic2", 7);
        const auto result = reinterpret_cast<unsigned (MS *)(void*)>(image.address(0x13da0))(context.data());
        std::fprintf(stderr, "magic2 returned %08x; output=%llu (no integrity verification)\n", result,
                     (unsigned long long)output_count);
        if (::close(output_fd)) fail("output close failed");
        std::fflush(stderr);
        // A process boundary owns detached guest threads and all image/heap lifetime.
        remove_window();
        std::_Exit(result ? 2 : 0);
    } catch (const std::exception& e) { std::fprintf(stderr, "magic2: %s\n", e.what()); return 2; }
}
