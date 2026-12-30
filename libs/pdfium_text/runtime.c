/* Loads the private PDFium library. Linux builds may need -ldl. */

#if defined(_WIN32)
#if !defined(_WIN32_WINNT) || _WIN32_WINNT < 0x0602
#undef _WIN32_WINNT
#define _WIN32_WINNT 0x0602
#endif
#elif defined(__APPLE__)
#ifndef _DARWIN_C_SOURCE
#define _DARWIN_C_SOURCE
#endif
#elif defined(__linux__)
#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#else
#error "PDFium runtime loading supports macOS, Linux and Windows only"
#endif

#include "runtime.h"

#include <string.h>

#if defined(_WIN32)
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <wchar.h>
#include <windows.h>
#else
#include <dlfcn.h>
#include <limits.h>
#include <pthread.h>
#include <stdlib.h>
#include <unistd.h>
#endif

#if defined(__APPLE__)
#include <mach-o/dyld.h>
#include <stdint.h>
#include <sys/stat.h>
#endif

_Static_assert(sizeof(void *) == 8, "PDFium runtime requires a 64-bit target");
_Static_assert(sizeof(void (*)(void)) == sizeof(void *),
               "function and object pointers must have the same size");

/* PDFium keeps process-wide state, so one call owns it from init to destroy. */
#if defined(_WIN32)

static SRWLOCK library_lock = SRWLOCK_INIT;

int bp_lock_library(void)
{
    AcquireSRWLockExclusive(&library_lock);
    return 1;
}

void bp_unlock_library(void)
{
    ReleaseSRWLockExclusive(&library_lock);
}

#else

static pthread_mutex_t library_lock = PTHREAD_MUTEX_INITIALIZER;

int bp_lock_library(void)
{
    return pthread_mutex_lock(&library_lock) == 0;
}

void bp_unlock_library(void)
{
    (void)pthread_mutex_unlock(&library_lock);
}

#endif

#if defined(_WIN32)

#define BP_PATH_CAPACITY 32768u

static void *load_library(void)
{
    static const wchar_t name[] = L"pdfium.dll";
    /* Too large for the stack. Extra room means the name always fits. */
    static wchar_t path[BP_PATH_CAPACITY + sizeof name / sizeof name[0]];
    DWORD length = GetModuleFileNameW(NULL, path, BP_PATH_CAPACITY);
    /* A truncated path fills the whole buffer. */
    if (length < 3 || length >= BP_PATH_CAPACITY) {
        return NULL;
    }
    int absolute = (path[1] == L':' && path[2] == L'\\') ||
                   (path[0] == L'\\' && path[1] == L'\\');
    wchar_t *slash = wcsrchr(path, L'\\');
    if (!absolute || slash == NULL) {
        return NULL;
    }
    memcpy(slash + 1, name, sizeof name);
    /* Dependencies resolve beside the DLL or in System32 only. */
    return LoadLibraryExW(
        path, NULL,
        LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
}

static int find_symbol(void *library, const char *name, void *slot)
{
    FARPROC address = GetProcAddress((HMODULE)library, name);
    if (address == NULL) {
        return 0;
    }
    memcpy(slot, &address, sizeof address);
    return 1;
}

static void unload_library(void *library)
{
    FreeLibrary((HMODULE)library);
}

#else

static int find_symbol(void *library, const char *name, void *slot)
{
    void *address = dlsym(library, name);
    if (address == NULL) {
        return 0;
    }
    memcpy(slot, &address, sizeof address);
    return 1;
}

static void unload_library(void *library)
{
    dlclose(library);
}

#if defined(__APPLE__)

#define BP_LIBRARY_NAME "libpdfium.dylib"

static int executable_path(char path[PATH_MAX])
{
    char raw[PATH_MAX];
    uint32_t size = sizeof raw;
    /* A relative path would depend on the current directory. */
    return _NSGetExecutablePath(raw, &size) == 0 && raw[0] == '/' &&
           realpath(raw, path) != NULL;
}

/*
 * dyld may substitute a library with the same file name from its search
 * paths, even for an absolute path. Accept only the file that was requested.
 */
static void *open_exact(const char *path)
{
    struct stat expected;
    struct stat actual;
    Dl_info info;
    if (stat(path, &expected) != 0) {
        return NULL;
    }
    void *library = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (library == NULL) {
        return NULL;
    }
    void *symbol = dlsym(library, "FPDF_InitLibrary");
    if (symbol == NULL || dladdr(symbol, &info) == 0 ||
        info.dli_fname == NULL || stat(info.dli_fname, &actual) != 0 ||
        actual.st_dev != expected.st_dev || actual.st_ino != expected.st_ino) {
        unload_library(library);
        return NULL;
    }
    return library;
}

#else

#define BP_LIBRARY_NAME "libpdfium.so"

static int executable_path(char path[PATH_MAX])
{
    ssize_t length = readlink("/proc/self/exe", path, PATH_MAX);
    /* readlink truncates silently and does not add a terminator. */
    if (length <= 0 || length >= PATH_MAX) {
        return 0;
    }
    path[length] = '\0';
    return path[0] == '/';
}

/* A path containing a slash is never searched for on Linux. */
static void *open_exact(const char *path)
{
    return dlopen(path, RTLD_NOW | RTLD_LOCAL);
}

#endif

static void *load_library(void)
{
    static const char name[] = BP_LIBRARY_NAME;
    char path[PATH_MAX];
    if (!executable_path(path)) {
        return NULL;
    }
    char *slash = strrchr(path, '/');
    if (slash == NULL) {
        return NULL;
    }
    size_t directory = (size_t)(slash - path) + 1;
    if (sizeof name > sizeof path - directory) {
        return NULL;
    }
    memcpy(path + directory, name, sizeof name);
    return open_exact(path);
}

#endif

static int bind_functions(BpApi *api)
{
    const struct {
        const char *name;
        void *slot;
    } functions[] = {
#define BP_BIND_FUNCTION(result, name, parameters) {#name, &api->name},
        BP_PDFIUM_FUNCTIONS(BP_BIND_FUNCTION)
#undef BP_BIND_FUNCTION
    };
    for (size_t i = 0; i < sizeof functions / sizeof functions[0]; i++) {
        if (!find_symbol(api->library, functions[i].name, functions[i].slot)) {
            return 0;
        }
    }
    return 1;
}

int bp_open(BpApi *api)
{
    if (api == NULL) {
        return 0;
    }
    memset(api, 0, sizeof *api);
    api->clip_words_left = 16000000;
    api->mark_words_left = 64000000;
    api->rule_words_left = 8000000;
    api->library = load_library();
    if (api->library == NULL) {
        return 0;
    }
    if (!bind_functions(api)) {
        bp_close(api);
        return 0;
    }
    return 1;
}

void bp_close(BpApi *api)
{
    if (api == NULL) {
        return;
    }
    void *library = api->library;
    memset(api, 0, sizeof *api);
    if (library != NULL) {
        unload_library(library);
    }
}
