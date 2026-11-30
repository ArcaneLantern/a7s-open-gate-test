/*
 * a7s_poke — all-or-nothing compare-and-swap writer for AV kernel RAM data on the original A7S.
 *
 * Target: ILCE-7S 3.20, Linux 3.0, Cortex-A5 (no NEON). Freestanding: raw syscalls, no libc, no FP/SIMD.
 * Usage: a7s_poke <apply|restore|check> <plan> [devbase_hex] [device]
 * Plan lines:  w <va_hex> <orig_hex_bytes> <new_hex_bytes>      (1..2048 bytes, orig and new same length)
 *   apply:   every location must currently hold <orig>; otherwise NOTHING is written (exit 3).
 *            Then each <new> is written and read back (exit 4 on readback mismatch, after which the tool
 *            attempts to write <orig> back to every location it already changed).
 *   restore: the same with orig/new exchanged.
 *   check:   report per location whether it holds orig, new or something else; never writes.
 * v3 (A7S-F39): also one reviewed 2-byte code window at 0x437b6fac (aspect copy), see allowed().
 * Address rule: phys = VA + 0x40000000 for VA in [0x43541000, 0x44141000) only — the AV image/data inside
 *   the AV reservation (memrsv 0x82D90000..0x84141000). Code addresses below 0x43c00000 are refused, so only
 *   the AV data region can be written.
 * Exit codes: 0 ok, 2 usage/plan error, 3 precondition mismatch (no writes), 4 readback mismatch (rolled back),
 *   5 rollback incomplete, 70+sig fault (caught; core-dump/reset path not reached).
 */
typedef unsigned int u32; typedef unsigned char u8; typedef unsigned long long u64;
#define NR_exit_group 248
#define NR_read 3
#define NR_write 4
#define NR_open 5
#define NR_close 6
#define NR_pread64 180
#define NR_pwrite64 181
#define NR_rt_sigaction 174

static long sys6(long n, long a, long b, long c, long d, long e, long f) {
    register long r0 __asm__("r0") = a; register long r1 __asm__("r1") = b; register long r2 __asm__("r2") = c;
    register long r3 __asm__("r3") = d; register long r4 __asm__("r4") = e; register long r5 __asm__("r5") = f;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return r0;
}
#define sys3(n, a, b, c) sys6(n, (long)(a), (long)(b), (long)(c), 0, 0, 0)
static void wr(const char *s) { int n = 0; while (s[n]) n++; sys3(NR_write, 1, s, n); }
static __attribute__((noreturn)) void die(int code) { for (;;) sys3(NR_exit_group, code, 0, 0); }
static void hex32(char *o, u32 v) { const char *h = "0123456789abcdef"; o[0]='0'; o[1]='x'; for (int i = 0; i < 8; i++) o[2+i] = h[(v >> (28-4*i)) & 15]; o[10] = 0; }
static void hexbytes(char *o, const u8 *b, u32 n) { const char *h = "0123456789abcdef"; for (u32 i = 0; i < n; i++) { o[2*i] = h[b[i] >> 4]; o[2*i+1] = h[b[i] & 15]; } o[2*n] = 0; }
static void fail(const char *m, int code) { wr("a7s_poke: "); wr(m); wr("\n"); die(code); }

struct ksigaction { void *handler; u32 flags; void *restorer; u32 mask[2]; };
__attribute__((naked)) static void restorer(void) { __asm__ volatile("mov r7, #173\n svc 0\n"); }
static void on_fault(int sig, void *info, void *uc) {
    char a[11], b[11]; hex32(a, (u32)sig); hex32(b, *(u32 *)((u8 *)uc + 92));
    wr("FAULT sig="); wr(a); wr(" pc="); wr(b); wr("\n"); die(70 + sig);
}
static void handlers(void) {
    static const int sigs[] = {4, 7, 8, 11};
    for (int i = 0; i < 4; i++) {
        struct ksigaction sa; sa.handler = (void *)on_fault; sa.flags = 4 | 0x04000000; sa.restorer = (void *)restorer;
        sa.mask[0] = sa.mask[1] = 0xffffffffu; sys6(NR_rt_sigaction, sigs[i], (long)&sa, 0, 8, 0, 0);
    }
    static const int ign[] = {1, 13};
    for (int i = 0; i < 2; i++) {
        struct ksigaction sa; sa.handler = (void *)1; sa.flags = 0x04000000; sa.restorer = (void *)restorer;
        sa.mask[0] = sa.mask[1] = 0; sys6(NR_rt_sigaction, ign[i], (long)&sa, 0, 8, 0, 0);
    }
}

#define MAXW 64
#define MAXB 2048
struct loc { u32 va, phys, n; u8 orig[MAXB], neu[MAXB]; int done; };
static struct loc L[MAXW]; static u32 nloc, devbase; static int fd;
static char plan[65536]; static char device[64] = "/dev/mem";

static int hexval(char c) { return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1; }
static int parse_u32(const char *s, u32 *v) { u32 r = 0; int any = 0; if (s[0]=='0' && (s[1]=='x'||s[1]=='X')) s += 2; for (; *s; s++) { int d = hexval(*s); if (d < 0) return 0; r = r*16 + d; any = 1; } *v = r; return any; }
static int parse_bytes(const char *s, u8 *b, u32 *n) { u32 k = 0; while (s[0] && s[1]) { int h = hexval(s[0]), l = hexval(s[1]); if (h < 0 || l < 0 || k >= MAXB) return 0; b[k++] = (u8)(h*16+l); s += 2; } if (*s) return 0; *n = k; return k > 0; }
/* AV data region, plus two reviewed front-end mode-record windows (A7S-F13, OG2): pair table + register block,
 * plus ONE reviewed 2-byte code window (v3, A7S-F39): 0x437b6fac, the Thumb `ldr r1,[r3,#0x24]` (59 6a) in mode-change
 * handler 0x437b65a0 that copies the requested image aspect. Only an exact 2-byte write at that address is accepted;
 * CAS still requires the original bytes. No I-cache maintenance is possible from here: a stale line just means the old
 * instruction keeps executing (detect via S+0x1b4 after movie entry). */
static int allowed(u32 va, u32 n) {
    if (va + n < va) return 0;
    if (va >= 0x43c00000u && va + n <= 0x44141000u) return 1;
    if (va >= 0x43bb1d2cu && va + n <= 0x43bb21bcu) return 1;
    if (va >= 0x43bb6abcu && va + n <= 0x43bb6f4cu) return 1;
    if (va == 0x437b6facu && n == 2) return 1;
    return 0;
}
static int streq(const char *a, const char *b) { while (*a && *a == *b) { a++; b++; } return *a == *b; }

static int rd(u32 phys, u8 *b, u32 n) { u64 o = (u64)(phys - devbase); return sys6(NR_pread64, fd, (long)b, n, 0, (long)(u32)o, (long)(u32)(o >> 32)) == (long)n; }
static int wrm(u32 phys, const u8 *b, u32 n) { u64 o = (u64)(phys - devbase); return sys6(NR_pwrite64, fd, (long)b, n, 0, (long)(u32)o, (long)(u32)(o >> 32)) == (long)n; }
static int same(const u8 *a, const u8 *b, u32 n) { for (u32 i = 0; i < n; i++) if (a[i] != b[i]) return 0; return 1; }

static void parse(const char *path) {
    int f = (int)sys3(NR_open, path, 0, 0); if (f < 0) fail("cannot open plan", 2);
    long n = sys3(NR_read, f, plan, sizeof plan - 1); sys3(NR_close, f, 0, 0); if (n <= 0) fail("empty plan", 2); plan[n] = 0;
    char *line = plan;
    while (*line) {
        char *end = line; while (*end && *end != '\n') end++; char save = *end; *end = 0;
        char *t[5]; int nt = 0; char *c = line;
        while (*c && nt < 5) { while (*c == ' ' || *c == '\t' || *c == '\r') *c++ = 0; if (!*c || *c == '#') break; t[nt++] = c; while (*c && *c != ' ' && *c != '\t' && *c != '\r') c++; }
        if (nt) {
            if (nt != 4 || !streq(t[0], "w") || nloc >= MAXW) fail("bad plan line", 2);
            struct loc *l = &L[nloc]; u32 n2;
            if (!parse_u32(t[1], &l->va) || !parse_bytes(t[2], l->orig, &l->n) || !parse_bytes(t[3], l->neu, &n2) || n2 != l->n) fail("bad plan values", 2);
            if (!allowed(l->va, l->n)) fail("address outside the AV data region and the reviewed windows", 2);
            l->phys = l->va + 0x40000000u; nloc++;
        }
        *end = save; line = *end ? end + 1 : end;
    }
    if (!nloc) fail("plan has no writes", 2);
}

void __attribute__((noreturn, used)) cmain(int argc, char **argv) {
    handlers();
    if (argc < 3) fail("usage: a7s_poke <apply|restore|check> <plan> [devbase_hex] [device]", 2);
    int mode = streq(argv[1], "apply") ? 1 : streq(argv[1], "restore") ? 2 : streq(argv[1], "check") ? 0 : -1;
    if (mode < 0) fail("mode must be apply, restore or check", 2);
    if (argc >= 4 && !parse_u32(argv[3], &devbase)) fail("bad devbase", 2);
    if (argc >= 5) { int i = 0; for (; argv[4][i] && i < 63; i++) device[i] = argv[4][i]; device[i] = 0; }
    parse(argv[2]);
    fd = (int)sys3(NR_open, device, mode ? 2 /* O_RDWR */ : 0, 0);
    if (fd < 0) fail("cannot open device", 2);
    char line[40], a[11]; static u8 cur[MAXB];
    int bad = 0;
    for (u32 i = 0; i < nloc; i++) {            /* precondition / report pass */
        struct loc *l = &L[i];
        if (!rd(l->phys, cur, l->n)) fail("read failed", 2);
        const u8 *want = mode == 2 ? l->neu : l->orig;
        hex32(a, l->va); wr(a); wr(" now="); hexbytes(line, cur, l->n > 16 ? 16 : l->n); wr(line); if (l->n > 16) wr("..");
        wr(same(cur, l->orig, l->n) ? " [orig]" : same(cur, l->neu, l->n) ? " [new]" : " [OTHER]"); wr("\n");
        if (mode && !same(cur, want, l->n)) bad = 1;
    }
    if (mode == 0) die(0);
    if (bad) fail("precondition mismatch: nothing written", 3);
    for (u32 i = 0; i < nloc; i++) {            /* write + readback */
        struct loc *l = &L[i]; const u8 *val = mode == 2 ? l->orig : l->neu;
        if (!wrm(l->phys, val, l->n) || !rd(l->phys, cur, l->n) || !same(cur, val, l->n)) {
            wr("readback mismatch; rolling back\n");
            int ok = 1;
            for (u32 j = 0; j <= i; j++) { const u8 *back = mode == 2 ? L[j].neu : L[j].orig; if (!wrm(L[j].phys, back, L[j].n)) ok = 0; }
            die(ok ? 4 : 5);
        }
        l->done = 1;
    }
    wr(mode == 2 ? "RESTORED " : "APPLIED "); hex32(a, nloc); wr(a); wr(" locations\n");
    sys3(NR_close, fd, 0, 0);
    die(0);
}
int raise(int sig) { die(90); }
__attribute__((naked, noreturn)) void _start(void) { __asm__ volatile("ldr r0, [sp]\n add r1, sp, #4\n bic sp, sp, #7\n bl cmain\n"); }
