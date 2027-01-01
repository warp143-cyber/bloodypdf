/*
 * Publish a finished file or directory by renaming it to a sibling path,
 * atomically and only if the destination is unoccupied.
 *
 * The caller stages `from` in the same parent as `to` and owns its cleanup
 * whenever the result is not BP_PUBLISHED. There is deliberately no fallback
 * for filesystems without an exclusive rename: those report BP_FAILED.
 */
#if defined(_WIN32)
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#include <windows.h>
#elif defined(__APPLE__)
#ifndef _DARWIN_C_SOURCE
#define _DARWIN_C_SOURCE
#endif
#include <errno.h>
#include <stdio.h>
#elif defined(__linux__)
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <errno.h>
#include <fcntl.h>
#include <sys/syscall.h>
#include <unistd.h>
#ifndef SYS_renameat2
#error "bp_publish needs kernel headers that define renameat2"
#endif
#ifndef RENAME_NOREPLACE
#define RENAME_NOREPLACE (1U << 0)
#endif
#else
#error "bp_publish has no atomic exclusive rename for this platform"
#endif

#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

enum { BP_PUBLISHED = 0, BP_OCCUPIED = 1, BP_FAILED = 2 };

/* Longest Windows path (32767 UTF-16 units) at 3 UTF-8 bytes per unit.
 * Fits in int; the operating system enforces its own shorter limits. */
#define BP_MAX_PATH_BYTES ((size_t)32767 * 3)

int32_t bp_publish(const uint8_t *from, size_t from_len,
                   const uint8_t *to, size_t to_len);

static int valid_path(const uint8_t *path, size_t len) {
    return path != NULL && len > 0 && len <= BP_MAX_PATH_BYTES &&
           memchr(path, 0, len) == NULL;
}

#if defined(_WIN32)

typedef wchar_t native_char;

/* Returns a NUL-terminated copy to free, or NULL on invalid UTF-8 or no memory. */
static native_char *native_path(const uint8_t *path, size_t len) {
    const char *bytes = (const char *)path;
    int units = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, bytes,
                                    (int)len, NULL, 0);
    if (units <= 0) {
        return NULL;
    }
    native_char *copy = calloc((size_t)units + 1, sizeof *copy);
    if (copy == NULL) {
        return NULL;
    }
    if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, bytes, (int)len,
                            copy, units) != units) {
        free(copy);
        return NULL;
    }
    return copy;
}

static int32_t rename_exclusive(const native_char *from, const native_char *to) {
    /* No flags: neither MOVEFILE_REPLACE_EXISTING nor MOVEFILE_COPY_ALLOWED. */
    if (MoveFileExW(from, to, 0)) {
        return BP_PUBLISHED;
    }
    DWORD error = GetLastError();
    return error == ERROR_ALREADY_EXISTS || error == ERROR_FILE_EXISTS
               ? BP_OCCUPIED
               : BP_FAILED;
}

#else

typedef char native_char;

/* Returns a NUL-terminated copy to free, or NULL when out of memory. */
static native_char *native_path(const uint8_t *path, size_t len) {
    native_char *copy = malloc(len + 1);
    if (copy != NULL) {
        memcpy(copy, path, len);
        copy[len] = '\0';
    }
    return copy;
}

static int32_t rename_exclusive(const native_char *from, const native_char *to) {
#if defined(__APPLE__)
    int renamed = renamex_np(from, to, RENAME_EXCL) == 0;
#else
    /* Direct syscall: glibc only wraps renameat2 from 2.28. */
    int renamed = syscall(SYS_renameat2, AT_FDCWD, from, AT_FDCWD, to,
                          RENAME_NOREPLACE) == 0;
#endif
    if (renamed) {
        return BP_PUBLISHED;
    }
    return errno == EEXIST ? BP_OCCUPIED : BP_FAILED;
}

#endif

/* Returns 0 when published, 1 when `to` is occupied, 2 on any other failure. */
int32_t bp_publish(const uint8_t *from, size_t from_len,
                   const uint8_t *to, size_t to_len) {
    if (!valid_path(from, from_len) || !valid_path(to, to_len)) {
        return BP_FAILED;
    }
    /* Some systems report success for renaming a path to itself. */
    if (from_len == to_len && memcmp(from, to, from_len) == 0) {
        return BP_FAILED;
    }

    int32_t result = BP_FAILED;
    native_char *native_from = native_path(from, from_len);
    native_char *native_to = native_path(to, to_len);
    if (native_from != NULL && native_to != NULL) {
        result = rename_exclusive(native_from, native_to);
    }
    free(native_to);
    free(native_from);
    return result;
}

/* A handler sets a flag and unblocks the armed standard stream, if any.
 * The foreground job owns all staging cleanup. */
int32_t bp_watch_cancel(void);
int32_t bp_cancelled(void);

/* Arms fd 0, 1 or 2 for one blocking operation. Any other value disarms.
 * Returns nonzero once interrupted, and then never arms. After that the caller
 * must not use the stream again because its descriptor may be closed. The one
 * exception is a final notice on fd 1 or 2 that bp_begin_notice has accepted.
 * On POSIX a cancel closes the armed descriptor. The next call here restores
 * fd 1 if the handler could duplicate it, so always disarm after the operation.
 * Call only from the thread that called bp_watch_cancel. */
int32_t bp_stream_fd(int32_t fd);
int32_t bp_begin_notice(int32_t fd, uint64_t size);

#if defined(_WIN32)
enum { CANCEL_RETRY_MS = 10, NOTICE_GRACE_MS = 100 };
enum { STREAM_IDLE, STREAM_ACTIVE, STREAM_NOTICE };

static volatile LONG interrupted;
static SRWLOCK stream_lock = SRWLOCK_INIT;
static HANDLE stream_thread; /* Kept for the life of the process. */
static int stream_armed;     /* Guarded by stream_lock. */
static HANDLE cancel_event;  /* Optional. Kept for the life of the process. */

/* Document Tools has no console to send Ctrl+C through. It names a private
 * event in the environment and keeps it open until this process exits.
 * Returns 0 if a name was given but cancellation could not be honored. */
static int open_cancel_event(void) {
    wchar_t name[128];
    DWORD capacity = (DWORD)(sizeof name / sizeof *name);
    DWORD length = GetEnvironmentVariableW(L"BLOODYPDF_CANCEL_EVENT", name, capacity);
    if (length == 0) return 1;
    if (length >= capacity) return 0;
    cancel_event = OpenEventW(SYNCHRONIZE, FALSE, name);
    return cancel_event != NULL;
}

/* The lock keeps a late cancel from reaching I/O issued after disarming. */
static int cancel_armed_stream(int expected) {
    AcquireSRWLockExclusive(&stream_lock);
    int armed = stream_armed == expected;
    if (armed) {
        (void)CancelSynchronousIo(stream_thread);
    }
    ReleaseSRWLockExclusive(&stream_lock);
    return armed;
}

static BOOL WINAPI watch_ctrl(DWORD event) {
    if (event != CTRL_C_EVENT && event != CTRL_BREAK_EVENT) return FALSE;
    InterlockedExchange(&interrupted, 1);
    /* A cancel is lost if the thread is armed but not yet inside its I/O call,
     * so repeat until the foreground thread disarms. */
    while (cancel_armed_stream(STREAM_ACTIVE)) {
        Sleep(CANCEL_RETRY_MS);
    }
    return TRUE;
}
int32_t bp_watch_cancel(void) {
    if (stream_thread != NULL) return 0;
    if (cancel_event == NULL && !open_cancel_event()) return 1;
    /* CancelSynchronousIo requires THREAD_TERMINATE access. */
    HANDLE thread = OpenThread(THREAD_TERMINATE, FALSE, GetCurrentThreadId());
    if (thread == NULL) return 1;
    if (!SetConsoleCtrlHandler(watch_ctrl, TRUE)) {
        CloseHandle(thread);
        return 1;
    }
    stream_thread = thread;
    return 0;
}
int32_t bp_cancelled(void) {
    if (cancel_event != NULL &&
        WaitForSingleObject(cancel_event, 0) == WAIT_OBJECT_0) {
        InterlockedExchange(&interrupted, 1);
    }
    return InterlockedCompareExchange(&interrupted, 0, 0) != 0;
}
int32_t bp_stream_fd(int32_t fd) {
    AcquireSRWLockExclusive(&stream_lock);
    /* One snapshot, so a nonzero result always means the stream is disarmed. */
    int32_t cancelled = bp_cancelled();
    stream_armed = !cancelled && fd >= 0 && fd <= 2 && stream_thread != NULL
        ? STREAM_ACTIVE : STREAM_IDLE;
    ReleaseSRWLockExclusive(&stream_lock);
    return cancelled;
}

/* A cancellation reply may have a full pipe of its own. A Windows write
 * handle has no poll equivalent. Only a cancelled CLI needs this timer. */
static DWORD WINAPI stop_notice(void *unused) {
    (void)unused;
    Sleep(NOTICE_GRACE_MS);
    while (cancel_armed_stream(STREAM_NOTICE)) Sleep(CANCEL_RETRY_MS);
    return 0;
}
int32_t bp_begin_notice(int32_t fd, uint64_t size) {
    (void)size;
    if ((fd != 1 && fd != 2) || stream_thread == NULL) return 0;
    AcquireSRWLockExclusive(&stream_lock);
    int ok = QueueUserWorkItem(stop_notice, NULL, WT_EXECUTEDEFAULT) != 0;
    if (ok) stream_armed = STREAM_NOTICE;
    ReleaseSRWLockExclusive(&stream_lock);
    return ok;
}
#else
#include <fcntl.h>
#include <poll.h>
#include <sys/stat.h>
#include <pthread.h>
#include <signal.h>
#include <unistd.h>

static volatile sig_atomic_t interrupted;
static volatile sig_atomic_t armed_fd = -1;
/* Duplicate of stdout made by the handler, or -1. Only touched on stream_thread. */
static volatile sig_atomic_t stdout_backup = -1;
static pthread_t stream_thread;

static void watch_ctrl(int sig) {
    int saved_errno = errno;
    interrupted = 1;
    if (!pthread_equal(pthread_self(), stream_thread)) {
        /* Closing from another thread neither wakes a blocked read on Linux
         * nor excludes a concurrent disarm. */
        (void)pthread_kill(stream_thread, sig);
    } else {
        int fd = armed_fd;
        armed_fd = -1;
        /* Keep stdout for a final notice. If this fails, stdout stays closed
         * and bp_begin_notice refuses it. */
        if (fd == STDOUT_FILENO) {
            stdout_backup = fcntl(fd, F_DUPFD_CLOEXEC, STDERR_FILENO + 1);
        }
        /* SA_RESTART then retries on a closed descriptor and gets EBADF. */
        if (fd != -1) (void)close(fd);
    }
    errno = saved_errno;
}
int32_t bp_watch_cancel(void) {
    struct sigaction action = {0};
    stream_thread = pthread_self();
    action.sa_handler = watch_ctrl;
    sigemptyset(&action.sa_mask);
    /* Neither signal may interrupt the other between disarm and close. */
    sigaddset(&action.sa_mask, SIGINT);
    sigaddset(&action.sa_mask, SIGTERM);
    action.sa_flags = SA_RESTART;
    return sigaction(SIGINT, &action, NULL) || sigaction(SIGTERM, &action, NULL);
}
int32_t bp_cancelled(void) {
    return interrupted != 0;
}
/* Once armed_fd is cleared the handler leaves descriptors and the backup alone,
 * so restoring needs no signal mask. */
static void disarm_stream(void) {
    armed_fd = -1;
    int backup = stdout_backup;
    if (backup == -1) return;
    int restored;
    do {
        restored = dup2(backup, STDOUT_FILENO);
    } while (restored == -1 && errno == EINTR);
    /* On any other failure stdout stays closed and bp_begin_notice refuses it. */
    stdout_backup = -1;
    (void)close(backup);
}
int32_t bp_stream_fd(int32_t fd) {
    disarm_stream();
    if ((fd < 0 || fd > 2) || interrupted) return interrupted != 0;
    armed_fd = fd;
    /* A signal may have landed after the check above, before or after arming. */
    if (interrupted) {
        disarm_stream();
        return 1;
    }
    return 0;
}

/* Only attempt a short atomic report on a writable pipe. A blocked
 * cancellation notice must not require the peer to wake the CLI. */
int32_t bp_begin_notice(int32_t fd, uint64_t size) {
    struct stat st;
    if ((fd != 1 && fd != 2) || fstat(fd, &st) != 0) return 0;
    if (S_ISREG(st.st_mode)) return 1;
    if (S_ISFIFO(st.st_mode)) {
        long limit = fpathconf(fd, _PC_PIPE_BUF);
        if (limit < 1 || size > (uint64_t)limit) return 0;
    }
    struct pollfd target = {fd, POLLOUT, 0};
    return poll(&target, 1, 0) == 1 && (target.revents & POLLOUT) != 0;
}
#endif
