// Shared base of the 32-bit x86 runners: Linux system calls, a PE32 loader and a
// minimal Windows thread block. No libc (`-m32 -nostdlib`), so no 32-bit system
// libraries are needed.
//
// The includer defines `own_import(name)`, `module_path` and `program_name`.
#pragma once
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>


#if !defined(__linux__) || !defined(__i386__)
#error "pe32.hpp must be built for 32-bit x86 Linux"
#endif

extern const char program_name[];
#define WINAPI extern "C" __attribute__((stdcall))
typedef uint32_t DWORD;
typedef int BOOL;
typedef void* HANDLE;

// ---------------------------------------------------------------- Linux basics
static long syscall6(long number, long a, long b, long c, long d, long e, long f) {
    long result;
    long args[2] = {number, f};
    __asm__ volatile(
        "pushl %%ebp\n\t"
        "movl 4(%%eax), %%ebp\n\t"
        "movl (%%eax), %%eax\n\t"
        "int $0x80\n\t"
        "popl %%ebp"
        : "=a"(result)
        : "a"(args), "b"(a), "c"(b), "d"(c), "S"(d), "D"(e)
        : "memory", "cc");
    return result;
}
#define SYS(n, a, b, c) syscall6(n, (long)(a), (long)(b), (long)(c), 0, 0, 0)

extern "C" void* memcpy(void* to, const void* from, size_t size) {
    char* t = (char*)to;
    const char* f = (const char*)from;
    while (size--) *t++ = *f++;
    return to;
}
extern "C" void* memmove(void* to, const void* from, size_t size) {
    char* t = (char*)to;
    const char* f = (const char*)from;
    if (t <= f) return memcpy(to, from, size);
    while (size--) t[size] = f[size];
    return to;
}
extern "C" void* memset(void* to, int value, size_t size) {
    char* t = (char*)to;
    while (size--) *t++ = (char)value;
    return to;
}
extern "C" int memcmp(const void* a, const void* b, size_t size) {
    const unsigned char* x = (const unsigned char*)a;
    const unsigned char* y = (const unsigned char*)b;
    for (size_t i = 0; i < size; ++i)
        if (x[i] != y[i]) return x[i] - y[i];
    return 0;
}
extern "C" size_t strlen(const char* s) {
    size_t n = 0;
    while (s[n]) ++n;
    return n;
}
static char lower(char c) { return c >= 'A' && c <= 'Z' ? c + 32 : c; }
static int compare_nocase(const char* a, const char* b) {
    while (*a && lower(*a) == lower(*b)) ++a, ++b;
    return (unsigned char)lower(*a) - (unsigned char)lower(*b);
}
static bool same(const char* a, const char* b) {
    while (*a && *a == *b) ++a, ++b;
    return *a == *b;
}
static void copy_text(char* to, const char* from, size_t room) {
    size_t i = 0;
    for (; from[i] && i + 1 < room; ++i) to[i] = from[i];
    if (room) to[i] = 0;
}
static void add_text(char* to, const char* more, size_t room) {
    size_t n = strlen(to);
    if (n < room) copy_text(to + n, more, room - n);
}

static void put(int fd, const char* text) { SYS(4, fd, text, strlen(text)); }
static void put_number(int fd, uint32_t value) {
    char digits[12];
    int n = 11;
    digits[n] = 0;
    do digits[--n] = '0' + value % 10;
    while (value /= 10);
    put(fd, digits + n);
}
[[noreturn]] static void leave(int status) {
    for (;;) SYS(252, status, 0, 0);
}
[[noreturn]] static void die(const char* why, const char* detail = "") {
    put(2, program_name);
    put(2, ": ");
    put(2, why);
    put(2, detail);
    put(2, "\n");
    leave(2);
}

// Windows code gets memory below 2 GiB only, as a Windows process does: some of
// it does signed arithmetic on pointers and corrupts its heap above that line.
static const uint32_t LOW_FIRST = 0x20000000u, LOW_END = 0x7ff00000u;
static uint32_t low_next = LOW_FIRST;
static void* map_at(uint32_t where, size_t size, int protection, int flags, int fd, uint32_t pages) {
    long result = syscall6(192, (long)where, size, protection, flags, fd, pages);
    return (uint32_t)result >= 0xfffff000u ? nullptr : (void*)result;
}
static void* map_memory(void* where, size_t size, int protection, int flags, int fd, uint32_t pages) {
    if (where) return map_at((uint32_t)where, size, protection, flags, fd, pages);
    if (size > LOW_END - LOW_FIRST) return nullptr;
    const uint32_t span = (size + 0xffff) & ~0xffffu;
    // Walk upwards, then once more from the start to reuse released ranges.
    for (int wraps = 0; wraps < 2;) {
        uint32_t at = __atomic_fetch_add(&low_next, span, __ATOMIC_RELAXED);
        if (at >= LOW_END || span > LOW_END - at) {
            __atomic_store_n(&low_next, LOW_FIRST, __ATOMIC_RELAXED);
            ++wraps;
            continue;
        }
        void* result = map_at(at, size, protection, flags | 0x100000, fd, pages);  // MAP_FIXED_NOREPLACE
        if ((uint32_t)result == at) return result;
        if (result) SYS(91, result, size, 0);
    }
    return nullptr;
}
static void* allocate(size_t size) {
    // One mapping per block, with its length in front.
    size_t total = (size + 16 + 4095) & ~4095u;
    char* base = (char*)map_memory(nullptr, total, 3, 0x22, -1, 0);
    if (!base) return nullptr;
    *(size_t*)base = total;
    return base + 16;
}
static void release(void* block) {
    if (!block) return;
    char* base = (char*)block - 16;
    SYS(91, base, *(size_t*)base, 0);
}

// Structured exceptions, as far as the engine uses them: it raises one to leave
// a routine and catches it in a __except block further up.
struct ExceptionRecord {
    DWORD code, flags;
    ExceptionRecord* nested;
    void* address;
    DWORD count, values[15];
};
struct Registration {
    Registration* previous;
    int (*handler)(ExceptionRecord*, Registration*, void*, void*);
};
static Registration* const END_OF_CHAIN = (Registration*)-1;
static Registration* handler_chain() {
    Registration* head;
    __asm__ volatile("movl %%fs:0, %0" : "=r"(head));
    return head;
}
static void set_handler_chain(Registration* head) { __asm__ volatile("movl %0, %%fs:0" : : "r"(head) : "memory"); }

WINAPI void w_RaiseException(DWORD code, DWORD flags, DWORD count, const DWORD* values) {
    ExceptionRecord record = {code, flags, nullptr, __builtin_return_address(0), 0, {}};
    for (; record.count < count && record.count < 15; ++record.count) record.values[record.count] = values[record.count];
    uint8_t context[716] = {};
    void* dispatcher = nullptr;
    // A handler that accepts the exception jumps away and never returns here.
    for (Registration* at = handler_chain(); at != END_OF_CHAIN; at = at->previous)
        if (at->handler(&record, at, context, &dispatcher) == 0 && !(record.flags & 1)) return;
    put(2, "rtpatch: unhandled exception ");
    put_number(2, code);
    put(2, "\n");
    leave(2);
}
// Run the unwind handlers of every frame above `target` and drop them.
extern "C" __attribute__((stdcall)) void unwind_to(Registration* target, ExceptionRecord* raised) {
    ExceptionRecord local = {0xc0000027u, 0, nullptr, nullptr, 0, {}};
    ExceptionRecord* record = raised ? raised : &local;
    record->flags |= target ? 2 : 6;  // unwinding (and exiting when there is no target)
    uint8_t context[716] = {};
    void* dispatcher = nullptr;
    for (Registration* at = handler_chain(); at != END_OF_CHAIN && at != target;) {
        Registration* previous = at->previous;
        at->handler(record, at, context, &dispatcher);
        set_handler_chain(previous);
        at = previous;
    }
}
// RtlUnwind(frame, address, record, value): callers expect to resume right here
// with their registers intact, which an ordinary stdcall function guarantees.
WINAPI void w_RtlUnwind(Registration* target, void*, ExceptionRecord* record, DWORD) { unwind_to(target, record); }

// Windows hands out reservations aligned to 64 KiB, and allocators rely on it.
// The mapping's start and length sit in the page before the returned block.
static void* reserve_memory(size_t size) {
    const size_t total = size + 0x11000;
    char* base = (char*)map_memory(nullptr, total, 7, 0x4022, -1, 0);  // MAP_NORESERVE
    if (!base) return nullptr;
    char* block = (char*)(((uint32_t)base + 0x1000 + 0xffff) & ~0xffffu);
    uint32_t* header = (uint32_t*)(block - 0x1000);
    header[0] = (uint32_t)base;
    header[1] = total;
    return block;
}
static bool release_memory(void* block) {
    const uint32_t* header = (const uint32_t*)((char*)block - 0x1000);
    return SYS(91, header[0], header[1], 0) == 0;
}

// The initial stack is high in memory too: continue on a low one.
[[noreturn]] static void on_low_stack(void (*body)(uint32_t*), uint32_t* arguments) {
    const size_t size = 8 << 20;
    char* stack = (char*)map_memory(nullptr, size, 3, 0x20022, -1, 0);
    if (!stack) die("cannot allocate the stack");
    __asm__ volatile(
        "movl %0, %%esp\n\t"
        "subl $12, %%esp\n\t"
        "pushl %1\n\t"
        "call *%2"
        : : "r"(stack + size), "r"(arguments), "r"(body) : "memory");
    __builtin_unreachable();
}

// ------------------------------------------------------------------ PE loader
struct Stat {  // struct stat64 for i386
    uint64_t dev;
    uint8_t pad0[4];
    uint32_t ino32, mode, nlink, uid, gid;
    uint64_t rdev;
    uint8_t pad3[4];
    int64_t size;
    uint32_t blksize;
    uint64_t blocks;
    uint32_t atime, atime_ns, mtime, mtime_ns, ctime, ctime_ns;
    uint64_t ino;
} __attribute__((packed));
static_assert(sizeof(Stat) == 96, "unexpected stat64 layout");

static void* own_import(const char* name);
extern const char module_path[];
static uint16_t read16(const uint8_t* p) { return p[0] | p[1] << 8; }
static uint32_t read32(const uint8_t* p) { return read16(p) | (uint32_t)read16(p + 2) << 16; }

static void missing_import(const char* name) { die("unimplemented Windows function: ", name); }

// push <name>; call missing_import
static void* abort_stub(const char* name) {
    static uint8_t* page;
    static size_t used = 4096;
    if (used + 16 > 4096) page = (uint8_t*)map_memory(nullptr, 4096, 7, 0x22, -1, 0), used = 0;
    uint8_t* code = page + used;
    used += 16;
    code[0] = 0x68;
    memcpy(code + 1, &name, 4);
    code[5] = 0xe8;
    int32_t offset = (int32_t)((uint8_t*)(void*)missing_import - (code + 10));
    memcpy(code + 6, &offset, 4);
    return code;
}

static void* resolve(const char* name);
struct Image {
    uint8_t* base;
    uint32_t size, entry, exports;
};
static Image image;
static void* find_export(const char* name) {
    if (!image.exports) return nullptr;
    const uint8_t* table = image.base + image.exports;
    uint32_t count = read32(table + 24);
    const uint8_t* functions = image.base + read32(table + 28);
    const uint8_t* names = image.base + read32(table + 32);
    const uint8_t* ordinals = image.base + read32(table + 36);
    for (uint32_t i = 0; i < count; ++i)
        if (same((const char*)image.base + read32(names + 4 * i), name))
            return image.base + read32(functions + 4 * read16(ordinals + 2 * i));
    return nullptr;
}

// The engine looks up optional functions at run time; report those we lack as absent.
WINAPI void* w_GetProcAddress(HANDLE module, const char* name) {
    if ((uint32_t)name < 0x10000) return nullptr;
    if (module == (HANDLE)image.base) return find_export(name);
    return resolve(name);
}
WINAPI HANDLE w_GetModuleHandleA(const char* name) { return name ? (HANDLE)0x77000000 : (HANDLE)image.base; }
WINAPI HANDLE w_LoadLibraryA(const char*) { return (HANDLE)0x77000000; }
WINAPI BOOL w_FreeLibrary(HANDLE) { return 1; }
WINAPI DWORD w_GetModuleFileNameA(HANDLE, char* out, DWORD room) {
    copy_text(out, module_path, room);
    return strlen(out);
}
static void* resolve(const char* name) {
    if (same(name, "GetProcAddress")) return (void*)w_GetProcAddress;
    if (same(name, "GetModuleHandleA")) return (void*)w_GetModuleHandleA;
    if (same(name, "GetModuleFileNameA")) return (void*)w_GetModuleFileNameA;
    if (same(name, "LoadLibraryA")) return (void*)w_LoadLibraryA;
    if (same(name, "FreeLibrary")) return (void*)w_FreeLibrary;
    return own_import(name);
}

static void load_image(const char* path) {
    long fd = SYS(5, path, 0, 0);
    Stat s;
    if (fd < 0 || SYS(197, fd, &s, 0) || s.size < 0x200 || s.size > (16 << 20)) die("cannot read ", path);
    uint32_t length = s.size;
    uint8_t* file = (uint8_t*)allocate(length);
    for (uint32_t done = 0; done < length;) {
        long got = SYS(3, fd, file + done, length - done);
        if (got <= 0) die("short read: ", path);
        done += got;
    }
    SYS(6, fd, 0, 0);
    uint32_t pe = read32(file + 0x3c);
    if (read16(file) != 0x5a4d || pe > length - 0x100 || read32(file + pe) != 0x4550 ||
        read16(file + pe + 4) != 0x14c)
        die("not a 32-bit x86 PE image: ", path);
    uint32_t sections = read16(file + pe + 6), optional = pe + 24;
    uint32_t preferred = read32(file + optional + 28);
    image.size = read32(file + optional + 56);
    image.entry = read32(file + optional + 16);
    uint32_t headers = read32(file + optional + 60);
    if (!image.size || image.size > (64 << 20) || headers > length) die("bad image size");
    image.base = (uint8_t*)map_memory(nullptr, image.size, 7, 0x22, -1, 0);
    if (!image.base) die("cannot map the image");
    memcpy(image.base, file, headers);
    uint32_t table = optional + read16(file + pe + 20);
    for (uint32_t i = 0; i < sections; ++i) {
        const uint8_t* section = file + table + 40 * i;
        uint32_t address = read32(section + 12), raw_size = read32(section + 16), raw = read32(section + 20);
        if (address > image.size || raw_size > image.size - address || raw > length || raw_size > length - raw)
            die("bad section");
        memcpy(image.base + address, file + raw, raw_size);
    }
    auto directory = [&](int index) { return read32(file + optional + 96 + 8 * index); };
    image.exports = directory(0);
    uint32_t delta = (uint32_t)image.base - preferred;
    if (uint32_t at = directory(5)) {
        uint32_t end = at + read32(file + optional + 96 + 8 * 5 + 4);
        while (at + 8 <= end) {
            uint32_t page = read32(image.base + at), block = read32(image.base + at + 4);
            if (block < 8) break;
            for (uint32_t i = 8; i + 1 < block; i += 2) {
                uint16_t item = read16(image.base + at + i);
                if (item >> 12 == 3) {
                    uint32_t where = page + (item & 0xfff);
                    if (where > image.size - 4) die("bad relocation");
                    *(uint32_t*)(image.base + where) += delta;
                }
            }
            at += block;
        }
    }
    for (uint32_t at = directory(1); at && read32(image.base + at + 12); at += 20) {
        uint32_t names = read32(image.base + at), slots = read32(image.base + at + 16);
        if (!names) names = slots;
        for (;; names += 4, slots += 4) {
            uint32_t item = read32(image.base + names);
            if (!item) break;
            const char* name = item & 0x80000000u ? "(ordinal)" : (const char*)image.base + item + 2;
            void* function = resolve(name);
            *(void**)(image.base + slots) = function ? function : abort_stub(name);
        }
    }
    release(file);
}

// Say where the Windows code faulted instead of dying silently.
extern "C" void return_from_signal();
__asm__(
    ".text\n"
    "return_from_signal:\n"
    "  movl $173, %eax\n"  // rt_sigreturn
    "  int $0x80\n");
static void report_fault(int number, void*, const uint32_t* context) {
    put(2, program_name);
    put(2, ": fault, signal ");
    put_number(2, number);
    put(2, ", code ");
    put_number(2, context[19]);
    put(2, " (image base ");
    put_number(2, (uint32_t)image.base);
    put(2, "), called from image offset ");
    put_number(2, *(const uint32_t*)context[12] - (uint32_t)image.base);
    put(2, ", address ");
    put_number(2, context[26]);
    put(2, "\n");
    leave(2);
}
static void report_faults() {
    struct {
        void (*handler)(int, void*, const uint32_t*);
        uint32_t flags;
        void (*restorer)();
        uint32_t mask[2];
    } action = {report_fault, 0x04000004, return_from_signal, {0, 0}};  // SA_SIGINFO | SA_RESTORER
    const int signals[] = {4, 7, 8, 11};
    for (int number : signals) syscall6(174, number, (long)&action, 0, 8, 0, 0);
}

// Windows code keeps its thread block in fs; give it a minimal one.
static void set_up_thread(uint32_t* block) {  // 4 KiB, one per thread
    block[0] = 0xffffffffu;  // end of the SEH chain
    uint32_t marker;
    block[1] = ((uint32_t)&marker & ~4095u) + 4096;  // stack base
    block[2] = block[1] - (1 << 20);                 // stack limit
    block[6] = (uint32_t)block;                      // self
    struct {
        uint32_t entry, base, limit, flags;
    } descriptor = {0xffffffffu, (uint32_t)block, 0xfffff, 0x51};
    if (SYS(243, &descriptor, 0, 0)) die("cannot create the thread block");
    uint16_t selector = descriptor.entry * 8 + 3;
    __asm__ volatile("movw %0, %%fs" : : "r"(selector));
}
