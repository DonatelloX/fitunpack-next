/* Minimal CLS host: decompress file "in" to file "out" with CLS-MSC.dll. */
#define W __stdcall
typedef void *H;
H W LoadLibraryA(const char *); void *W GetProcAddress(H, const char *);
H W CreateFileA(const char *, unsigned, unsigned, void *, unsigned, unsigned, H);
int W ReadFile(H, void *, unsigned, unsigned *, void *);
int W WriteFile(H, const void *, unsigned, unsigned *, void *);
H W GetStdHandle(unsigned); void W ExitProcess(unsigned);
int __cdecl wsprintfA(char *, const char *, ...);
static H in, out; static unsigned seen;
static void say(const char *f, int a, int b) {
    char s[200]; unsigned n; int len = wsprintfA(s, f, a, b); WriteFile(GetStdHandle((unsigned)-12), s, len, &n, 0);
}
static int __cdecl callback(void *instance, int op, void *ptr, int n) {
    unsigned done = 0, got = 0;
    if (op == 0x1000 || op == 0x1400) {
        do { if (!ReadFile(in, (char *)ptr + done, n - done, &got, 0)) return -1; done += got; }
        while (op == 0x1000 && got && done < (unsigned)n);
        return done;
    }
    if (op == 0x1800 || op == 0x1c00) {
        while (done < (unsigned)n) { if (!WriteFile(out, (char *)ptr + done, n - done, &got, 0) || !got) return -1; done += got; }
        return n;
    }
    if (seen++ < 20) say("callback op=%d n=%d\n", op, n);
    return -2;
}
typedef int __cdecl Main(int, int __cdecl (*)(void *, int, void *, int), void *);
void __cdecl start(void) {
    H dll = LoadLibraryA("CLS-MSC.dll");
    Main *cls = dll ? (Main *)GetProcAddress(dll, "ClsMain") : 0;
    in = CreateFileA("in", 0x80000000u, 1, 0, 3, 0x80, 0);
    out = CreateFileA("out", 0x40000000u, 0, 0, 1, 0x80, 0);
    if (!cls || in == (H)-1 || out == (H)-1) { say("setup failed %d %d\n", !cls, 0); ExitProcess(3); }
    cls(1, callback, 0);
    int result = cls(4, callback, 0);
    say("result=%d\n", result, 0);
    cls(2, callback, 0);
    ExitProcess(result ? 2 : 0);
}
