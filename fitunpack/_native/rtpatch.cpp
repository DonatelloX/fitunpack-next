// Run the installer's 32-bit RTPatch engine (patchw32.dll) on Linux.
//
//   rtpatch patchw32.dll GAME_DIR STAGE_DIR PACKAGE [OPTIONS]
//
// The DLL sees the game folder as C:\g through a copy-on-write overlay: GAME_DIR
// is only read, everything the patch writes lands in STAGE_DIR, and the caller
// verifies and publishes those files. No Windows program or Wine is involved;
// only the Win32 functions below exist. Calling any other import aborts.
#include "pe32.hpp"

// ------------------------------------------------------------------- overlay
static const size_t PATH_ROOM = 1024;
static char lower_root[PATH_ROOM];  // the installed game, never written
static char upper_root[PATH_ROOM];  // staged writes
static char current_directory[PATH_ROOM] = "g";  // below C:\, '/' separated
static DWORD last_error;

static bool stat_path(const char* path, Stat* out) { return SYS(195, path, out, 0) == 0; }
static bool is_directory(const Stat& s) { return (s.mode & 0170000) == 0040000; }

struct DirectoryEntry {
    uint64_t ino;
    int64_t offset;
    uint16_t length;
    uint8_t type;
    char name[1];
} __attribute__((packed));

// Calls visit(name) for each entry until it returns true.
template <class Visit>
static void list_directory(const char* path, Visit visit) {
    long fd = SYS(5, path, 0200000, 0);
    if (fd < 0) return;
    char buffer[4096];
    for (;;) {
        long used = SYS(220, fd, buffer, sizeof buffer);
        if (used <= 0) break;
        for (long at = 0; at < used;) {
            DirectoryEntry* entry = (DirectoryEntry*)(buffer + at);
            at += entry->length;
            if (same(entry->name, ".") || same(entry->name, "..")) continue;
            if (visit(entry->name)) {
                SYS(6, fd, 0, 0);
                return;
            }
        }
    }
    SYS(6, fd, 0, 0);
}

// Turn a guest path into a '/' separated path below C:\, resolving . and .. .
static bool virtual_path(const char* guest, char* out) {
    char joined[PATH_ROOM * 2];
    joined[0] = 0;
    if (guest[0] && guest[1] == ':') guest += 2;
    if (guest[0] != '\\' && guest[0] != '/') {
        copy_text(joined, current_directory, sizeof joined);
        add_text(joined, "/", sizeof joined);
    }
    add_text(joined, guest, sizeof joined);
    size_t n = 0;
    for (const char* p = joined; *p;) {
        while (*p == '\\' || *p == '/') ++p;
        const char* end = p;
        while (*end && *end != '\\' && *end != '/') ++end;
        size_t length = end - p;
        if (length == 2 && p[0] == '.' && p[1] == '.') {
            while (n && out[n - 1] != '/') --n;
            if (n) --n;
        } else if (length && !(length == 1 && p[0] == '.')) {
            if (n + length + 2 >= PATH_ROOM) return false;
            if (n) out[n++] = '/';
            memcpy(out + n, p, length);
            n += length;
        }
        p = end;
    }
    out[n] = 0;
    return true;
}

// Spell each component as it exists on disk in either layer (Windows ignores case).
static void canonical(char* path) {
    char done[PATH_ROOM] = "";
    for (char* p = path; *p;) {
        char* end = p;
        while (*end && *end != '/') ++end;
        char part[256];
        size_t length = end - p;
        if (length >= sizeof part) return;
        memcpy(part, p, length);
        part[length] = 0;
        const char* roots[2] = {upper_root, lower_root};
        char found[256] = "";
        for (int layer = 0; layer < 2 && !found[0]; ++layer) {
            // Only C:\g exists in the lower layer.
            char directory[PATH_ROOM * 2];
            if (layer == 0) {
                copy_text(directory, roots[0], sizeof directory);
                add_text(directory, "/", sizeof directory);
                add_text(directory, done, sizeof directory);
            } else {
                if (!(done[0] == 'g' && (done[1] == 0 || done[1] == '/'))) continue;
                copy_text(directory, roots[1], sizeof directory);
                add_text(directory, done + 1, sizeof directory);
            }
            list_directory(directory, [&](const char* name) {
                if (compare_nocase(name, part)) return false;
                copy_text(found, name, sizeof found);
                return true;
            });
        }
        if (found[0]) memcpy(p, found, length);
        if (done[0]) add_text(done, "/", sizeof done);
        add_text(done, found[0] ? found : part, sizeof done);
        p = *end ? end + 1 : end;
    }
}

struct Whiteout {
    char path[PATH_ROOM];
    Whiteout* next;
};
static Whiteout* whiteouts;
static Whiteout* find_whiteout(const char* path) {
    for (Whiteout* w = whiteouts; w; w = w->next)
        if (!compare_nocase(w->path, path)) return w;
    return nullptr;
}
static void hide(const char* path) {
    if (find_whiteout(path)) return;
    Whiteout* w = (Whiteout*)allocate(sizeof(Whiteout));
    copy_text(w->path, path, sizeof w->path);
    w->next = whiteouts;
    whiteouts = w;
}
static void unhide(const char* path) {
    for (Whiteout** w = &whiteouts; *w; w = &(*w)->next)
        if (!compare_nocase((*w)->path, path)) {
            *w = (*w)->next;
            return;
        }
}

static void upper_name(const char* path, char* out) {
    copy_text(out, upper_root, PATH_ROOM);
    add_text(out, "/", PATH_ROOM);
    add_text(out, path, PATH_ROOM);
}
static bool lower_name(const char* path, char* out) {
    if (!(path[0] == 'g' && (path[1] == 0 || path[1] == '/'))) return false;
    copy_text(out, lower_root, PATH_ROOM);
    add_text(out, path + 1, PATH_ROOM);
    return true;
}

struct Location {
    char virtual_name[PATH_ROOM];
    char real[PATH_ROOM];  // the file as currently visible
    Stat stat;
    bool exists, in_upper;
};

static bool locate(const char* guest, Location& at) {
    at.exists = at.in_upper = false;
    if (!guest || !virtual_path(guest, at.virtual_name)) return false;
    canonical(at.virtual_name);
    upper_name(at.virtual_name, at.real);
    if (stat_path(at.real, &at.stat)) return at.exists = at.in_upper = true, true;
    if (!find_whiteout(at.virtual_name) && lower_name(at.virtual_name, at.real) && stat_path(at.real, &at.stat)) {
        at.exists = true;
        return true;
    }
    upper_name(at.virtual_name, at.real);
    return true;
}

static void make_parents(const char* path) {
    char partial[PATH_ROOM];
    copy_text(partial, path, sizeof partial);
    for (size_t i = strlen(upper_root) + 1; partial[i]; ++i)
        if (partial[i] == '/') {
            partial[i] = 0;
            SYS(39, partial, 0700, 0);
            partial[i] = '/';
        }
}

static bool copy_file(const char* from, const char* to) {
    long in = SYS(5, from, 0, 0);
    if (in < 0) return false;
    long out = SYS(5, to, 01 | 0100 | 01000 | 0100000, 0600);
    bool good = out >= 0;
    static char buffer[1 << 18];
    while (good) {
        long got = SYS(3, in, buffer, sizeof buffer);
        if (got <= 0) {
            good = got == 0;
            break;
        }
        for (long done = 0; done < got;) {
            long wrote = SYS(4, out, buffer + done, got - done);
            if (wrote == -12) continue;  // ENOMEM on 9p: retry
            if (wrote <= 0) {
                good = false;
                break;
            }
            done += wrote;
        }
    }
    SYS(6, in, 0, 0);
    if (out >= 0) SYS(6, out, 0, 0);
    return good;
}

// Give at.real a writable copy in the upper layer.
static bool copy_up(Location& at, bool keep_contents) {
    if (at.in_upper) return true;
    char target[PATH_ROOM];
    upper_name(at.virtual_name, target);
    make_parents(target);
    if (at.exists && keep_contents) {
        if (is_directory(at.stat)) SYS(39, target, 0700, 0);
        else if (!copy_file(at.real, target)) return false;
    }
    copy_text(at.real, target, PATH_ROOM);
    at.in_upper = true;
    return true;
}

// ------------------------------------------------------------------- handles
enum Kind { FREE, FILE_HANDLE, MAPPING, FIND, OTHER };
struct Find;
struct Handle {
    Kind kind;
    int fd;
    DWORD protect, size;
    Find* find;
};
static Handle handles[512];
static HANDLE new_handle(Kind kind, int fd) {
    for (int i = 4; i < 512; ++i)
        if (handles[i].kind == FREE) {
            handles[i] = {kind, fd, 0, 0, nullptr};
            return (HANDLE)(i * 4);
        }
    die("out of handles");
}
static Handle* get_handle(HANDLE h) {
    uint32_t value = (uint32_t)h;
    if (value % 4 || value / 4 >= 512 || handles[value / 4].kind == FREE) {
        last_error = 6;
        return nullptr;
    }
    return &handles[value / 4];
}
static const HANDLE INVALID = (HANDLE)-1;

// ------------------------------------------------------------------- kernel32
WINAPI DWORD w_GetLastError() { return last_error; }
WINAPI void w_SetLastError(DWORD code) { last_error = code; }

WINAPI HANDLE w_CreateFileA(const char* name, DWORD access, DWORD, void*, DWORD disposition, DWORD, HANDLE) {
    Location at;
    if (!locate(name, at)) return last_error = 3, INVALID;
    bool write = access & (0x40000000u | 0x10000000u);
    if (disposition == 1 && at.exists) return last_error = 80, INVALID;
    if ((disposition == 3 || disposition == 5) && !at.exists) return last_error = 2, INVALID;
    if (at.exists && is_directory(at.stat)) return last_error = 5, INVALID;
    bool truncate = disposition == 2 || disposition == 5;
    int flags = 0100000;  // O_LARGEFILE
    if (write || truncate || !at.exists) {
        if (!copy_up(at, !truncate)) return last_error = 29, INVALID;
        unhide(at.virtual_name);
        flags |= 02 | 0100 | (truncate ? 01000 : 0);
    }
    long fd = SYS(5, at.real, flags, 0600);
    if (fd < 0) return last_error = fd == -2 ? 3 : 5, INVALID;
    last_error = 0;
    return new_handle(FILE_HANDLE, fd);
}

WINAPI HANDLE w_CreateFileW(const uint16_t* name, DWORD access, DWORD share, void* security,
                            DWORD disposition, DWORD flags, HANDLE model) {
    char narrow[PATH_ROOM];
    size_t i = 0;
    for (; name[i] && i + 1 < PATH_ROOM; ++i) narrow[i] = (char)name[i];
    narrow[i] = 0;
    return w_CreateFileA(narrow, access, share, security, disposition, flags, model);
}

static int fd_of(HANDLE h) {
    if ((uint32_t)h == 0xfffffff6u) return 0;  // STD_INPUT
    Handle* handle = get_handle(h);
    return handle && handle->kind == FILE_HANDLE ? handle->fd : -1;
}

WINAPI BOOL w_ReadFile(HANDLE h, void* buffer, DWORD size, DWORD* done, void* overlapped) {
    if (overlapped) die("overlapped read");
    int fd = fd_of(h);
    DWORD total = 0;
    while (fd >= 0 && total < size) {
        long got = SYS(3, fd, (char*)buffer + total, size - total);
        if (got == -12) continue;
        if (got < 0) return last_error = 30, 0;
        if (!got) break;
        total += got;
    }
    if (done) *done = total;
    return fd >= 0;
}
WINAPI BOOL w_WriteFile(HANDLE h, const void* buffer, DWORD size, DWORD* done, void* overlapped) {
    if (overlapped) die("overlapped write");
    int fd = fd_of(h);
    DWORD total = 0;
    while (fd >= 0 && total < size) {
        long wrote = SYS(4, fd, (const char*)buffer + total, size - total);
        if (wrote == -12) continue;
        if (wrote <= 0) return last_error = wrote == -28 ? 112 : 29, 0;
        total += wrote;
    }
    if (done) *done = total;
    return fd >= 0;
}
WINAPI DWORD w_SetFilePointer(HANDLE h, int32_t low, int32_t* high, DWORD method) {
    int fd = fd_of(h);
    if (fd < 0) return 0xffffffffu;
    uint32_t top = high ? *high : (low < 0 ? -1 : 0);
    uint64_t result;
    if (syscall6(140, fd, top, low, (long)&result, method, 0) < 0) return last_error = 131, 0xffffffffu;
    if (high) *high = result >> 32;
    last_error = 0;
    return (DWORD)result;
}
WINAPI BOOL w_SetEndOfFile(HANDLE h) {
    int fd = fd_of(h);
    uint64_t at;
    if (fd < 0 || syscall6(140, fd, 0, 0, (long)&at, 1, 0) < 0) return 0;
    return syscall6(194, fd, (uint32_t)at, (uint32_t)(at >> 32), 0, 0, 0) == 0;
}
WINAPI DWORD w_GetFileSize(HANDLE h, DWORD* high) {
    int fd = fd_of(h);
    Stat s;
    if (fd < 0 || SYS(197, fd, &s, 0)) return 0xffffffffu;
    if (high) *high = (uint64_t)s.size >> 32;
    last_error = 0;
    return (DWORD)s.size;
}
WINAPI DWORD w_GetFileType(HANDLE h) { return (uint32_t)h >= 0xfffffff4u ? 2 : 1; }
WINAPI BOOL w_FlushFileBuffers(HANDLE) { return 1; }

static void close_find(Handle& handle);
WINAPI BOOL w_CloseHandle(HANDLE h) {
    Handle* handle = get_handle(h);
    if (!handle) return 0;
    if (handle->kind == FILE_HANDLE) SYS(6, handle->fd, 0, 0);
    if (handle->kind == MAPPING && handle->fd >= 0) SYS(6, handle->fd, 0, 0);
    if (handle->kind == FIND) close_find(*handle);
    handle->kind = FREE;
    return 1;
}

WINAPI HANDLE w_CreateFileMappingA(HANDLE file, void*, DWORD protect, DWORD, DWORD size, const char*) {
    int fd = -1;
    if (file != INVALID) {
        int source = fd_of(file);
        if (source < 0) return nullptr;
        fd = SYS(41, source, 0, 0);
        if (!size) size = w_GetFileSize(file, nullptr);
        else if (protect == 4 && size > w_GetFileSize(file, nullptr)) syscall6(194, fd, size, 0, 0, 0, 0);
    }
    if (!size) return last_error = 1006, nullptr;
    HANDLE h = new_handle(MAPPING, fd);
    get_handle(h)->protect = protect;
    get_handle(h)->size = size;
    return h;
}
struct View {
    char* address;
    DWORD length;
};
static View views[64];
WINAPI void* w_MapViewOfFile(HANDLE h, DWORD access, DWORD high, DWORD low, DWORD length) {
    Handle* mapping = get_handle(h);
    if (!mapping || mapping->kind != MAPPING || high) return nullptr;
    if (!length) length = mapping->size - low;
    bool write = access & 2, copy = access == 1;
    int flags = mapping->fd < 0 ? 0x22 : write ? 0x01 : 0x02;
    void* result = map_memory(nullptr, length, write || copy || mapping->fd < 0 ? 3 : 1, flags, mapping->fd, low >> 12);
    if (!result) return last_error = 8, nullptr;
    for (View& view : views)
        if (!view.address) {
            view = {(char*)result, length};
            return result;
        }
    die("too many views");
}
WINAPI BOOL w_UnmapViewOfFile(void* address) {
    for (View& view : views)
        if (view.address == address) {
            SYS(91, view.address, view.length, 0);
            view.address = nullptr;
            return 1;
        }
    return 0;
}

static DWORD attributes_of(const Stat& s) { return is_directory(s) ? 0x10 : 0x80; }
static void file_time(uint32_t unix_time, void* out) {
    uint64_t ticks = ((uint64_t)unix_time + 11644473600ull) * 10000000ull;
    memcpy(out, &ticks, 8);
}

WINAPI DWORD w_GetFileAttributesA(const char* name) {
    Location at;
    if (!locate(name, at) || !at.exists) return last_error = 2, 0xffffffffu;
    return attributes_of(at.stat);
}
WINAPI BOOL w_SetFileAttributesA(const char* name, DWORD) {
    Location at;
    return locate(name, at) && at.exists;
}
WINAPI BOOL w_SetFileTime(HANDLE, const void*, const void*, const void*) { return 1; }

WINAPI BOOL w_DeleteFileA(const char* name) {
    Location at;
    if (!locate(name, at) || !at.exists || is_directory(at.stat)) return last_error = 2, 0;
    if (at.in_upper) SYS(10, at.real, 0, 0);
    hide(at.virtual_name);
    return 1;
}
static BOOL move(const char* from, const char* to, bool replace) {
    Location source, target;
    if (!locate(from, source) || !source.exists) return last_error = 2, 0;
    if (!locate(to, target)) return last_error = 3, 0;
    if (target.exists && !replace && compare_nocase(source.virtual_name, target.virtual_name))
        return last_error = 183, 0;
    if (is_directory(source.stat)) die("directory rename: ", from);
    if (!copy_up(source, true)) return last_error = 29, 0;
    char destination[PATH_ROOM];
    upper_name(target.virtual_name, destination);
    make_parents(destination);
    if (SYS(38, source.real, destination, 0)) return last_error = 5, 0;
    hide(source.virtual_name);
    unhide(target.virtual_name);
    return 1;
}
WINAPI BOOL w_MoveFileA(const char* from, const char* to) { return move(from, to, false); }
WINAPI BOOL w_MoveFileExA(const char* from, const char* to, DWORD flags) {
    if (!to) return w_DeleteFileA(from);
    return move(from, to, flags & 1);
}
WINAPI BOOL w_CopyFileA(const char* from, const char* to, BOOL fail_if_exists) {
    Location source, target;
    if (!locate(from, source) || !source.exists) return last_error = 2, 0;
    if (!locate(to, target) || (target.exists && fail_if_exists)) return last_error = 80, 0;
    char destination[PATH_ROOM];
    upper_name(target.virtual_name, destination);
    make_parents(destination);
    if (!copy_file(source.real, destination)) return last_error = 29, 0;
    unhide(target.virtual_name);
    return 1;
}
WINAPI BOOL w_CreateDirectoryA(const char* name, void*) {
    Location at;
    if (!locate(name, at)) return last_error = 3, 0;
    if (at.exists) return last_error = 183, 0;
    char target[PATH_ROOM];
    upper_name(at.virtual_name, target);
    make_parents(target);
    unhide(at.virtual_name);
    return SYS(39, target, 0700, 0) == 0;
}
WINAPI BOOL w_RemoveDirectoryA(const char* name) {
    Location at;
    if (!locate(name, at) || !at.exists) return 0;
    if (at.in_upper && SYS(40, at.real, 0, 0)) return last_error = 145, 0;
    hide(at.virtual_name);
    return 1;
}

struct FindData {
    DWORD attributes;
    uint8_t created[8], accessed[8], written[8];
    DWORD size_high, size_low, reserved[2];
    char name[260];
    char short_name[14];
};
struct Find {
    char directory[PATH_ROOM];  // virtual
    char pattern[260];
    char* names;  // 260 bytes each
    int count, next;
};
static bool wildcard(const char* pattern, const char* name) {
    if (!*pattern) return !*name;
    if (*pattern == '*') return wildcard(pattern + 1, name) || (*name && wildcard(pattern, name + 1));
    if (!*name) return same(pattern, ".*");
    return (*pattern == '?' || lower(*pattern) == lower(*name)) && wildcard(pattern + 1, name + 1);
}
static bool next_match(Find& find, FindData* data) {
    while (find.next < find.count) {
        const char* name = find.names + 260 * find.next++;
        char guest[PATH_ROOM] = "C:\\";
        add_text(guest, find.directory, sizeof guest);
        add_text(guest, "/", sizeof guest);
        add_text(guest, name, sizeof guest);
        Location at;
        if (!locate(guest, at) || !at.exists) continue;
        memset(data, 0, sizeof *data);
        data->attributes = attributes_of(at.stat);
        file_time(at.stat.mtime, data->written);
        file_time(at.stat.mtime, data->created);
        file_time(at.stat.atime, data->accessed);
        data->size_low = (DWORD)at.stat.size;
        data->size_high = (uint64_t)at.stat.size >> 32;
        copy_text(data->name, name, sizeof data->name);
        return true;
    }
    return false;
}
WINAPI HANDLE w_FindFirstFileA(const char* pattern, FindData* data) {
    char path[PATH_ROOM];
    if (!virtual_path(pattern, path)) return last_error = 3, INVALID;
    canonical(path);
    size_t cut = strlen(path);
    while (cut && path[cut - 1] != '/') --cut;
    Find* find = (Find*)allocate(sizeof(Find));
    copy_text(find->pattern, path + cut, sizeof find->pattern);
    path[cut ? cut - 1 : 0] = 0;
    copy_text(find->directory, path, sizeof find->directory);
    const int capacity = 4096;
    find->names = (char*)allocate(260 * capacity);
    find->count = find->next = 0;
    auto collect = [&](const char* name) {
        if (!wildcard(find->pattern, name)) return false;
        for (int i = 0; i < find->count; ++i)
            if (!compare_nocase(find->names + 260 * i, name)) return false;
        if (find->count == capacity) die("directory too large");
        copy_text(find->names + 260 * find->count++, name, 260);
        return false;
    };
    char real[PATH_ROOM];
    upper_name(find->directory, real);
    list_directory(real, collect);
    if (lower_name(find->directory, real)) list_directory(real, collect);
    HANDLE h = new_handle(FIND, -1);
    get_handle(h)->find = find;
    if (next_match(*find, data)) return h;
    w_CloseHandle(h);
    return last_error = 2, INVALID;
}
WINAPI BOOL w_FindNextFileA(HANDLE h, FindData* data) {
    Handle* handle = get_handle(h);
    if (!handle || handle->kind != FIND) return 0;
    if (next_match(*handle->find, data)) return 1;
    return last_error = 18, 0;
}
static void close_find(Handle& handle) {
    release(handle.find->names);
    release(handle.find);
}
WINAPI BOOL w_FindClose(HANDLE h) { return w_CloseHandle(h); }

static void guest_path(const char* virtual_name, char* out, size_t room) {
    copy_text(out, "C:\\", room);
    add_text(out, virtual_name, room);
    for (char* p = out; *p; ++p)
        if (*p == '/') *p = '\\';
}
static DWORD answer(const char* text, DWORD room, char* out) {
    DWORD length = strlen(text);
    if (length >= room) return length + 1;
    memcpy(out, text, length + 1);
    return length;
}
WINAPI DWORD w_GetFullPathNameA(const char* name, DWORD room, char* out, char** leaf) {
    char path[PATH_ROOM], full[PATH_ROOM + 4];
    if (!virtual_path(name, path)) return 0;
    guest_path(path, full, sizeof full);
    size_t length = strlen(name);
    if (length && (name[length - 1] == '\\' || name[length - 1] == '/') && path[0]) add_text(full, "\\", sizeof full);
    DWORD result = answer(full, room, out);
    if (leaf && result < room) {
        char* last = out + result;
        while (last > out && last[-1] != '\\') --last;
        *leaf = *last ? last : nullptr;
    }
    return result;
}
WINAPI DWORD w_GetShortPathNameA(const char* name, char* out, DWORD room) { return answer(name, room, out); }
WINAPI DWORD w_GetCurrentDirectoryA(DWORD room, char* out) {
    char full[PATH_ROOM + 4];
    guest_path(current_directory, full, sizeof full);
    return answer(full, room, out);
}
WINAPI BOOL w_SetCurrentDirectoryA(const char* name) {
    Location at;
    if (!locate(name, at) || !at.exists || !is_directory(at.stat)) return last_error = 3, 0;
    copy_text(current_directory, at.virtual_name, sizeof current_directory);
    return 1;
}
WINAPI DWORD w_GetTempPathA(DWORD room, char* out) { return answer("C:\\tmp\\", room, out); }
WINAPI DWORD w_GetWindowsDirectoryA(char* out, DWORD room) { return answer("C:\\windows", room, out); }
WINAPI DWORD w_GetSystemDirectoryA(char* out, DWORD room) { return answer("C:\\windows\\system32", room, out); }
WINAPI DWORD w_GetDriveTypeA(const char*) { return 3; }
WINAPI DWORD w_GetLogicalDrives() { return 4; }
WINAPI BOOL w_GetDiskFreeSpaceA(const char*, DWORD* sectors, DWORD* bytes, DWORD* free, DWORD* total) {
    // Report 64 GiB free; the caller checks the real disk before starting.
    if (sectors) *sectors = 8;
    if (bytes) *bytes = 512;
    if (free) *free = 1u << 24;
    if (total) *total = 1u << 25;
    return 1;
}
WINAPI BOOL w_GetVolumeInformationA(const char*, char* name, DWORD name_room, DWORD* serial, DWORD* component,
                                    DWORD* flags, char* system, DWORD system_room) {
    if (name && name_room) *name = 0;
    if (serial) *serial = 1;
    if (component) *component = 255;
    if (flags) *flags = 3;
    if (system) answer("NTFS", system_room, system);
    return 1;
}

WINAPI void* w_VirtualAlloc(void* address, DWORD size, DWORD type, DWORD) {
    if (address && !(type & 0x2000)) return address;  // commit inside a reservation
    void* result = address ? nullptr : reserve_memory(size);
    if (!result) last_error = 8;
    return result;
}
WINAPI BOOL w_VirtualFree(void* address, DWORD size, DWORD type) {
    if (type & 0x8000) return release_memory(address);
    uint32_t first = (uint32_t)address & ~4095u, last = ((uint32_t)address + size + 4095) & ~4095u;
    SYS(219, first, last - first, 4);  // MADV_DONTNEED: a later commit reads zeros
    return 1;
}
WINAPI void* w_GlobalAlloc(DWORD, DWORD size) { return allocate(size); }
WINAPI void* w_GlobalFree(void* block) { return release(block), nullptr; }
WINAPI void* w_LocalAlloc(DWORD, DWORD size) { return allocate(size); }
WINAPI void* w_LocalFree(void* block) { return release(block), nullptr; }

WINAPI DWORD w_GetVersion() { return 0xc0000a04; }  // 4.10: keeps the engine on the ANSI file APIs
WINAPI DWORD w_GetACP() { return 1252; }
WINAPI DWORD w_GetOEMCP() { return 437; }
WINAPI BOOL w_GetCPInfo(DWORD, uint8_t* info) {
    memset(info, 0, 18);
    info[0] = 1;
    info[4] = '?';
    return 1;
}
static char command_line[] = "rtpatch.exe";
static char environment[] = "TEMP=C:\\tmp\0";
WINAPI char* w_GetCommandLineA() { return command_line; }
WINAPI char* w_GetEnvironmentStrings() { return environment; }
WINAPI BOOL w_SetEnvironmentVariableA(const char*, const char*) { return 1; }
WINAPI void w_GetStartupInfoA(uint8_t* info) {
    memset(info, 0, 68);
    info[0] = 68;
}
WINAPI HANDLE w_GetStdHandle(DWORD which) { return (HANDLE)which; }
WINAPI BOOL w_SetStdHandle(DWORD, HANDLE) { return 1; }
WINAPI DWORD w_SetErrorMode(DWORD) { return 0; }
WINAPI void w_SetFileApisToANSI() {}
WINAPI void w_SetFileApisToOEM() {}
WINAPI BOOL w_AreFileApisANSI() { return 1; }
WINAPI DWORD w_GetCurrentProcessId() { return 1; }
WINAPI HANDLE w_GetCurrentProcess() { return (HANDLE)-1; }
WINAPI HANDLE w_GetCurrentThread() { return (HANDLE)-2; }
WINAPI void w_ExitProcess(DWORD status) { leave(status ? 2 : 0); }
WINAPI HANDLE w_CreateMutexA(void*, BOOL, const char*) { return new_handle(OTHER, -1); }
WINAPI BOOL w_ReleaseMutex(HANDLE) { return 1; }
WINAPI DWORD w_WaitForSingleObject(HANDLE, DWORD) { return 0; }
WINAPI int w_MulDiv(int a, int b, int c) {
    if (!c) return -1;
    int64_t product = (int64_t)a * b;
    int quotient, remainder;
    __asm__("idivl %4"
            : "=a"(quotient), "=d"(remainder)
            : "a"((int)product), "d"((int)(product >> 32)), "rm"(c));
    return quotient;
}
WINAPI int w_lstrlenA(const char* s) { return s ? strlen(s) : 0; }
WINAPI int w_lstrcmpiA(const char* a, const char* b) { return compare_nocase(a, b); }

struct SystemTime {
    uint16_t year, month, weekday, day, hour, minute, second, millisecond;
};
static void epoch_to_fields(uint32_t seconds, SystemTime* out) {
    uint32_t days = seconds / 86400, rest = seconds % 86400;
    out->weekday = (days + 4) % 7;
    uint32_t year = 1970;
    auto leap = [](uint32_t y) { return (y % 4 == 0 && y % 100) || y % 400 == 0; };
    while (days >= (leap(year) ? 366u : 365u)) days -= leap(year++) ? 366 : 365;
    static const uint8_t lengths[12] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    uint32_t month = 0;
    for (;; ++month) {
        uint32_t length = lengths[month] + (month == 1 && leap(year));
        if (days < length) break;
        days -= length;
    }
    out->year = year;
    out->month = month + 1;
    out->day = days + 1;
    out->hour = rest / 3600;
    out->minute = rest / 60 % 60;
    out->second = rest % 60;
    out->millisecond = 0;
}
static uint32_t now() { return SYS(13, 0, 0, 0); }
WINAPI void w_GetSystemTime(SystemTime* out) { epoch_to_fields(now(), out); }
WINAPI void w_GetLocalTime(SystemTime* out) { epoch_to_fields(now(), out); }
static uint32_t ticks_to_epoch(const void* time) {
    uint32_t low, high;
    memcpy(&low, time, 4);
    memcpy(&high, (const char*)time + 4, 4);
    uint32_t seconds, remainder;
    if (high >= 10000000) return 0;
    __asm__("divl %4" : "=a"(seconds), "=d"(remainder) : "a"(low), "d"(high), "rm"(10000000u));
    (void)remainder;
    uint64_t wide = ((uint64_t)(high / 10000000) << 32) | seconds;
    return wide > 11644473600ull ? (uint32_t)(wide - 11644473600ull) : 0;
}
WINAPI BOOL w_FileTimeToSystemTime(const void* time, SystemTime* out) {
    epoch_to_fields(ticks_to_epoch(time), out);
    return 1;
}
WINAPI BOOL w_FileTimeToLocalFileTime(const void* in, void* out) { return memcpy(out, in, 8), 1; }
WINAPI BOOL w_LocalFileTimeToFileTime(const void* in, void* out) { return memcpy(out, in, 8), 1; }
WINAPI BOOL w_SystemTimeToFileTime(const SystemTime*, void* out) { return file_time(now(), out), 1; }
WINAPI DWORD w_GetTimeZoneInformation(void* info) { return memset(info, 0, 172), 0; }

WINAPI DWORD w_GetProfileStringA(const char*, const char*, const char* fallback, char* out, DWORD room) {
    copy_text(out, fallback ? fallback : "", room);
    return strlen(out);
}
WINAPI DWORD w_GetPrivateProfileStringA(const char*, const char*, const char* fallback, char* out, DWORD room,
                                        const char*) {
    copy_text(out, fallback ? fallback : "", room);
    return strlen(out);
}
WINAPI HANDLE w_FindResourceA(HANDLE, const char*, const char*) { return nullptr; }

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

// Just enough of printf for the engine's messages: %[-0][width][.n][l](s|c|d|u|x|X|%).
static int format(char* out, const char* in, va_list args) {
    char* start = out;
    char* limit = out + 1023;
    while (*in && out < limit) {
        if (*in != '%') {
            *out++ = *in++;
            continue;
        }
        ++in;
        bool left = false;
        char pad = ' ';
        for (; *in == '-' || *in == '0' || *in == '#'; ++in) {
            if (*in == '-') left = true;
            else if (*in == '0') pad = '0';
        }
        int width = 0, precision = -1;
        while (*in >= '0' && *in <= '9') width = width * 10 + *in++ - '0';
        if (*in == '.')
            for (precision = 0, ++in; *in >= '0' && *in <= '9';) precision = precision * 10 + *in++ - '0';
        while (*in == 'l' || *in == 'h') ++in;
        char number[16];
        const char* text = number;
        int length = 0;
        char type = *in++;
        if (type == 's') {
            text = va_arg(args, const char*);
            if (!text) text = "(null)";
            length = strlen(text);
            if (precision >= 0 && length > precision) length = precision;
        } else if (type == 'c') {
            number[0] = (char)va_arg(args, int);
            length = 1;
        } else if (type == 'd' || type == 'i' || type == 'u' || type == 'x' || type == 'X') {
            uint32_t value = va_arg(args, uint32_t);
            bool negative = (type == 'd' || type == 'i') && (int32_t)value < 0;
            if (negative) value = -value;
            uint32_t base = type == 'x' || type == 'X' ? 16 : 10;
            int at = 16;
            do number[--at] = (type == 'X' ? "0123456789ABCDEF" : "0123456789abcdef")[value % base];
            while (value /= base);
            if (negative) number[--at] = '-';
            text = number + at;
            length = 16 - at;
        } else {
            number[0] = type;
            length = 1;
        }
        for (int i = length; !left && i < width && out < limit; ++i) *out++ = pad;
        for (int i = 0; i < length && out < limit; ++i) *out++ = text[i];
        for (int i = length; left && i < width && out < limit; ++i) *out++ = ' ';
    }
    *out = 0;
    return out - start;
}

// --------------------------------------------------------- user32 and others
extern "C" int w_wsprintfA(char* out, const char* text, ...) {
    va_list args;
    va_start(args, text);
    int result = format(out, text, args);
    va_end(args);
    return result;
}
WINAPI int w_wvsprintfA(char* out, const char* text, va_list args) { return format(out, text, args); }
WINAPI int w_LoadStringA(HANDLE, DWORD, char* out, int room) {
    if (room > 0) *out = 0;
    return 0;
}
WINAPI int w_MessageBoxA(HANDLE, const char* text, const char*, DWORD) {
    put(2, "rtpatch: ");
    put(2, text ? text : "");
    put(2, "\n");
    return 2;  // IDCANCEL
}
WINAPI BOOL w_OemToCharA(const char* in, char* out) { return memmove(out, in, strlen(in) + 1), 1; }
WINAPI BOOL w_CharToOemA(const char* in, char* out) { return memmove(out, in, strlen(in) + 1), 1; }
WINAPI BOOL w_PeekMessageA(void*, HANDLE, DWORD, DWORD, DWORD) { return 0; }
WINAPI BOOL w_TranslateMessage(const void*) { return 0; }
WINAPI long w_DispatchMessageA(const void*) { return 0; }
WINAPI long w_CoInitialize(void*) { return 0; }
WINAPI void w_CoUninitialize() {}
// No registry: every lookup reports "not found".
WINAPI long w_RegCloseKey(HANDLE) { return 0; }
WINAPI long w_RegOpenKeyExA(HANDLE, const char*, DWORD, DWORD, HANDLE*) { return 2; }
WINAPI long w_RegQueryValueExA(HANDLE, const char*, DWORD*, DWORD*, uint8_t*, DWORD*) { return 2; }

// No security tokens or version resources either.
WINAPI BOOL w_OpenThreadToken(HANDLE, DWORD, BOOL, HANDLE*) { return last_error = 1008, 0; }
WINAPI BOOL w_OpenProcessToken(HANDLE, DWORD, HANDLE*) { return last_error = 5, 0; }

WINAPI void w_GetSystemInfo(DWORD* info) {
    memset(info, 0, 36);
    info[1] = 4096;        // page size
    info[2] = 0x10000;     // lowest application address
    info[3] = 0x7ffeffff;  // highest
    info[4] = 1;           // processor mask
    info[5] = 1;           // processors
    info[6] = 586;
    info[7] = 0x10000;     // allocation granularity
}

struct Import {
    const char* name;
    void* function;
};
#define F(name) {#name, (void*)w_##name}
static const Import imports[] = {
    F(AreFileApisANSI), F(CharToOemA), F(CloseHandle), F(CoInitialize), F(CoUninitialize), F(CopyFileA),
    F(CreateDirectoryA), F(CreateFileA), F(CreateFileMappingA), F(CreateFileW), F(CreateMutexA), F(DeleteFileA),
    F(DispatchMessageA), F(ExitProcess), F(FileTimeToLocalFileTime), F(FileTimeToSystemTime), F(FindClose),
    F(FindFirstFileA), F(FindNextFileA), F(FindResourceA), F(FlushFileBuffers), F(GetACP), F(GetCPInfo),
    F(GetCommandLineA), F(GetCurrentDirectoryA), F(GetCurrentProcess), F(GetCurrentProcessId),
    F(GetCurrentThread), F(GetDiskFreeSpaceA), F(GetDriveTypeA), F(GetEnvironmentStrings),
    F(GetFileAttributesA), F(GetFileSize), F(GetFileType), F(GetFullPathNameA), F(GetLastError),
    F(GetLocalTime), F(GetLogicalDrives), F(GetOEMCP), F(GetPrivateProfileStringA), F(GetProfileStringA),
    F(GetShortPathNameA), F(GetStartupInfoA), F(GetStdHandle), F(GetSystemDirectoryA), F(GetSystemInfo), F(GetSystemTime),
    F(GetTempPathA), F(GetTimeZoneInformation), F(GetVersion), F(GetVolumeInformationA),
    F(GetWindowsDirectoryA), F(GlobalAlloc), F(GlobalFree), F(LoadStringA), F(LocalAlloc),
    F(LocalFileTimeToFileTime), F(LocalFree), F(MapViewOfFile), F(MessageBoxA), F(MoveFileA), F(MoveFileExA),
    F(MulDiv), F(MultiByteToWideChar), F(OemToCharA), F(OpenProcessToken), F(OpenThreadToken), F(PeekMessageA), F(ReadFile), F(RaiseException), F(RegCloseKey),
    F(RegOpenKeyExA), F(RegQueryValueExA), F(ReleaseMutex), F(RemoveDirectoryA), F(RtlUnwind), F(SetCurrentDirectoryA),
    F(SetEndOfFile), F(SetEnvironmentVariableA), F(SetErrorMode), F(SetFileApisToANSI), F(SetFileApisToOEM),
    F(SetFileAttributesA), F(SetFilePointer), F(SetFileTime), F(SetLastError), F(SetStdHandle),
    F(SystemTimeToFileTime), F(TranslateMessage), F(UnmapViewOfFile), F(VirtualAlloc), F(VirtualFree),
    F(WaitForSingleObject), F(WideCharToMultiByte), F(WriteFile), F(lstrcmpiA), F(lstrlenA), F(wsprintfA),
    F(wvsprintfA),
};

const char program_name[] = "rtpatch";
const char module_path[] = "C:\\tmp\\patchw32.dll";
static void* own_import(const char* name) {
    for (const Import& item : imports)
        if (same(item.name, name)) return item.function;
    return nullptr;
}

static int failed;
WINAPI void* callback(uint32_t id, void* parameter) {
    static char reply[1024];
    // Small values are numbers (progress); pointers carry the engine's messages.
    const unsigned char* text = (const unsigned char*)parameter;
    // Message 5 is the progress counter.
    if (id != 5 && (uint32_t)parameter > 0x10000 && text[0] >= ' ' && text[0] < 127) {
        put(2, "rtpatch[");
        put_number(2, id);
        put(2, "]: ");
        put(2, (const char*)text);
        put(2, "\n");
    }
    return reply;
}

static __attribute__((force_align_arg_pointer)) void run_guest(uint32_t* stack) {
    int argc = stack[0];
    char** argv = (char**)(stack + 1);
    if (argc < 5) die("usage: rtpatch patchw32.dll GAME_DIR STAGE_DIR PACKAGE [OPTIONS]");
    copy_text(lower_root, argv[2], sizeof lower_root);
    copy_text(upper_root, argv[3], sizeof upper_root);
    char directory[PATH_ROOM];
    upper_name("g", directory);
    SYS(39, directory, 0700, 0);
    upper_name("tmp", directory);
    SYS(39, directory, 0700, 0);
    static uint32_t thread_block[1024];
    set_up_thread(thread_block);
    load_image(argv[1]);
    report_faults();
    typedef int __attribute__((stdcall)) (*Entry)(void*, uint32_t, void*);
    typedef int __attribute__((stdcall)) (*Apply)(const char*, void*, int);
    if (image.entry && !((Entry)(image.base + image.entry))(image.base, 1, nullptr)) die("DLL initialisation failed");
    Apply apply = (Apply)find_export("RTPatchApply32@12");
    if (!apply) die("RTPatchApply32 is not exported");
    static char arguments[PATH_ROOM];
    if (argc > 5) {
        copy_text(arguments, argv[5], sizeof arguments);
        add_text(arguments, " ", sizeof arguments);
    }
    add_text(arguments, "\"", sizeof arguments);
    add_text(arguments, argv[4], sizeof arguments);
    add_text(arguments, "\"", sizeof arguments);
    current_directory[1] = 0;
    // The package lives beside the files it patches: start in its folder.
    size_t cut = strlen(argv[4]);
    while (cut && argv[4][cut - 1] != '\\') --cut;
    if (cut) {
        add_text(current_directory, "/", sizeof current_directory);
        copy_text(current_directory + 2, argv[4], cut);
        for (char* p = current_directory; *p; ++p)
            if (*p == '\\') *p = '/';
        arguments[0] = 0;
        if (argc > 5) copy_text(arguments, argv[5], sizeof arguments), add_text(arguments, " ", sizeof arguments);
        add_text(arguments, argv[4] + cut, sizeof arguments);
    }
    int result = apply(arguments, (void*)callback, 1);
    for (Whiteout* w = whiteouts; w; w = w->next) {
        put(1, "deleted ");
        put(1, w->path);
        put(1, "\n");
    }
    put(1, "result ");
    put_number(1, result);
    put(1, "\n");
    leave(result || failed ? 1 : 0);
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
