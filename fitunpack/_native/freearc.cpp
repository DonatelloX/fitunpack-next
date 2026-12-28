// Command line worker around the original FreeArc compression library.
//
// Built against an external FreeArc checkout by native/build-freearc.sh. Only
// plain codecs are linked: no external programs, plug-ins or encryption.
// Compile with FREEARC_DECOMPRESS_ONLY for the installed decoder. Without it
// the program also offers "encode", which produces independent test fixtures.
#include "Compression/Compression.h"
#ifdef FREEARC_DECOMPRESS_ONLY
// The LZMA encoder brings these primitives in; 4x4 needs them in any build.
extern "C" {
#include "Compression/LZMA2/C/Threads.c"
}
#endif

#include <cstdint>
#include <cstring>
#include <cerrno>
#include <csignal>
#include <cstddef>
#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <string>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>
#include <vector>

namespace {

constexpr int API_VERSION = 1;
enum { DONE_OK = 0, FAILED = 1, USAGE = 2, UNSUPPORTED = 3 };
const char* const METHODS[] = {
    "4x4", "dict", "exe", "grzip", "lzma", "lzp", "mm", "rep", "tor",
#ifdef WITH_PPMD
    "ppmd",
#endif
};

struct Job {
    FILE *input = nullptr, *output = nullptr;
    std::uint64_t left = 0, limit = 0, read = 0, written = 0;
    bool overflow = false;
};

// 4x4 reads and writes from different threads, but never two of the same kind.
int transfer(const char* what, void* data, int size, void* context) {
    Job& job = *static_cast<Job*>(context);
    if (!std::strcmp(what, "read")) {
        if (size < 0) return FREEARC_ERRCODE_READ;
        const size_t wanted = std::uint64_t(size) < job.left ? size : size_t(job.left);
        const size_t count = std::fread(data, 1, wanted, job.input);
        if (count != wanted) return FREEARC_ERRCODE_READ;
        job.left -= count;
        job.read += count;
        return int(count);
    }
    if (!std::strcmp(what, "write")) {
        if (size < 0 || std::uint64_t(size) > job.limit - job.written) {
            job.overflow = true;
            return FREEARC_ERRCODE_WRITE;
        }
        if (std::fwrite(data, 1, size, job.output) != size_t(size)) return FREEARC_ERRCODE_WRITE;
        job.written += size;
        return size;
    }
    return FREEARC_ERRCODE_NOT_IMPLEMENTED;
}

bool known(const std::string& name) {
    for (const char* method : METHODS) if (name == method) return true;
    return false;
}

// Accept exactly the characters of a method string and a name from the list.
bool valid(const std::string& method) {
    if (method.empty() || method.size() >= MAX_METHOD_STRLEN) return false;
    for (char c : method)
        if (!std::isalnum(static_cast<unsigned char>(c)) && !std::strchr(":.=*%-", c)) return false;
    return known(method.substr(0, method.find(':')));
}

int fail(int code, const std::string& message) {
    std::fprintf(stderr, "error: %s\n", message.c_str());
    return code;
}

const char* describe(int code) {
    switch (code) {
    case FREEARC_ERRCODE_INVALID_COMPRESSOR: return "invalid method or parameters";
    case FREEARC_ERRCODE_NOT_ENOUGH_MEMORY: return "not enough memory";
    case FREEARC_ERRCODE_READ: return "truncated input";
    case FREEARC_ERRCODE_WRITE: return "cannot write the output";
    case FREEARC_ERRCODE_BAD_COMPRESSED_DATA: return "invalid compressed data";
    case FREEARC_ERRCODE_NOT_IMPLEMENTED: return "feature not implemented";
    default: return "decoder error";
    }
}

bool number(const char* text, std::uint64_t& value) {
    char* end;
    if (!std::isdigit(static_cast<unsigned char>(*text))) return false;
    errno = 0;
    value = std::strtoull(text, &end, 10);
    return !errno && !*end;
}

// Leave the decoder only memory, threads and the two files that are already open.
bool restrict_process() {
#if defined(__x86_64__)
    const std::uint32_t architecture = AUDIT_ARCH_X86_64;
#elif defined(__aarch64__)
    const std::uint32_t architecture = AUDIT_ARCH_AARCH64;
#elif defined(__i386__)
    const std::uint32_t architecture = AUDIT_ARCH_I386;
#endif
    const int allowed[] = {
        SYS_read, SYS_readv, SYS_write, SYS_writev, SYS_lseek, SYS_close, SYS_fstat,
        SYS_mmap, SYS_munmap, SYS_mremap, SYS_mprotect, SYS_madvise, SYS_brk,
        SYS_futex, SYS_clone, SYS_clone3, SYS_set_robust_list, SYS_rseq, SYS_sched_yield,
        SYS_gettid, SYS_getpid, SYS_tgkill, SYS_rt_sigaction, SYS_rt_sigprocmask, SYS_rt_sigreturn,
        SYS_clock_gettime, SYS_clock_nanosleep, SYS_nanosleep, SYS_gettimeofday, SYS_getrusage,
        SYS_restart_syscall, SYS_exit, SYS_exit_group,
#if defined(__i386__)
        SYS_mmap2, SYS__llseek, SYS_fstat64, SYS_clock_gettime64, SYS_futex_time64,
#endif
    };
    std::vector<sock_filter> code = {
        BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(seccomp_data, arch)),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, architecture, 1, 0),
        BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS),
        BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(seccomp_data, nr)),
    };
    for (int call : allowed) {
        code.push_back(BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, std::uint32_t(call), 0, 1));
        code.push_back(BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW));
    }
    code.push_back(BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ERRNO | EPERM));
    const sock_fprog program = {static_cast<unsigned short>(code.size()), code.data()};
    return !prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)
        && !prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &program);
}

// Wait for the decoder. A damaged 4x4 stream can leave its threads waiting for
// each other, so stop a child that uses no processor time. Polls are counted
// instead of seconds: a pause stops this process too.
int supervise(pid_t child, int idle_limit) {
    clockid_t clock;
    timespec used = {}, last = {};
    const bool timed = !clock_getcpuclockid(child, &clock);
    for (int idle = 0;;) {
        int status;
        const pid_t done = waitpid(child, &status, WNOHANG);
        if (done == child) return status;
        if (done < 0 && errno != EINTR) return -1;
        usleep(idle ? 1000000 : 20000);
        if (!timed || clock_gettime(clock, &used)) continue;
        const bool busy = used.tv_sec != last.tv_sec || used.tv_nsec != last.tv_nsec;
        last = used;
        idle = busy ? 0 : idle + 1;
        if (idle > idle_limit) kill(child, SIGKILL);
    }
}

int capabilities() {
    std::printf("{\"worker\": \"fitunpack-freearc\", \"api_version\": %d, \"revision\": \"%s\", \"encoder\": %s, \"methods\": [",
                API_VERSION, FREEARC_REVISION,
#ifdef FREEARC_DECOMPRESS_ONLY
                "false"
#else
                "true"
#endif
    );
    for (size_t i = 0; i < sizeof METHODS / sizeof *METHODS; i++)
        std::printf("%s\"%s\"", i ? ", " : "", METHODS[i]);
    std::puts("]}");
    return DONE_OK;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc == 2 && !std::strcmp(argv[1], "capabilities")) return capabilities();
    const std::string action = argc > 1 ? argv[1] : "";
    bool encode = false;
#ifndef FREEARC_DECOMPRESS_ONLY
    encode = action == "encode";
#endif
    if (argc < 5 || (!encode && action != "decode") || argc % 2 == 0)
        return fail(USAGE, "usage: fitunpack-freearc decode METHOD INPUT OUTPUT --max-size N "
                           "[--offset N] [--length N] [--memory-limit N] "
                           "[--idle-limit SECONDS] [--no-sandbox 1]");
    const std::string method = argv[2];
    std::uint64_t offset = 0, length = UINT64_MAX, limit = 0, memory = std::uint64_t(4) << 30;
    bool bounded = encode;
    std::uint64_t idle_limit = 300, unrestricted = 0;
    if (encode) limit = UINT64_MAX;
    for (int i = 5; i < argc; i += 2) {
        std::uint64_t value;
        if (!number(argv[i + 1], value)) return fail(USAGE, std::string(argv[i]) + " needs a byte count");
        if (!std::strcmp(argv[i], "--offset")) offset = value;
        else if (!std::strcmp(argv[i], "--length")) length = value;
        else if (!std::strcmp(argv[i], "--memory-limit")) memory = value;
        else if (!std::strcmp(argv[i], "--idle-limit")) idle_limit = value;
        else if (!std::strcmp(argv[i], "--no-sandbox")) unrestricted = value;
        else if (!std::strcmp(argv[i], "--max-size")) limit = value, bounded = true;
        else return fail(USAGE, std::string("unknown option ") + argv[i]);
    }
    if (!bounded) return fail(USAGE, "--max-size is required");
    if (!valid(method)) return fail(UNSUPPORTED, "unsupported: method " + method);

    // The library predates hostile input: bound what a damaged stream can take.
    if (memory) {
        const rlimit space = {rlim_t(memory), rlim_t(memory)};
        if (setrlimit(RLIMIT_AS, &space)) return fail(FAILED, "cannot set the memory limit");
    }
    const rlimit none = {0, 0};
    setrlimit(RLIMIT_CORE, &none);

    Job job;
    job.input = std::fopen(argv[3], "rb");
    if (!job.input || fseeko(job.input, 0, SEEK_END)) return fail(FAILED, "cannot open the input");
    const std::uint64_t size = ftello(job.input);
    if (offset > size || (length != UINT64_MAX && length > size - offset))
        return fail(FAILED, "the requested span is beyond the input");
    job.left = length == UINT64_MAX ? size - offset : length;
    job.limit = limit;
    if (fseeko(job.input, offset, SEEK_SET)) return fail(FAILED, "cannot seek in the input");
    job.output = std::fopen(argv[4], "wbx");
    if (!job.output) return fail(FAILED, "cannot create a new output file");

    const pid_t parent = getpid(), child = fork();
    if (child < 0) return unlink(argv[4]), fail(FAILED, "cannot start the decoder process");
    if (child) {
        std::fclose(job.output);
        const int status = supervise(child, int(idle_limit < 86400 ? idle_limit : 86400));
        if (status == 0) return DONE_OK;
        unlink(argv[4]);
        if (WIFEXITED(status)) return WEXITSTATUS(status);
        return fail(FAILED, method + ": the decoder stopped on signal " + std::to_string(WTERMSIG(status)));
    }
    prctl(PR_SET_PDEATHSIG, SIGKILL);
    if (getppid() != parent) _exit(FAILED);
    if (!encode && !unrestricted && !restrict_process())
        return fail(FAILED, "cannot restrict the decoder process");

    char name[MAX_METHOD_STRLEN];
    std::strcpy(name, method.c_str());
    int code;
#ifndef FREEARC_DECOMPRESS_ONLY
    if (encode) code = Compress(name, transfer, &job);
    else
#endif
    code = Decompress(name, transfer, &job);
    const bool closed = !std::fclose(job.output);
    if (code == FREEARC_ERRCODE_INVALID_COMPRESSOR)
        return fail(UNSUPPORTED, "unsupported: " + method + ": " + describe(code));
    if (code < 0 || !closed)
        return fail(FAILED, method + ": " + (job.overflow ? "output exceeds its declared size"
                                             : code < 0 ? describe(code) : "cannot write the output"));
    std::printf("{\"method\": \"%s\", \"read\": %llu, \"size\": %llu}\n", method.c_str(),
                (unsigned long long)job.read, (unsigned long long)job.written);
    return DONE_OK;
}
