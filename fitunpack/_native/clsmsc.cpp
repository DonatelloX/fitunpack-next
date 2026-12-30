// Run the installer's 32-bit CLS-MSC.dll on Linux.
//
//   clsmsc CLS-MSC.dll INPUT OUTPUT
//
// The DLL decodes through FreeArc's callback, so it needs no files of its own:
// it can open none. Only the Win32 functions below exist; calling another import
// aborts. The caller pins the DLL's SHA-256 and verifies the FreeArc CRCs.
#include "pe32.hpp"

const char program_name[] = "clsmsc";
const char module_path[] = "C:\\CLS-MSC.dll";
static int input_fd = -1, output_fd = -1;

WINAPI void* w_VirtualAlloc(void* address, DWORD size, DWORD type, DWORD) {
    if (address && !(type & 0x2000)) return address;  // commit inside a reservation
    if (address) return nullptr;                      // as Windows may; callers reserve elsewhere
    return reserve_memory(size);
}
WINAPI BOOL w_VirtualFree(void* address, DWORD size, DWORD type) {
    if (type & 0x8000) return release_memory(address);
    SYS(219, address, size, 4);  // MADV_DONTNEED
    return 1;
}
WINAPI BOOL w_VirtualProtect(void*, DWORD, DWORD, DWORD* previous) {
    if (previous) *previous = 0x40;  // everything is mapped read/write/execute
    return 1;
}
WINAPI HANDLE w_GetProcessHeap() { return (HANDLE)1; }
WINAPI void* w_HeapAlloc(HANDLE, DWORD, DWORD size) { return allocate(size); }  // zero filled
WINAPI BOOL w_HeapFree(HANDLE, DWORD, void* block) { return release(block), 1; }

WINAPI HANDLE w_CreateFileA(const char*, DWORD, DWORD, void*, DWORD, DWORD, HANDLE) { return (HANDLE)-1; }
WINAPI HANDLE w_FindFirstFileA(const char*, void*) { return (HANDLE)-1; }
WINAPI BOOL w_FindClose(HANDLE) { return 1; }
WINAPI BOOL w_DeleteFileA(const char*) { return 0; }
WINAPI BOOL w_ReadFile(HANDLE, void*, DWORD, DWORD*, void*) { return 0; }
WINAPI BOOL w_WriteFile(HANDLE, const void*, DWORD, DWORD*, void*) { return 0; }
WINAPI DWORD w_GetFileSize(HANDLE, DWORD*) { return 0xffffffffu; }
WINAPI BOOL w_CloseHandle(HANDLE) { return 1; }

WINAPI DWORD w_GetCurrentThreadId() { return SYS(224, 0, 0, 0); }
WINAPI DWORD w_GetTickCount() {
    int32_t now[2];
    SYS(265, 1, now, 0);  // CLOCK_MONOTONIC
    return (DWORD)now[0] * 1000u + now[1] / 1000000;
}
WINAPI void w_Sleep(DWORD milliseconds) {
    int32_t wait[2] = {(int32_t)(milliseconds / 1000), (int32_t)(milliseconds % 1000) * 1000000};
    SYS(162, wait, 0, 0);
}
WINAPI void w_ExitProcess(DWORD status) { leave(status ? 2 : 0); }
WINAPI DWORD w_GetPrivateProfileStringA(const char*, const char*, const char* fallback, char* out, DWORD room,
                                        const char*) {
    copy_text(out, fallback ? fallback : "", room);
    return strlen(out);
}
WINAPI int w_MessageBoxA(HANDLE, const char* text, const char*, DWORD) {
    put(2, "clsmsc: ");
    put(2, text ? text : "");
    put(2, "\n");
    return 2;
}
WINAPI int w_lstrlenA(const char* s) { return s ? strlen(s) : 0; }
WINAPI char* w_lstrcpyA(char* to, const char* from) { return (char*)memmove(to, from, strlen(from) + 1); }
WINAPI char* w_lstrcatA(char* to, const char* from) { return w_lstrcpyA(to + strlen(to), from), to; }
WINAPI int w_lstrcmpA(const char* a, const char* b) {
    while (*a && *a == *b) ++a, ++b;
    return (unsigned char)*a - (unsigned char)*b;
}
WINAPI void w_RtlMoveMemory(void* to, const void* from, DWORD size) { memmove(to, from, size); }
WINAPI void w_RtlFillMemory(void* to, DWORD size, uint8_t value) { memset(to, value, size); }

// ------------------------------------------------------ events and threads
// One lock and one change counter serve every waitable object.
static int state_lock, state_changes;
static void lock() {
    while (__atomic_exchange_n(&state_lock, 1, __ATOMIC_ACQUIRE)) SYS(158, 0, 0, 0);  // sched_yield
}
static void unlock() { __atomic_store_n(&state_lock, 0, __ATOMIC_RELEASE); }
struct Waitable {
    bool manual, signaled;
    DWORD (__attribute__((stdcall)) * entry)(void*);
    void* argument;
};
static void signal(Waitable* object) {
    lock();
    object->signaled = true;
    __atomic_add_fetch(&state_changes, 1, __ATOMIC_RELEASE);
    unlock();
    SYS(240, &state_changes, 1, 0x7fffffff);  // FUTEX_WAKE
}
WINAPI HANDLE w_CreateEventA(void*, BOOL manual, BOOL initial, const char* name) {
    if (name) die("named event");
    Waitable* event = (Waitable*)allocate(sizeof(Waitable));
    event->manual = manual;
    event->signaled = initial;
    return event;
}
WINAPI BOOL w_SetEvent(HANDLE event) { return signal((Waitable*)event), 1; }
WINAPI DWORD w_WaitForSingleObject(HANDLE handle, DWORD timeout) {
    Waitable* object = (Waitable*)handle;
    DWORD started = w_GetTickCount();
    for (;;) {
        lock();
        int seen = __atomic_load_n(&state_changes, __ATOMIC_ACQUIRE);
        bool ready = object->signaled;
        if (ready && !object->manual) object->signaled = false;
        unlock();
        if (ready) return 0;
        DWORD waited = w_GetTickCount() - started;
        if (timeout != 0xffffffffu && waited >= timeout) return 258;
        DWORD left = timeout == 0xffffffffu ? 1000 : timeout - waited;
        int32_t limit[2] = {(int32_t)(left / 1000), (int32_t)(left % 1000) * 1000000};
        syscall6(240, (long)&state_changes, 0, seen, (long)limit, 0, 0);  // FUTEX_WAIT
    }
}

// Run fn(argument) on the given stack in a new thread of this process.
extern "C" long clone_thread(long flags, void** stack);
__asm__(
    ".text\n"
    "clone_thread:\n"
    "  pushl %ebx\n"
    "  pushl %esi\n"
    "  pushl %edi\n"
    "  movl 16(%esp), %ebx\n"
    "  movl 20(%esp), %ecx\n"
    "  xorl %edx, %edx\n"
    "  xorl %esi, %esi\n"
    "  xorl %edi, %edi\n"
    "  movl $120, %eax\n"
    "  int $0x80\n"
    "  testl %eax, %eax\n"
    "  jnz 1f\n"
    "  popl %eax\n"
    "  popl %ecx\n"
    "  andl $-16, %esp\n"
    "  subl $12, %esp\n"
    "  pushl %ecx\n"
    "  call *%eax\n"
    "1:\n"
    "  popl %edi\n"
    "  popl %esi\n"
    "  popl %ebx\n"
    "  ret\n");

static const int THREAD_SLOT = 1000;  // a free word of the thread block
[[noreturn]] static void finish_thread() {
    Waitable* self;
    __asm__ volatile("movl %%fs:%c1, %0" : "=r"(self) : "i"(THREAD_SLOT * 4));
    self->manual = true;
    signal(self);
    for (;;) SYS(1, 0, 0, 0);  // exit this thread only
}
extern "C" __attribute__((force_align_arg_pointer)) void thread_main(Waitable* self) {
    uint32_t* block = (uint32_t*)allocate(4096);
    block[THREAD_SLOT] = (uint32_t)self;
    set_up_thread(block);
    self->entry(self->argument);
    finish_thread();
}
WINAPI HANDLE w_CreateThread(void*, DWORD, DWORD (__attribute__((stdcall)) * entry)(void*), void* argument,
                             DWORD flags, DWORD* id) {
    if (flags || !entry) die("unsupported CreateThread options");
    const size_t size = 8 << 20;
    char* stack = (char*)map_memory(nullptr, size, 3, 0x20022, -1, 0);  // MAP_STACK
    if (!stack) return nullptr;
    Waitable* thread = (Waitable*)allocate(sizeof(Waitable));
    thread->entry = entry;
    thread->argument = argument;
    void** top = (void**)(stack + size) - 4;
    top[0] = (void*)thread_main;
    top[1] = thread;
    // CLONE_VM | FS | FILES | SIGHAND | THREAD | SYSVSEM
    long result = clone_thread(0x50f00, top);
    if (result < 0) die("cannot create a thread");
    if (id) *id = result;
    return thread;
}
WINAPI void w_ExitThread(DWORD) { finish_thread(); }
// Only used on the way out; exit_group ends whatever is still running.
WINAPI BOOL w_TerminateThread(HANDLE, DWORD) { return 1; }

// ------------------------------------------------ what the Delphi runtime asks
// The DLL unpacks an audio decoder into memory; that module needs these.
static DWORD last_error;
WINAPI DWORD w_GetLastError() { return last_error; }
WINAPI void w_SetLastError(DWORD code) { last_error = code; }

// Critical sections live in the caller's memory: owner thread, then depth.
WINAPI void w_InitializeCriticalSection(DWORD* section) { memset(section, 0, 24); }
WINAPI void w_DeleteCriticalSection(DWORD* section) { memset(section, 0, 24); }
WINAPI void w_EnterCriticalSection(DWORD* section) {
    DWORD self = w_GetCurrentThreadId();
    if (__atomic_load_n(&section[0], __ATOMIC_ACQUIRE) != self) {
        DWORD free = 0;
        while (!__atomic_compare_exchange_n(&section[0], &free, self, false, __ATOMIC_ACQUIRE, __ATOMIC_RELAXED)) {
            free = 0;
            SYS(158, 0, 0, 0);  // sched_yield
        }
    }
    ++section[1];
}
WINAPI void w_LeaveCriticalSection(DWORD* section) {
    if (!--section[1]) __atomic_store_n(&section[0], 0, __ATOMIC_RELEASE);
}

// Thread local values use the TlsSlots array of the thread block.
static const DWORD TLS_SLOTS = 64, TLS_FIRST = 900;
static int tls_used;
WINAPI DWORD w_TlsAlloc() {
    int slot = __atomic_fetch_add(&tls_used, 1, __ATOMIC_RELAXED);
    return slot < (int)TLS_SLOTS ? slot : 0xffffffffu;
}
WINAPI BOOL w_TlsFree(DWORD) { return 1; }
WINAPI void* w_TlsGetValue(DWORD slot) {
    if (slot >= TLS_SLOTS) return nullptr;
    void* value;
    __asm__ volatile("movl %%fs:(,%1,4), %0" : "=r"(value) : "r"(TLS_FIRST + slot));
    last_error = 0;
    return value;
}
WINAPI BOOL w_TlsSetValue(DWORD slot, void* value) {
    if (slot >= TLS_SLOTS) return 0;
    __asm__ volatile("movl %0, %%fs:(,%1,4)" : : "r"(value), "r"(TLS_FIRST + slot) : "memory");
    return 1;
}

WINAPI void* w_LocalAlloc(DWORD, DWORD size) { return allocate(size); }
WINAPI void* w_LocalFree(void* block) { return release(block), nullptr; }
WINAPI char* w_CharNextA(char* at) { return *at ? at + 1 : at; }
WINAPI char* w_lstrcpynA(char* to, const char* from, int room) { return copy_text(to, from, room), to; }
WINAPI DWORD w_GetACP() { return 1252; }
WINAPI BOOL w_GetCPInfo(DWORD, uint8_t* info) {
    memset(info, 0, 18);
    info[0] = 1;
    info[4] = '?';
    return 1;
}
WINAPI const char* w_GetCommandLineA() { return "clsmsc.exe"; }
WINAPI BOOL w_GetDiskFreeSpaceA(const char*, DWORD*, DWORD*, DWORD*, DWORD*) { return 0; }
WINAPI int w_GetKeyboardType(int what) { return what == 0 ? 4 : 0; }
WINAPI int w_GetLocaleInfoA(DWORD, DWORD, char*, int) { return 0; }  // callers use their defaults
WINAPI BOOL w_EnumCalendarInfoA(void*, DWORD, DWORD, DWORD) { return 1; }
WINAPI void w_GetStartupInfoA(uint8_t* info) {
    memset(info, 0, 68);
    info[0] = 68;
}
WINAPI HANDLE w_GetStdHandle(DWORD which) { return (HANDLE)which; }
WINAPI BOOL w_GetStringTypeExA(DWORD, DWORD, const char* text, int count, uint16_t* types) {
    if (count < 0) count = strlen(text) + 1;
    memset(types, 0, count * 2);
    return 1;
}
WINAPI int w_GetSystemMetrics(int) { return 0; }
WINAPI DWORD w_GetThreadLocale() { return 1033; }
WINAPI BOOL w_GetVersionExA(DWORD* info) {
    info[1] = 5;
    info[2] = 1;
    info[3] = 2600;
    info[4] = 2;  // Windows NT
    ((char*)(info + 5))[0] = 0;
    return 1;
}
WINAPI HANDLE w_LoadLibraryExA(const char*, HANDLE, DWORD) { return (HANDLE)0x77000000; }
WINAPI int w_LoadStringA(HANDLE, DWORD, char* out, int room) {
    if (room > 0) *out = 0;
    return 0;
}
WINAPI long w_RegCloseKey(HANDLE) { return 0; }
WINAPI long w_RegOpenKeyExA(HANDLE, const char*, DWORD, DWORD, HANDLE*) { return 2; }
WINAPI long w_RegQueryValueExA(HANDLE, const char*, DWORD*, DWORD*, uint8_t*, DWORD*) { return 2; }
WINAPI DWORD w_SetFilePointer(HANDLE, int32_t, int32_t*, DWORD) { return 0xffffffffu; }
WINAPI void w_SysFreeString(void*) {}
WINAPI long w_UnhandledExceptionFilter(void*) { return 0; }
WINAPI DWORD w_VirtualQuery(const void*, void*, DWORD) { return 0; }
WINAPI int w_MultiByteToWideChar(DWORD, DWORD, const char* in, int length, uint16_t* out, int room) {
    if (length < 0) length = strlen(in) + 1;
    if (!room) return length;
    if (length > room) return 0;
    for (int i = 0; i < length; ++i) out[i] = (unsigned char)in[i];
    return length;
}
WINAPI int w_WideCharToMultiByte(DWORD, DWORD, const uint16_t* in, int length, char* out, int room,
                                 const char*, BOOL* used) {
    if (length < 0)
        for (length = 0; in[length++];) {}
    if (used) *used = 0;
    if (!room) return length;
    if (length > room) return 0;
    for (int i = 0; i < length; ++i) out[i] = in[i] < 256 ? (char)in[i] : '?';
    return length;
}

struct Import {
    const char* name;
    void* function;
};
#define F(name) {#name, (void*)w_##name}
static const Import imports[] = {
    F(CharNextA), F(DeleteCriticalSection), F(EnterCriticalSection), F(EnumCalendarInfoA), F(GetACP), F(GetCPInfo), F(GetCommandLineA), F(GetDiskFreeSpaceA), F(GetKeyboardType), F(GetLastError), F(GetLocaleInfoA), F(GetStartupInfoA), F(GetStdHandle), F(GetStringTypeExA), F(GetSystemMetrics), F(GetThreadLocale), F(GetVersionExA), F(InitializeCriticalSection), F(LeaveCriticalSection), F(LoadLibraryExA), F(LoadStringA), F(LocalAlloc), F(LocalFree), F(MultiByteToWideChar), F(RaiseException), F(RegCloseKey), F(RegOpenKeyExA), F(RegQueryValueExA), F(RtlUnwind), F(SetFilePointer), F(SetLastError), F(SysFreeString), F(TlsAlloc), F(TlsFree), F(TlsGetValue), F(TlsSetValue), F(UnhandledExceptionFilter), F(VirtualQuery), F(WideCharToMultiByte), F(lstrcpynA),
    F(CloseHandle), F(CreateEventA), F(CreateFileA), F(CreateThread), F(DeleteFileA), F(ExitProcess), F(ExitThread),
    F(SetEvent), F(TerminateThread), F(WaitForSingleObject), F(FindClose), F(FindFirstFileA),
    F(GetCurrentThreadId), F(GetFileSize), F(GetPrivateProfileStringA), F(GetProcessHeap), F(GetTickCount),
    F(HeapAlloc), F(HeapFree), F(MessageBoxA), F(ReadFile), F(RtlFillMemory), F(RtlMoveMemory), F(Sleep),
    F(VirtualAlloc), F(VirtualFree), F(VirtualProtect), F(WriteFile), F(lstrcatA), F(lstrcmpA), F(lstrcpyA),
    F(lstrlenA),
};
static void* own_import(const char* name) {
    for (const Import& item : imports)
        if (same(item.name, name)) return item.function;
    return nullptr;
}

// FreeArc's CLS callback: 0x1000 reads fully, 0x1400 once, 0x1800/0x1c00 write.
static int callback(void*, int operation, void* data, int size) {
    if (operation == 0x1000 || operation == 0x1400) {
        int done = 0;
        for (;;) {
            long got = SYS(3, input_fd, (char*)data + done, size - done);
            if (got < 0) return -1;
            done += got;
            if (operation != 0x1000 || !got || done >= size) return done;
        }
    }
    if (operation == 0x1800 || operation == 0x1c00) {
        for (int done = 0; done < size;) {
            long wrote = SYS(4, output_fd, (const char*)data + done, size - done);
            if (wrote == -12) continue;  // ENOMEM on 9p: retry
            if (wrote <= 0) return -1;
            done += wrote;
        }
        return size;
    }
    return -2;
}

static __attribute__((force_align_arg_pointer)) void run_guest(uint32_t* stack) {
    int argc = stack[0];
    char** argv = (char**)(stack + 1);
    if (argc != 4) die("usage: clsmsc CLS-MSC.dll INPUT OUTPUT");
    input_fd = SYS(5, argv[2], 0100000, 0);
    output_fd = SYS(5, argv[3], 01 | 0100 | 0200 | 0100000, 0600);  // must not exist
    if (input_fd < 0 || output_fd < 0) die("cannot open the streams");
    static uint32_t thread_block[1024];
    set_up_thread(thread_block);
    load_image(argv[1]);
    report_faults();
    typedef int __attribute__((stdcall)) (*Entry)(void*, uint32_t, void*);
    typedef int (*Main)(int, int (*)(void*, int, void*, int), void*);
    if (image.entry && !((Entry)(image.base + image.entry))(image.base, 1, nullptr)) die("DLL initialisation failed");
    Main run = (Main)find_export("ClsMain");
    if (!run) die("ClsMain is not exported");
    run(1, callback, nullptr);
    int result = run(4, callback, nullptr);  // decompress
    run(2, callback, nullptr);
    if (result) {
        put(2, "clsmsc: decoder error ");
        put_number(2, -result);
        put(2, "\n");
    }
    leave(result ? 2 : 0);
}

extern "C" __attribute__((force_align_arg_pointer)) void start(uint32_t* stack) { on_low_stack(run_guest, stack); }

__asm__(
    ".text\n"
    ".globl _start\n"
    "_start:\n"
    "  xorl %ebp, %ebp\n"
    "  movl %esp, %eax\n"
    "  andl $-16, %esp\n"
    "  subl $12, %esp\n"
    "  pushl %eax\n"
    "  call start\n");
