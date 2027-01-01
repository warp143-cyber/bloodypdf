/* The optional Document Tools window runs independently of the workspace. */
#ifndef BP_WINDOWS_TOOLS_H
#define BP_WINDOWS_TOOLS_H

enum { TOOLS_TIMER = ZOOM_TIMER + 1, TOOLS_CHARS = 32767 };
static HANDLE tools_process;

static void tools_detach(void) {
    if (!tools_process) return;
    KillTimer(ui.window, TOOLS_TIMER);
    CloseHandle(tools_process);
    tools_process = NULL;
}

static void tools_poll(void) {
    DWORD code = 1;
    if (!tools_process || WaitForSingleObject(tools_process, 0) == WAIT_TIMEOUT) return;
    GetExitCodeProcess(tools_process, &code);
    tools_detach();
    if (code) ui_set_status(L"Document Tools failed. Check that BLOODYPDF_PYTHON has Tk and bloodypdf-protection installed.");
}

/* Compare file IDs so that a link to the desktop cannot launch the workspace again. */
static int tools_file(const WCHAR *path, BY_HANDLE_FILE_INFORMATION *info) {
    HANDLE file = CreateFileW(path, FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE |
        FILE_SHARE_DELETE, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return 0;
    int ok = GetFileInformationByHandle(file, info);
    CloseHandle(file);
    return ok;
}

static int tools_executable(const WCHAR *path, const BY_HANDLE_FILE_INFORMATION *desktop) {
    BY_HANDLE_FILE_INFORMATION file;
    int letter = (*path >= L'A' && *path <= L'Z') || (*path >= L'a' && *path <= L'z');
    int drive = letter && path[1] == L':' && (path[2] == L'\\' || path[2] == L'/');
    int unc = path[0] == L'\\' && path[1] == L'\\';
    if ((!drive && !unc) || wcschr(path, L'"') || !tools_file(path, &file)) return 0;
    return file.dwVolumeSerialNumber != desktop->dwVolumeSerialNumber ||
        file.nFileIndexHigh != desktop->nFileIndexHigh || file.nFileIndexLow != desktop->nFileIndexLow;
}

typedef struct {
    WCHAR python[TOOLS_CHARS], cli[TOOLS_CHARS], command[TOOLS_CHARS];
} ToolsLaunch;

static const WCHAR *tools_launch(ToolsLaunch *args) {
    /* The package uses bin and source builds use cli. Both names have the same length. */
    static const WCHAR packaged[] = L"bin\\bloodypdf.exe";
    static const WCHAR source[ARRAYSIZE(packaged)] = L"cli\\bloodypdf.exe";
    static const WCHAR options[] = L"\" -I -m bloodypdf_protection.desktop --cli \"";
    const WCHAR *failed = L"Could not start Document Tools. Check BLOODYPDF_PYTHON and BLOODYPDF_CLI.";
    BY_HANDLE_FILE_INFORMATION desktop;
    STARTUPINFOW startup = {.cb = sizeof startup};
    PROCESS_INFORMATION process;
    DWORD n = GetModuleFileNameW(NULL, args->cli, TOOLS_CHARS);
    if (!n || n >= TOOLS_CHARS || !tools_file(args->cli, &desktop)) return failed;
    n = GetEnvironmentVariableW(L"BLOODYPDF_PYTHON", args->python, TOOLS_CHARS);
    if (!n || n >= TOOLS_CHARS || !tools_executable(args->python, &desktop))
        return L"Set BLOODYPDF_PYTHON to the full path of the Python executable with Document Tools installed.";
    if (!GetEnvironmentVariableW(L"BLOODYPDF_CLI", NULL, 0)) {
        WCHAR *slash = wcsrchr(args->cli, L'\\');
        if (!slash || slash + 1 - args->cli + ARRAYSIZE(packaged) > TOOLS_CHARS) return failed;
        memcpy(slash + 1, packaged, sizeof packaged);
        if (!tools_executable(args->cli, &desktop)) memcpy(slash + 1, source, sizeof source);
    } else {
        n = GetEnvironmentVariableW(L"BLOODYPDF_CLI", args->cli, TOOLS_CHARS);
        if (!n || n >= TOOLS_CHARS) return failed;
    }
    if (!tools_executable(args->cli, &desktop))
        return L"Set BLOODYPDF_CLI to the full path of the BloodyPDF command-line executable.";
    /* Both paths name files and contain no quotes. Include the two outer quotes and terminator. */
    if (wcslen(args->python) + wcslen(args->cli) + ARRAYSIZE(options) + 2 > TOOLS_CHARS)
        return L"The paths to Python and the BloodyPDF command-line executable are too long.";
    wcscpy(args->command, L"\"");
    wcscat(args->command, args->python);
    wcscat(args->command, options);
    wcscat(args->command, args->cli);
    wcscat(args->command, L"\"");
    if (!SetTimer(ui.window, TOOLS_TIMER, 500, NULL)) return failed;
    if (!CreateProcessW(args->python, args->command, NULL, NULL, FALSE, CREATE_NO_WINDOW,
            NULL, NULL, &startup, &process)) {
        KillTimer(ui.window, TOOLS_TIMER);
        return failed;
    }
    CloseHandle(process.hThread);
    tools_process = process.hProcess;
    return NULL;
}

static void tools_open(void) {
    tools_poll();
    if (tools_process) {
        ui_set_status(L"Document Tools is already running. Switch to its window to continue.");
        return;
    }
    ToolsLaunch *args = malloc(sizeof *args);
    const WCHAR *error = args ? tools_launch(args) : L"Not enough memory to open Document Tools.";
    free(args);
    if (error) ui_set_status(error);
}

#endif
