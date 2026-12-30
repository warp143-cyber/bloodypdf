/* Held Delete and Enter must delete one page per press. Runs the real key dispatch of the
   Windows workspace on a hidden window. No arguments. Returns 0 when every check passes. */
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0601
#endif
#include <windows.h>
#include <stdio.h>

/* bp_ui_open shows its window. Only child windows may change visibility here. */
static BOOL WINAPI fixture_show(HWND w, int command) {
    return GetWindowLongPtrW(w, GWL_STYLE) & WS_CHILD ? ShowWindow(w, command) : FALSE;
}

static BOOL WINAPI fixture_foreground(HWND w) {
    (void)w;
    return TRUE;
}

#define ShowWindow fixture_show
#define SetForegroundWindow fixture_foreground
#include "../../apps/desktop/windows.c"

enum { PAGE_COUNT = 3, SELECTED_PAGE = 1, STEP_COUNT = 5 };

typedef struct {
    const char *name;
    WPARAM key;
    int focus;
} KeyCase;

/* One press held for three repeats, then a fresh press. */
static const struct { int repeat, events; } steps[STEP_COUNT] = {
    {0, 1}, {1, 1}, {1, 1}, {1, 1}, {0, 2},
};

static const KeyCase cases[] = {
    {"Delete on the page strip", VK_DELETE, ID_STRIP},
    {"Delete on the Delete button", VK_DELETE, ID_DELETE},
    {"Enter on the Delete button", VK_RETURN, ID_DELETE},
};

static int checks, failures;

static int check(int ok, const char *name, int step, const char *what) {
    checks++;
    if (ok) return 1;
    failures++;
    fprintf(stderr, "FAIL %s, step %d: %s\n", name, step, what);
    return 0;
}

static void send_key(UINT message, WPARAM key, int state) {
    int flags = (int)MapVirtualKeyW((UINT)key, MAPVK_VK_TO_VSC) | state;
    MSG m = {.hwnd = GetFocus(), .message = message, .wParam = key};
    if (key == VK_DELETE) flags |= KF_EXTENDED;
    m.lParam = (LPARAM)(((DWORD)flags << 16) | 1);
    ui_dispatch(&m);
}

/* A fresh press follows a release. */
static void send_step(WPARAM key, int step) {
    if (step && !steps[step].repeat) send_key(WM_KEYUP, key, KF_UP | KF_REPEAT);
    send_key(WM_KEYDOWN, key, steps[step].repeat ? KF_REPEAT : 0);
}

/* Returns the queue length, or -1 if anything but a delete of the selected page is queued. */
static int queued_deletes(void) {
    const UiEvent *e;
    int count = 0;
    for (e = ui.head; e; e = e->next, count++)
        if (e->kind != EVENT_DELETE || e->a != SELECTED_PAGE || e->b || e->len) return -1;
    return count;
}

static void clear_events(void) {
    UiEvent *e;
    while ((e = ui.head) != NULL) {
        ui.head = e->next;
        free(e);
    }
    ui.tail = NULL;
}

/* Callers stop when this fails, because Enter on another button could open a dialog. */
static int focus_on(int id, const char *name, int step) {
    return check(GetFocus() == ui_item(id), name, step, "focus is on another control");
}

static void test_page_key(const KeyCase *c) {
    int step;
    clear_events();
    SetFocus(ui_item(c->focus));
    for (step = 0; step < STEP_COUNT; step++) {
        if (!focus_on(c->focus, c->name, step)) return;
        send_step(c->key, step);
        check(queued_deletes() == steps[step].events, c->name, step, "wrong queued page events");
    }
}

/* In the target field every Delete, repeats included, removes one character. */
static void test_target_delete(void) {
    static const char name[] = "Delete in the target field";
    static const WCHAR typed[] = L"123456";
    HWND field = ui_item(ID_TARGET);
    WCHAR text[16];
    int step;
    clear_events();
    SetWindowTextW(field, typed);
    SetFocus(field);
    SendMessageW(field, EM_SETSEL, 0, 0);
    for (step = 0; step < STEP_COUNT; step++) {
        if (!focus_on(ID_TARGET, name, step)) return;
        send_step(VK_DELETE, step);
        GetWindowTextW(field, text, 16);
        check(wcscmp(text, typed + step + 1) == 0, name, step, "native deletion did not run");
        check(ui.head == NULL, name, step, "a page event was queued");
    }
}

/* Ctrl+A selects the whole target, so that the next key replaces it. */
static void test_target_select_all(void) {
    static const char name[] = "Ctrl+A in the target field";
    HWND field = ui_item(ID_TARGET);
    BYTE keys[256] = {0};
    DWORD from = 9, to = 9;
    MSG m;
    clear_events();
    SetWindowTextW(field, L"2 MB");
    SetFocus(field);
    SendMessageW(field, EM_SETSEL, 4, 4);
    if (!focus_on(ID_TARGET, name, 0)) return;
    keys[VK_CONTROL] = keys[VK_LCONTROL] = 0x80;
    SetKeyboardState(keys);
    send_key(WM_KEYDOWN, 'A', 0);
    while (PeekMessageW(&m, field, WM_CHAR, WM_CHAR, PM_REMOVE)) ui_dispatch(&m);
    keys[VK_CONTROL] = keys[VK_LCONTROL] = 0;
    SetKeyboardState(keys);
    SendMessageW(field, EM_GETSEL, (WPARAM)&from, (LPARAM)&to);
    check(from == 0 && to == 4, name, 0, "the text was not selected");
    check(ui.head == NULL, name, 0, "a page event was queued");
}

int main(void) {
    BYTE released[256] = {0};
    size_t i;
    if (!bp_ui_open()) {
        fprintf(stderr, "FAIL workspace did not open\n");
        return 1;
    }
    /* Affects this thread only. Modifier keys held by a user must not alter the shortcuts. */
    check(SetKeyboardState(released) != 0, "setup", 0, "key state was not cleared");
    bp_ui_update(PAGE_COUNT, SELECTED_PAGE, 0, NULL, 0);
    SetActiveWindow(ui.window);
    for (i = 0; i < sizeof cases / sizeof cases[0]; i++) test_page_key(&cases[i]);
    test_target_delete();
    test_target_select_all();
    check(!IsWindowVisible(ui.window), "cleanup", 0, "the window was shown");
    bp_ui_close();
    if (failures) {
        fprintf(stderr, "windows_shortcut: %d of %d checks failed\n", failures, checks);
        return 1;
    }
    printf("windows_shortcut: %d checks passed\n", checks);
    return 0;
}
