// Run a stand-alone 64-bit CLS codec of an installer (cls-lollypop*_x64.exe).
//
//   clsexe HELPER.exe INPUT OUTPUT
//
// The program starts at its own entry point with the command line "cls in out".
// Those two names are the only files it can open. Only the Win32 functions
// below exist; calling another import aborts. No Wine and no Windows libraries.
// The caller pins the SHA-256 of HELPER and verifies the decoded FreeArc CRCs.
#include "pe_image.hpp"
#include <atomic>
#include <array>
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
#include <sys/syscall.h>
#include <asm/prctl.h>
#include <pthread.h>

#define MS __attribute__((ms_abi))
using U64 = std::uint64_t;

static const char* input_path;
static const char* output_path;
static thread_local unsigned last_error;

[[noreturn]] static void leave(int status) {
    std::fflush(stderr);
    // Guest threads are detached; the process owns their lifetime.
    std::_Exit(status);
}
[[noreturn]] static void fail(const char* reason) {
    std::fprintf(stderr, "clsexe: %s\n", reason);
    leave(2);
}

static void guest_thread_environment() {
    // MSVC code reads the stack bounds and its own address through GS.
    alignas(64) static thread_local std::array<unsigned char, 8192> teb{};
    pthread_attr_t attr;
    void* stack = nullptr;
    std::size_t size = 0;
    if (pthread_getattr_np(pthread_self(), &attr)) fail("cannot inspect the thread stack");
    const int error = pthread_attr_getstack(&attr, &stack, &size);
    pthread_attr_destroy(&attr);
    if (error) fail("cannot obtain the stack bounds");
    void* top = static_cast<char*>(stack) + size;
    void* self = teb.data();
    std::memcpy(teb.data() + 8, &top, 8);
    std::memcpy(teb.data() + 16, &stack, 8);
    std::memcpy(teb.data() + 48, &self, 8);
    if (::syscall(SYS_arch_prctl, ARCH_SET_GS, teb.data())) fail("cannot set the guest thread block");
}

// ------------------------------------------------------------ handles
struct Object {
    enum Kind { File, Event, Thread } kind;
    int fd = -1;
    bool manual = false, signaled = false;
};
static std::mutex objects_mutex;
static std::unordered_map<std::uintptr_t, std::shared_ptr<Object>> objects;
static std::uintptr_t next_handle = 0x100;
static std::mutex state_mutex;
static std::condition_variable state_changed;

static void* add_object(std::shared_ptr<Object> object) {
    std::lock_guard<std::mutex> lock(objects_mutex);
    const auto key = next_handle += 4;
    objects.emplace(key, std::move(object));
    return reinterpret_cast<void*>(key);
}
static std::shared_ptr<Object> object(void* handle) {
    std::lock_guard<std::mutex> lock(objects_mutex);
    const auto it = objects.find(reinterpret_cast<std::uintptr_t>(handle));
    if (it == objects.end()) fail("invalid handle");
    return it->second;
}
static int fd_of(void* handle) {
    const auto value = static_cast<unsigned>(reinterpret_cast<std::uintptr_t>(handle));
    if (value == 0xfffffff6u) return 0;  // standard handles keep their Windows numbers
    if (value == 0xfffffff5u || value == 0xfffffff4u) return 2;  // messages go to stderr
    const auto item = object(handle);
    if (item->kind != Object::File) fail("not a file handle");
    return item->fd;
}

// ------------------------------------------------------------ files
static void* const invalid_handle = reinterpret_cast<void*>(~std::uintptr_t(0));

static void* MS create_file(const char* name, unsigned access, unsigned, void*, unsigned disposition, unsigned, void*) {
    const bool write = access & 0x50000000u;
    const char* path = !std::strcmp(name, "in") && !write ? input_path
                     : !std::strcmp(name, "out") && write ? output_path : nullptr;
    if (!path) {
        std::fprintf(stderr, "clsexe: refused to open %s\n", name);
        last_error = 5;
        return invalid_handle;
    }
    int flags = O_CLOEXEC | (write ? O_RDWR | O_CREAT : O_RDONLY);
    if (write && (disposition == 2 || disposition == 1)) flags |= O_TRUNC;
    auto item = std::make_shared<Object>();
    item->kind = Object::File;
    item->fd = ::open(path, flags, 0600);
    if (item->fd < 0) {
        last_error = 2;
        return invalid_handle;
    }
    return add_object(item);
}
static int MS read_file(void* handle, char* buffer, unsigned count, unsigned* actual, void* overlapped) {
    if (overlapped) fail("overlapped read");
    const int fd = fd_of(handle);
    unsigned done = 0;
    while (done < count) {
        const auto n = ::read(fd, buffer + done, count - done);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) fail("read failed");
        if (!n) break;
        done += n;
    }
    if (actual) *actual = done;
    return 1;
}
static int MS write_file(void* handle, const char* buffer, unsigned count, unsigned* actual, void* overlapped) {
    if (overlapped) fail("overlapped write");
    const int fd = fd_of(handle);
    std::size_t done = 0, chunk = 1 << 24;
    unsigned refused = 0;
    while (done < count) {
        const auto n = ::write(fd, buffer + done, std::min<std::size_t>(chunk, count - done));
        if (n < 0 && errno == EINTR) continue;
        // Writes to Windows drives from WSL2 can lack memory for large requests.
        if (n < 0 && errno == ENOMEM && ++refused < 20) { chunk = 16 << 10; ::usleep(100000); continue; }
        if (n <= 0) fail("write failed");
        done += n;
    }
    if (actual) *actual = static_cast<unsigned>(done);
    return 1;
}
static int MS console_write(void*, const char* data, unsigned count, unsigned* actual, void*) {
    const auto n = std::fwrite(data, 1, count, stderr);
    if (actual) *actual = static_cast<unsigned>(n);
    return 1;
}
static void* MS std_handle(unsigned which) { return reinterpret_cast<void*>(std::uintptr_t(which)); }
static int MS close_handle(void* handle) {
    std::lock_guard<std::mutex> lock(objects_mutex);
    const auto it = objects.find(reinterpret_cast<std::uintptr_t>(handle));
    if (it == objects.end()) return 0;
    if (it->second->kind == Object::File) ::close(it->second->fd);
    objects.erase(it);
    return 1;
}

// ------------------------------------------------------------ memory
static std::mutex memory_mutex;
static std::unordered_map<void*, std::size_t> mappings, blocks;

static void* MS virtual_alloc(void* address, std::size_t size, unsigned type, unsigned) {
    if (type & 0x20000000u) { last_error = 1314; return nullptr; }  // no large pages
    if (address && !(type & 0x2000)) return address;                // commit inside a reservation
    if (address || !size) fail("unsupported VirtualAlloc");
    void* result = ::mmap(nullptr, size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    if (result == MAP_FAILED) { last_error = 8; return nullptr; }
    std::lock_guard<std::mutex> lock(memory_mutex);
    mappings.emplace(result, size);
    return result;
}
static int MS virtual_free(void* address, std::size_t size, unsigned type) {
    std::lock_guard<std::mutex> lock(memory_mutex);
    if (type & 0x4000) return ::madvise(address, size, MADV_DONTNEED) == 0;
    const auto it = mappings.find(address);
    if (it == mappings.end()) return 0;
    ::munmap(address, it->second);
    mappings.erase(it);
    return 1;
}
static void* MS process_heap() { return reinterpret_cast<void*>(1); }
static void* MS heap_alloc(void*, unsigned flags, std::size_t size) {
    void* p = flags & 8 ? std::calloc(1, size ? size : 1) : std::malloc(size ? size : 1);
    if (!p) return nullptr;
    std::lock_guard<std::mutex> lock(memory_mutex);
    blocks.emplace(p, size);
    return p;
}
static int MS heap_free(void*, unsigned, void* p) {
    if (!p) return 1;
    std::lock_guard<std::mutex> lock(memory_mutex);
    if (!blocks.erase(p)) fail("HeapFree of an unknown block");
    std::free(p);
    return 1;
}
static void* MS heap_realloc(void* heap, unsigned flags, void* p, std::size_t size) {
    std::size_t old;
    {
        std::lock_guard<std::mutex> lock(memory_mutex);
        const auto it = blocks.find(p);
        if (it == blocks.end()) fail("HeapReAlloc of an unknown block");
        old = it->second;
    }
    void* result = heap_alloc(heap, flags, size);
    if (!result) return nullptr;
    std::memcpy(result, p, std::min(old, size));
    heap_free(heap, 0, p);
    return result;
}
// Named mappings and events belong to FreeArc's own protocol, which is not used.
static void* MS create_mapping(void*, void*, unsigned, unsigned, unsigned, const char*) { fail("CreateFileMapping"); }
static void* MS open_named(unsigned, int, const char*) { last_error = 2; return nullptr; }
static void* MS map_view(void*, unsigned, unsigned, unsigned, std::size_t) { return nullptr; }
static int MS unmap_view(const void*) { return 1; }

// ------------------------------------------------------------ threads
static std::mutex critical_mutex;
static std::unordered_map<void*, std::unique_ptr<std::recursive_mutex>> criticals;
static std::recursive_mutex& critical(void* key) {
    std::lock_guard<std::mutex> lock(critical_mutex);
    auto& slot = criticals[key];
    if (!slot) slot = std::make_unique<std::recursive_mutex>();
    return *slot;
}
static void MS initialize_critical(void* key) { critical(key); }
static void MS enter_critical(void* key) { critical(key).lock(); }
static void MS leave_critical(void* key) { critical(key).unlock(); }
static void MS delete_critical(void* key) {
    std::lock_guard<std::mutex> lock(critical_mutex);
    criticals.erase(key);
}
static void* MS create_event(void*, int manual, int initial, const char* name) {
    if (name) fail("named events are unsupported");
    auto item = std::make_shared<Object>();
    item->kind = Object::Event;
    item->manual = manual;
    item->signaled = initial;
    return add_object(item);
}
static int MS set_event(void* handle) {
    const auto item = object(handle);
    std::lock_guard<std::mutex> lock(state_mutex);
    item->signaled = true;
    state_changed.notify_all();
    return 1;
}
static unsigned wait_for(const std::vector<std::shared_ptr<Object>>& items, bool all, unsigned timeout) {
    const auto ready = [&] {
        const auto set = [](const std::shared_ptr<Object>& item) { return item->signaled; };
        return all ? std::all_of(items.begin(), items.end(), set) : std::any_of(items.begin(), items.end(), set);
    };
    std::unique_lock<std::mutex> lock(state_mutex);
    if (timeout == 0xffffffffu) state_changed.wait(lock, ready);
    else if (!state_changed.wait_for(lock, std::chrono::milliseconds(timeout), ready)) return 258;
    for (unsigned i = 0; i < items.size(); ++i) {
        if (!items[i]->signaled) continue;
        if (items[i]->kind == Object::Event && !items[i]->manual) items[i]->signaled = false;
        if (!all) return i;
    }
    return 0;
}
static unsigned MS wait_single(void* handle, unsigned timeout) { return wait_for({object(handle)}, false, timeout); }
static unsigned MS wait_multiple(unsigned count, void* const* handles, int all, unsigned timeout) {
    if (!count || count > 64) fail("unsupported wait count");
    std::vector<std::shared_ptr<Object>> items;
    for (unsigned i = 0; i < count; ++i) items.push_back(object(handles[i]));
    return wait_for(items, all, timeout);
}
using ThreadEntry = unsigned (MS *)(void*);
struct Start {
    std::shared_ptr<Object> item;
    ThreadEntry entry;
    void* argument;
};
static void* run_thread(void* raw) {
    std::unique_ptr<Start> start(static_cast<Start*>(raw));
    guest_thread_environment();
    start->entry(start->argument);
    std::lock_guard<std::mutex> lock(state_mutex);
    start->item->signaled = true;
    state_changed.notify_all();
    return nullptr;
}
static void* MS create_thread(void*, std::size_t stack, ThreadEntry entry, void* argument, unsigned flags,
                              unsigned* id) {
    if (flags || !entry) fail("unsupported CreateThread options");
    auto item = std::make_shared<Object>();
    item->kind = Object::Thread;
    void* handle = add_object(item);
    static std::atomic<unsigned> next{1};
    if (id) *id = next++;
    // Windows code may touch a large frame at once; give it generous stacks.
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    pthread_attr_setstacksize(&attr, std::max<std::size_t>(stack, 16 << 20));
    pthread_t thread;
    if (pthread_create(&thread, &attr, run_thread, new Start{item, entry, argument})) fail("cannot create a thread");
    pthread_attr_destroy(&attr);
    return handle;
}
static int MS set_priority(void*, int) { return 1; }

// ------------------------------------------------------------ system
static unsigned MS get_error() { return last_error; }
static void MS set_error(unsigned value) { last_error = value; }
static void* MS current_process() { return invalid_handle; }
static void MS exit_process(unsigned status) { leave(status ? 2 : 0); }
static char command_line[] = "cls in out";
static char* MS get_command_line() { return command_line; }
static unsigned MS module_file_name(void*, char* out, unsigned room) {
    static const char name[] = "C:\\cls.exe";
    if (room < sizeof name) return 0;
    std::memcpy(out, name, sizeof name);
    return sizeof name - 1;
}
static unsigned MS profile(const char*, const char*, const char* fallback, char* out, unsigned room, const char*) {
    if (!room) return 0;
    std::snprintf(out, room, "%s", fallback ? fallback : "");
    return static_cast<unsigned>(std::strlen(out));
}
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
    const Info info{9, 0, 4096, 65536, 0x7ffffffeffff, cpus == 64 ? ~U64(0) : (U64(1) << cpus) - 1,
                    cpus, 8664, 65536, 6, 0};
    std::memcpy(destination, &info, sizeof info);
}
static void host_memory(U64& total, U64& available) {
    total = U64(::sysconf(_SC_PHYS_PAGES)) * ::sysconf(_SC_PAGESIZE);
    available = std::min(total, U64(::sysconf(_SC_AVPHYS_PAGES)) * ::sysconf(_SC_PAGESIZE));
}
static int MS memory_status_ex(void* destination) {
    U64 total, available;
    host_memory(total, available);
    U64 values[8] = {0, total, available, total, available, U64(1) << 46, U64(1) << 46, 0};
    const unsigned head[2] = {64, unsigned(100 - available * 100 / total)};
    std::memcpy(values, head, sizeof head);
    std::memcpy(destination, values, sizeof values);
    return 1;
}
static void MS memory_status(void* destination) {
    U64 total, available;
    host_memory(total, available);
    U64 values[7] = {0, total, available, total, available, U64(1) << 46, U64(1) << 46};
    const unsigned head[2] = {56, unsigned(100 - available * 100 / total)};
    std::memcpy(values, head, sizeof head);
    std::memcpy(destination, values, sizeof values);
}
static int MS message_box(void*, const char* text, const char*, unsigned) {
    std::fprintf(stderr, "clsexe: %s\n", text ? text : "");
    return 2;
}
// Large-page privileges are optional for the codec and never granted.
static int MS refuse_privilege() { last_error = 5; return 0; }

static void* resolve_symbol(const std::string& symbol);
static void* MS get_module(const char*) { return reinterpret_cast<void*>(0x77000000); }
static void* MS get_address(void*, const char* name) {
    return reinterpret_cast<std::uintptr_t>(name) < 0x10000 ? nullptr : resolve_symbol(name);
}

static void* resolve_symbol(const std::string& symbol) {
    static const std::unordered_map<std::string, void*> table = {
#define IMPORT(name, function) {name, reinterpret_cast<void*>(&function)}
        IMPORT("CreateFileA", create_file), IMPORT("ReadFile", read_file), IMPORT("WriteFile", write_file),
        IMPORT("WriteConsoleA", console_write), IMPORT("GetStdHandle", std_handle),
        IMPORT("CloseHandle", close_handle), IMPORT("VirtualAlloc", virtual_alloc),
        IMPORT("VirtualFree", virtual_free), IMPORT("GetProcessHeap", process_heap),
        IMPORT("HeapAlloc", heap_alloc), IMPORT("HeapFree", heap_free), IMPORT("HeapReAlloc", heap_realloc),
        IMPORT("CreateFileMappingA", create_mapping), IMPORT("OpenFileMappingA", open_named),
        IMPORT("OpenEventA", open_named), IMPORT("MapViewOfFile", map_view),
        IMPORT("UnmapViewOfFile", unmap_view), IMPORT("InitializeCriticalSection", initialize_critical),
        IMPORT("EnterCriticalSection", enter_critical), IMPORT("LeaveCriticalSection", leave_critical),
        IMPORT("DeleteCriticalSection", delete_critical), IMPORT("CreateEventA", create_event),
        IMPORT("SetEvent", set_event), IMPORT("WaitForSingleObject", wait_single),
        IMPORT("WaitForMultipleObjects", wait_multiple), IMPORT("CreateThread", create_thread),
        IMPORT("SetThreadPriority", set_priority), IMPORT("GetLastError", get_error),
        IMPORT("SetLastError", set_error), IMPORT("GetCurrentProcess", current_process),
        IMPORT("ExitProcess", exit_process), IMPORT("GetCommandLineA", get_command_line),
        IMPORT("GetModuleFileNameA", module_file_name), IMPORT("GetPrivateProfileStringA", profile),
        IMPORT("GetSystemInfo", system_info), IMPORT("GlobalMemoryStatusEx", memory_status_ex),
        IMPORT("GlobalMemoryStatus", memory_status), IMPORT("MessageBoxA", message_box),
        IMPORT("LookupPrivilegeValueA", refuse_privilege), IMPORT("OpenProcessToken", refuse_privilege),
        IMPORT("AdjustTokenPrivileges", refuse_privilege), IMPORT("GetModuleHandleA", get_module),
        IMPORT("GetProcAddress", get_address),
#undef IMPORT
    };
    const auto it = table.find(symbol);
    return it == table.end() ? nullptr : it->second;
}

static std::uintptr_t entry_point(const char* path) {
    std::ifstream file(path, std::ios::binary);
    std::array<unsigned char, 4096> header{};
    file.read(reinterpret_cast<char*>(header.data()), header.size());
    std::uint32_t pe = 0, entry = 0;
    std::memcpy(&pe, header.data() + 0x3c, 4);
    if (!file || pe > header.size() - 64) fail("unsupported PE header");
    std::memcpy(&entry, header.data() + pe + 24 + 16, 4);
    return entry;
}

int main(int argc, char** argv) {
    if (argc != 4) {
        std::fprintf(stderr, "usage: clsexe HELPER INPUT OUTPUT\n");
        return 2;
    }
    try {
        if (::prctl(PR_SET_PDEATHSIG, SIGKILL)) fail("cannot follow the parent process");
        input_path = argv[2];
        output_path = argv[3];
        PeImage image(argv[1], [](const std::string&, const std::string& symbol) { return resolve_symbol(symbol); });
        guest_thread_environment();
        reinterpret_cast<unsigned (MS *)()>(image.address(entry_point(argv[1])))();
        fail("the codec returned without exiting");
    } catch (const std::exception& e) {
        fail(e.what());
    }
}
