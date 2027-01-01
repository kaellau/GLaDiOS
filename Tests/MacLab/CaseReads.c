// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 GeekerwanLab
// Additional permission under GPL-3.0 section 7: see legal/LICENSE-EXCEPTION.md.
#include "GuestPaths.h"
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

// Simulate a case-sensitive directory on any host. For the alternate
// spelling the first syscall uses a genuinely missing parent. The real
// GuestPaths resolver sees the synthetic listing. Every retry uses libc.
static const char *exact = "Data.Bin", *asked = "data.bin", *missing = "absent/data.bin";
static bool ambiguous, denied, case_insensitive_files = true, trace_guest;
static int calls, searches, recovered;
static int exists(const char *path, void *context) {
    (void)context;
    const char *last = strrchr(path, '/');
    return !strcmp(last ? last + 1 : path, asked) ? ENOENT : 0;
}
static bool list(const char *path, void (*found)(const char *, void *), void *state, void *context) {
    (void)path; (void)context;
    found(exact, state);
    if (ambiguous) found("DATA.BIN", state);
    return true;
}
static bool search(const char *path, char *output, size_t size) {
    ++searches;
    const GPFiles fs = {exists, list, NULL};
    return gp_case_insensitive(&fs, path, output, size);
}
static const char *request(const char *path) {
    ++calls;
    if (strcmp(path, asked) && strcmp(path, "data.bin/")) return path;
    if (denied) { errno = EACCES; return NULL; }
    return missing;
}
static int try_open(int dir, const char *path, int flags, int mode) {
    const char *p = request(path);
    return p ? openat(dir, p, flags, mode) : -1;
}
static FILE *try_fopen(const char *path, const char *mode) {
    const char *p = request(path);
    return p ? fopen(p, mode) : NULL;
}
static int try_access(const char *path, int mode) {
    const char *p = request(path);
    return p ? access(p, mode) : -1;
}
static const char *gsv_string(const char *value, char *local, size_t size) {
    (void)local; (void)size;
    return value;
}
#define gp_case_insensitive(fs, path, result, size) search(path, result, size)
#define own_executable(path, flags, caller) (path)
#define case_found(...) (++recovered)
#define trace_failure(...) ((void)0)
#define trace_success(operation,path,size) ((void)(size))
#define open(path, flags, mode) try_open(AT_FDCWD, path, flags, mode)
#define openat(dir, path, flags, mode) try_open(dir, path, flags, mode)
#define access(path, mode) try_access(path, mode)
void DeckFM27Observed(const char *path, bool ok) { (void)path; (void)ok; }
#define DeckFM27Read(...) false
#include "CaseReads.inc"
#undef open
#undef openat
#undef access

static void reset(void) { calls = searches = recovered = 0; errno = 0; }
static int lookup(int dir, const char *name, int flags) {
    reset();
    return dir == AT_FDCWD ? guest_open(name, flags, 0600) : guest_openat(dir, name, flags, 0600);
}
static void original_failure(int error) {
    assert(errno == error && calls == 1 && !searches && !recovered);
}
static void check_open(int dir) {
    int flags[] = {O_WRONLY, O_RDWR, O_WRONLY | O_TRUNC, O_RDONLY | O_TRUNC, O_APPEND,
                   O_WRONLY | O_APPEND, O_CREAT | O_WRONLY, O_EXCL, O_EXLOCK, O_EVTONLY, O_SYMLINK};
    for (size_t k = 0; k < sizeof flags / sizeof *flags; ++k) {
        assert(lookup(dir, asked, flags[k]) < 0);
        original_failure(ENOENT);
    }
    char bytes[4];
    int fd = lookup(dir, asked, O_RDONLY | O_CLOEXEC | O_NONBLOCK | O_NOFOLLOW);
    assert(fd >= 0 && calls == 2 && searches == 1 && recovered == 1);
    assert(fcntl(fd, F_GETFD) & FD_CLOEXEC);
    assert(read(fd, bytes, sizeof bytes) == 4 && !memcmp(bytes, "data", 4));
    close(fd);
    ambiguous = true;
    assert(lookup(dir, asked, O_RDONLY) == -1 && errno == ENOENT && calls == 1 && searches == 1 && !recovered);
    fd = lookup(dir, exact, O_RDONLY);
    assert(fd >= 0 && calls == 1 && !searches);
    close(fd);
    ambiguous = false;
    case_insensitive_files = false;
    assert(lookup(dir, asked, O_RDONLY) == -1);
    original_failure(ENOENT);
    case_insensitive_files = true;
    denied = true;
    assert(lookup(dir, asked, O_RDONLY) == -1);
    original_failure(EACCES);
    denied = false;
    assert(lookup(dir, "data.bin/", O_RDONLY) == -1 && errno == ENOTDIR && !recovered);
    assert(lookup(dir, asked, O_RDONLY | O_DIRECTORY) == -1 && errno == ENOTDIR && !recovered);
}

int main(void) {
    assert(!mkdir("synthetic", 0700) && !chdir("synthetic"));
    int dir = open(".", O_RDONLY | O_DIRECTORY);
    assert(dir >= 0);
    int fd = lookup(dir, exact, O_CREAT | O_EXCL | O_WRONLY);
    assert(fd >= 0 && calls == 1 && !searches && write(fd, "data", 4) == 4);
    close(fd);
    check_open(AT_FDCWD);
    check_open(dir);
    const char *blocked[] = {"r+", "rb+", "r+b", "rx", "rbx", "r+e", "w", "wx", "a+", NULL};
    for (const char **m = blocked; *m; ++m) {
        assert(!fopen(missing, *m));
        int error = errno;
        reset();
        assert(!traced_fopen(try_fopen, asked, *m));
        original_failure(error);
    }
    const char *reads[] = {"r", "rb", "re", "rbe", "reb", NULL};
    for (const char **m = reads; *m; ++m) {
        reset();
        FILE *f = traced_fopen(try_fopen, asked, *m);
        assert(f && fgetc(f) == 'd' && calls == 2 && searches == 1 && recovered == 1);
        fclose(f);
    }
    int modes[] = {F_OK, R_OK, F_OK | R_OK, W_OK, R_OK | W_OK, X_OK, R_OK | X_OK};
    for (size_t k = 0; k < sizeof modes / sizeof *modes; ++k) {
        reset();
        int result = guest_access(asked, modes[k]);
        if (k < 3) assert(!result && calls == 2 && searches == 1);
        else { assert(result == -1); original_failure(ENOENT); }
    }
    fd = lookup(AT_FDCWD, exact, O_WRONLY | O_APPEND);
    assert(fd >= 0 && calls == 1 && !searches && write(fd, "!", 1) == 1);
    close(fd);
    reset();
    FILE *f = traced_fopen(try_fopen, exact, "r+");
    assert(f && calls == 1 && !searches);
    fclose(f);
    reset();
    assert(!guest_access(exact, W_OK) && calls == 1 && !searches);
    assert(!rename(exact, "source"));
    assert(lookup(dir, asked, O_RDONLY) == -1 && errno == ENOENT && calls == 2 && !recovered);
    assert(!symlink("source", exact));
    assert(lookup(dir, asked, O_RDONLY | O_NOFOLLOW) == -1 && errno == ELOOP);
    assert(lookup(dir, asked, O_RDONLY | O_NOFOLLOW_ANY) == -1 && errno == ELOOP);
    assert(!unlink(exact) && !mkdir(exact, 0700));
    fd = lookup(dir, "data.bin/", O_RDONLY | O_DIRECTORY);
    assert(fd >= 0 && calls == 2 && recovered == 1);
    close(fd);
    close(dir);
    puts("PASS: exact calls, read-only case retries, ambiguity, no-follow, trailing slash and directories");
}
