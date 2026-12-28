// Native callback checks only: never load or execute the codec image.
#define main magic2_program_main
#include "magic2.cpp"
#undef main
#include <cassert>
#include <csignal>
#include <sys/wait.h>

static unsigned MS signal_from_worker(void* event) {
    set_event(event);
    return 0;
}

int main() {
    ::alarm(10);
    void* automatic = create_event(nullptr, 0, 0, nullptr);
    void* manual = create_event(nullptr, 1, 0, nullptr);
    assert(wait_single(automatic, 0) == 258);
    set_event(automatic);
    assert(wait_single(automatic, 0) == 0);
    assert(wait_single(automatic, 0) == 258);
    set_event(manual);
    assert(wait_single(manual, 0) == 0 && wait_single(manual, 0) == 0);
    void* pair[]{automatic, manual};
    assert(wait_multiple(2, pair, 0, 0) == 1);
    assert(wait_multiple(2, pair, 1, 0) == 258);
    set_event(automatic);
    assert(wait_multiple(2, pair, 1, 0) == 0);
    assert(wait_single(automatic, 0) == 258 && wait_single(manual, 0) == 0);
    unsigned id = 0;
    void* thread = create_thread(nullptr, 0, signal_from_worker, automatic, 0, &id);
    assert(id && wait_single(automatic, 1000) == 0);
    assert(wait_single(thread, 1000) == 0 && wait_single(thread, 0) == 0);
    close_handle(thread); close_handle(automatic); close_handle(manual);

    int section;
    initialize_critical(&section);
    enter_critical(&section); enter_critical(&section);
    leave_critical(&section); leave_critical(&section); delete_critical(&section);
    auto heap = process_heap();
    auto p = static_cast<unsigned char*>(heap_alloc(heap, 8, 17));
    for (int i = 0; i < 17; ++i) assert(p[i] == 0);
    p[0] = 42;
    p = static_cast<unsigned char*>(heap_realloc(heap, 8, p, 41));
    assert(p[0] == 42 && p[40] == 0 && heap_size(heap, 0, p) == 41);
    const auto heap_bytes = allocated;
    assert(!virtual_free(p, 0, 0x8000) && get_error() == 487);
    assert(allocated == heap_bytes && heap_size(heap, 0, p) == 41 && p[0] == 42);
    assert(!heap_free(nullptr, 0, p) && get_error() == 6);
    assert(!heap_free(heap, 8, p) && get_error() == 87);
    assert(allocated == heap_bytes && heap_size(heap, 0, p) == 41);
    assert(heap_free(heap, 0, p));
    assert(!heap_free(heap, 0, p) && get_error() == 487);
    assert(heap_free(heap, 0, nullptr));
    auto vm = static_cast<unsigned char*>(virtual_alloc(nullptr, 4097, 0x3000, 4));
    assert(vm[0] == 0 && vm[4096] == 0);
    const auto vm_bytes = allocated;
    assert(!virtual_free(nullptr, 0, 0x8000) && get_error() == 487);
    assert(!virtual_free(vm + 4096, 0, 0x8000) && get_error() == 487);
    assert(!heap_free(heap, 0, vm) && get_error() == 487);
    assert(!virtual_free(vm, 4096, 0x8000) && get_error() == 87);
    assert(!virtual_free(vm, 0, 0) && get_error() == 87);
    assert(!virtual_free(vm, 0, 0x4000) && get_error() == 50);
    assert(allocated == vm_bytes && allocations.at(vm).virtual_memory);
    vm[0] = 17; vm[4096] = 19; // Failed frees must leave the whole mapping usable.
    assert(vm[0] == 17 && vm[4096] == 19);
    assert(virtual_free(vm, 0, 0x8000));
    assert(!virtual_free(vm, 0, 0x8000) && get_error() == 487);
    assert(allocations.empty() && allocated == 0);

    char path[] = "/tmp/magic2-test-XXXXXX";
    input_fd = ::mkstemp(path);
    assert(input_fd >= 0);
    ::unlink(path);
    assert(::write(input_fd, "abcdef", 6) == 6);
    input_position = 2; input_remaining = 3;
    char bytes[8]{}; unsigned actual = 0;
    assert(read_file(reinterpret_cast<void*>(std::intptr_t(input_fd)), bytes, 8, &actual, nullptr));
    assert(actual == 3 && !std::memcmp(bytes, "cde", 3));
    assert(input_position == 5 && input_remaining == 0);
    assert(read_file(reinterpret_cast<void*>(std::intptr_t(input_fd)), bytes, 8, &actual, nullptr));
    assert(actual == 0);
    ::close(input_fd);
    // A suspension longer than the limit does not expire it. Work does.
    const pid_t child = ::fork();
    assert(child >= 0);
    if (!child) { limit_cpu_time(1); for (volatile unsigned n = 0;; ++n) {} }
    int status = 0;
    assert(!::kill(child, SIGSTOP) && ::waitpid(child, &status, WUNTRACED) == child && WIFSTOPPED(status));
    ::sleep(2);
    assert(!::kill(child, SIGCONT));
    ::usleep(200000);
    assert(::waitpid(child, &status, WNOHANG) == 0);
    assert(::waitpid(child, &status, 0) == child && WIFSIGNALED(status) && WTERMSIG(status) == SIGPROF);
    std::puts("PASS magic2 callbacks: events, multiwait, guest-ABI thread, recursive lock, heap/VM release failures and accounting, bounded reads, CPU time limit");
}
