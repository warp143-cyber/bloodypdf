/* Checks Rotate left, Rotate right and Crop in the Windows workspace on a hidden window.
   Controls are found by their visible text, so the program also builds without them. The
   crop dialog appears for a moment in each case. No arguments. Returns 0 when all pass. */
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

enum { ROTATE = 13, CROP = 14, SIDES = 4, WATCHDOG_TICKS = 150 };

static int checks, failures, skips;

static int check(int ok, const char *name, const char *what) {
    checks++;
    if (ok) return 1;
    failures++;
    fprintf(stderr, "FAIL %s: %s\n", name, what);
    return 0;
}

static int is_visible(HWND w) { return (GetWindowLongPtrW(w, GWL_STYLE) & WS_VISIBLE) != 0; }

/* Copies the text of a control without the mark in front of its access key. */
static void plain_text(HWND w, WCHAR *out, int room) {
    WCHAR *from = out, *to = out;
    out[0] = 0;
    GetWindowTextW(w, out, room);
    for (; *from; from++)
        if (*from != L'&') *to++ = *from;
    *to = 0;
}

static HWND find_child(HWND parent, const WCHAR *kind, const WCHAR *text) {
    WCHAR found[256];
    HWND w = NULL;
    while (parent && (w = FindWindowExW(parent, w, kind, NULL)) != NULL) {
        plain_text(w, found, 256);
        if (wcscmp(found, text) == 0) return w;
    }
    return NULL;
}

static HWND page_button(const WCHAR *text) { return find_child(ui.window, L"BUTTON", text); }

static void click(HWND button) {
    SendMessageW(ui.window, WM_COMMAND, MAKEWPARAM(GetDlgCtrlID(button), BN_CLICKED), (LPARAM)button);
}

static void clear_events(void) {
    UiEvent *e;
    while ((e = ui.head) != NULL) {
        ui.head = e->next;
        free(e);
    }
    ui.tail = NULL;
}

/* True when exactly count events are queued and each of them is this one. */
static int queued(int count, int kind, int page, int turns, const char *text) {
    const UiEvent *e;
    size_t len = strlen(text);
    for (e = ui.head; e; e = e->next, count--)
        if (e->kind != kind || e->a != (uint64_t)page || e->b != (uint64_t)turns
                || e->len != len || memcmp(e->text, text, len) != 0) return 0;
    return count == 0;
}

/* Sets the modifier keys as this thread sees them. */
static void hold(int control, int shift) {
    BYTE keys[256] = {0};
    if (control) keys[VK_CONTROL] = keys[VK_LCONTROL] = 0x80;
    if (shift) keys[VK_SHIFT] = keys[VK_LSHIFT] = 0x80;
    SetKeyboardState(keys);
}

static MSG key_message(HWND to, WPARAM key, int state) {
    MSG m = {.hwnd = to, .message = WM_KEYDOWN, .wParam = key};
    int flags = (int)MapVirtualKeyW((UINT)key, MAPVK_VK_TO_VSC) | state;
    m.lParam = (LPARAM)(((DWORD)flags << 16) | 1);
    return m;
}

static void send_key(WPARAM key, int state) {
    MSG m = key_message(GetFocus(), key, state);
    ui_dispatch(&m);
}

static void post_key(HWND to, WPARAM key, int state) {
    MSG m = key_message(to, key, state);
    PostMessageW(m.hwnd, m.message, m.wParam, m.lParam);
}

/* The driver runs inside the message loop of the open dialog and closes it. */
typedef struct {
    const char *name;
    const WCHAR *typed[SIDES];
    WPARAM held;         /* Repeats of this key arrive before anything else. */
    const WCHAR *button; /* Clicked to close the dialog. Without it, key is pressed. */
    WPARAM key;
    int measure;
} DialogCase;

static const WCHAR *const side_names[SIDES] = {L"Left", L"Top", L"Right", L"Bottom"};
static const DialogCase *driven;
static int opened, ticks, elapsed;

static BOOL CALLBACK match_dialog(HWND w, LPARAM out) {
    WCHAR title[64] = L"";
    GetWindowTextW(w, title, 64);
    if (wcscmp(title, L"Crop page") != 0) return TRUE;
    *(HWND *)out = w;
    return FALSE;
}

static HWND find_dialog(void) {
    HWND found = NULL;
    EnumThreadWindows(GetCurrentThreadId(), match_dialog, (LPARAM)&found);
    return found;
}

/* Finds the edit after its label, which is what names it for a screen reader. */
static HWND side_edit(HWND dialog, int side) {
    WCHAR kind[16] = L"";
    HWND label = find_child(dialog, L"STATIC", side_names[side]);
    HWND edit = label ? GetWindow(label, GW_HWNDNEXT) : NULL;
    if (edit) GetClassNameW(edit, kind, 16);
    return lstrcmpiW(kind, L"Edit") == 0 ? edit : NULL;
}

static int side_has(HWND dialog, int side, const WCHAR *text) {
    WCHAR found[128] = L"";
    HWND edit = side_edit(dialog, side);
    if (edit) GetWindowTextW(edit, found, 128);
    return edit && wcscmp(found, text) == 0;
}

static RECT place_in(HWND parent, HWND w) {
    RECT r;
    GetWindowRect(w, &r);
    MapWindowPoints(NULL, parent, (POINT *)&r, 2);
    return r;
}

/* Every visible control must lie inside the window and cover no other. */
static void check_places(HWND parent, const char *name) {
    RECT client, a, b, both;
    HWND first, other;
    int inside = 1, apart = 1;
    GetClientRect(parent, &client);
    for (first = GetWindow(parent, GW_CHILD); first; first = GetWindow(first, GW_HWNDNEXT)) {
        if (!is_visible(first)) continue;
        a = place_in(parent, first);
        if (a.left < 0 || a.top < 0 || a.right > client.right || a.bottom > client.bottom
                || a.left >= a.right || a.top >= a.bottom) inside = 0;
        for (other = GetWindow(first, GW_HWNDNEXT); other; other = GetWindow(other, GW_HWNDNEXT)) {
            b = place_in(parent, other);
            if (is_visible(other) && IntersectRect(&both, &a, &b)) apart = 0;
        }
    }
    check(inside, name, "a control is cut off by the window");
    check(apart, name, "two controls overlap");
}

/* A button caption is drawn inside a 4 unit margin and its border. */
static void check_text(HWND w, int dpi, UINT style, const char *name) {
    WCHAR text[256], kind[16] = L"";
    RECT client, need;
    HDC dc = GetDC(w);
    HGDIOBJ old = SelectObject(dc, (HFONT)SendMessageW(w, WM_GETFONT, 0, 0));
    int margin;
    plain_text(w, text, 256);
    GetClassNameW(w, kind, 16);
    GetClientRect(w, &client);
    margin = lstrcmpiW(kind, L"Button") == 0 ? 2 * (MulDiv(4, dpi, 96) + 1) : 0;
    need = client;
    DrawTextW(dc, text, -1, &need, DT_CALCRECT | DT_NOPREFIX | style);
    if (old) SelectObject(dc, old);
    ReleaseDC(w, dc);
    if (check(need.right + margin <= client.right && need.bottom + margin <= client.bottom, name,
            "text does not fit its control")) return;
    fprintf(stderr, "  \"%ls\" at %d DPI needs %ldx%ld and has %ldx%ld\n", text, dpi,
        (long)need.right + margin, (long)need.bottom + margin, (long)client.right, (long)client.bottom);
}

static void check_dialog_text(HWND dialog, const char *name) {
    WCHAR kind[16];
    HWND w;
    for (w = GetWindow(dialog, GW_CHILD); w; w = GetWindow(w, GW_HWNDNEXT)) {
        kind[0] = 0;
        GetClassNameW(w, kind, 16);
        if (lstrcmpiW(kind, L"Edit") == 0) continue;
        /* Only the explanation may use several lines. */
        check_text(w, ui.dpi, GetWindowTextLengthW(w) > 40 ? DT_WORDBREAK : DT_SINGLELINE, name);
    }
}

static void check_dialog(HWND dialog) {
    static const WCHAR note[] = L"Hide this much from each edge, in points (72 points = 1 inch). "
        L"The hidden part stays in the file.";
    HWND crop = find_child(dialog, L"BUTTON", L"Crop");
    int side;
    check(find_child(dialog, L"STATIC", note) != NULL, driven->name, "the explanation is missing");
    check(find_child(dialog, L"BUTTON", L"Show whole page") != NULL, driven->name, "no Show whole page");
    check(find_child(dialog, L"BUTTON", L"Cancel") != NULL, driven->name, "no Cancel");
    check(crop && LOWORD(SendMessageW(dialog, DM_GETDEFID, 0, 0)) == GetDlgCtrlID(crop),
        driven->name, "Crop is not the default button");
    for (side = 0; side < SIDES; side++)
        check(side_has(dialog, side, L"0"), driven->name, "a named field does not start at 0");
    check(GetFocus() == side_edit(dialog, 0), driven->name, "Left does not have the focus");
    if (!driven->measure) return;
    check_places(dialog, driven->name);
    check_dialog_text(dialog, driven->name);
}

/* Ctrl+A arrives in a text field as character 1. */
static void check_select_all(HWND edit) {
    DWORD from = 9, to = 9;
    if (!check(edit != NULL, driven->name, "there is no first field")) return;
    SetWindowTextW(edit, L"123");
    SendMessageW(edit, EM_SETSEL, 3, 3);
    SendMessageW(edit, WM_CHAR, 1, 1);
    SendMessageW(edit, EM_GETSEL, (WPARAM)&from, (LPARAM)&to);
    check(from == 0 && to == 3, driven->name, "Ctrl+A did not select the text");
    SetWindowTextW(edit, L"0");
}

static void finish_dialog(HWND dialog) {
    HWND button = driven->button ? find_child(dialog, L"BUTTON", driven->button) : NULL;
    int side;
    hold(0, 0);
    for (side = 0; side < SIDES; side++) {
        check(side_has(dialog, side, L"0"), driven->name, "a held key changed a field");
        if (driven->typed[side] && side_edit(dialog, side))
            SetWindowTextW(side_edit(dialog, side), driven->typed[side]);
    }
    if (!driven->typed[0]) check_select_all(side_edit(dialog, 0));
    if (button) PostMessageW(dialog, WM_COMMAND, MAKEWPARAM(GetDlgCtrlID(button), BN_CLICKED), (LPARAM)button);
    else post_key(side_edit(dialog, 0), driven->key, 0);
}

static void CALLBACK drive_dialog(HWND w, UINT m, UINT_PTR timer, DWORD now) {
    HWND dialog = find_dialog();
    int i;
    (void)w; (void)m; (void)timer; (void)now;
    if (++elapsed >= WATCHDOG_TICKS) {
        check(0, driven->name, "timed out waiting for the visible Crop page dialog to close");
        exit(EXIT_FAILURE); /* A missing or renamed dialog cannot be closed by title. */
    }
    if (!dialog || !IsWindowVisible(dialog)) return;
    ticks++;
    if (ticks == 1) {
        opened++;
        check_dialog(dialog);
        for (i = 0; driven->held && i < 3; i++) post_key(GetFocus(), driven->held, KF_REPEAT);
    } else if (ticks == 2) {
        finish_dialog(dialog);
    }
}

/* Presses one key in the workspace and returns how many dialogs that opened. */
static int press_for_dialog(const DialogCase *c, WPARAM key, int state) {
    UINT_PTR timer = SetTimer(NULL, 0, 20, drive_dialog);
    if (!check(timer != 0, c->name, "cannot schedule the dialog driver")) return 0;
    driven = c;
    opened = ticks = elapsed = 0;
    send_key(key, state);
    KillTimer(NULL, timer);
    return opened;
}

static int crop_by_shortcut(const DialogCase *c, int state) {
    int count;
    SetFocus(ui_item(ID_STRIP));
    hold(1, 1);
    count = press_for_dialog(c, 'C', state);
    hold(0, 0);
    return count;
}

static void test_dialog_values(void) {
    static const struct {
        DialogCase dialog;
        int events;
        const char *text;
    } cases[] = {
        {{.name = "Crop with four values", .typed = {L"36", L"18", L"7", L"72"}, .key = VK_RETURN}, 1, "36,18,7,72"},
        {{.name = "Crop button", .typed = {L"1", L"2", L"3", L"4"}, .button = L"Crop"}, 1, "1,2,3,4"},
        {{.name = "Blank fields", .typed = {L"", L"  ", L"5", L""}, .key = VK_RETURN}, 1, "0,0,5,0"},
        {{.name = "Unchanged fields", .key = VK_RETURN}, 1, "0,0,0,0"},
        {{.name = "Text as typed", .typed = {L"-1", L" 2 ", L"1.5", L"a\x00E9"}, .key = VK_RETURN}, 1, "-1, 2 ,1.5,a\xC3\xA9"},
        {{.name = "Show whole page", .typed = {L"9", L"9", L"9", L"9"}, .button = L"Show whole page"}, 1, ""},
        {{.name = "Cancel", .typed = {L"9"}, .button = L"Cancel"}, 0, ""},
        {{.name = "Escape", .typed = {L"9"}, .key = VK_ESCAPE}, 0, ""},
    };
    size_t i;
    bp_ui_update(3, 2, 0, NULL, 0);
    for (i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        const char *name = cases[i].dialog.name;
        clear_events();
        check(crop_by_shortcut(&cases[i].dialog, 0) == 1, name, "the dialog did not open once");
        check(queued(cases[i].events, CROP, 2, 0, cases[i].text), name, "wrong crop event");
    }
}

/* An overlong value must reach the core as something it refuses, never cut short. */
static void test_long_value(void) {
    static WCHAR digits[200];
    DialogCase c = {.name = "Overlong value", .typed = {digits}, .key = VK_RETURN};
    size_t i;
    for (i = 0; i + 1 < sizeof digits / sizeof digits[0]; i++) digits[i] = L' ';
    digits[0] = L'1';
    clear_events();
    crop_by_shortcut(&c, 0);
    check(queued(1, CROP, 2, 0, "?,0,0,0"), c.name, "wrong crop event");
}

/* One press opens one dialog, however long the key stays down. */
static void test_held_crop(void) {
    static const DialogCase shortcut = {.name = "Held crop shortcut", .held = 'C', .key = VK_ESCAPE};
    static const DialogCase enter = {.name = "Held Enter on Crop", .held = VK_RETURN, .key = VK_ESCAPE};
    HWND button = page_button(L"Crop");
    clear_events();
    check(crop_by_shortcut(&shortcut, 0) == 1, shortcut.name, "the dialog did not open once");
    check(crop_by_shortcut(&shortcut, KF_REPEAT) == 0, shortcut.name, "a repeat opened the dialog");
    check(crop_by_shortcut(&shortcut, 0) == 1, shortcut.name, "a fresh press was refused");
    if (!check(button != NULL, enter.name, "there is no Crop button")) return;
    SetFocus(button);
    if (!check(GetFocus() == button, enter.name, "the button cannot take the focus")) return;
    check(press_for_dialog(&enter, VK_RETURN, 0) == 1, enter.name, "the dialog did not open once");
    SetFocus(button);
    check(press_for_dialog(&enter, VK_RETURN, KF_REPEAT) == 0, enter.name, "a repeat opened the dialog");
    check(ui.head == NULL, enter.name, "an event was queued");
}

typedef struct {
    const WCHAR *caption;
    WPARAM key;
    int turns;
} TurnCase;

static void test_turn(const TurnCase *t, int page, const char *name) {
    HWND button = page_button(t->caption);
    int step;
    clear_events();
    SetFocus(ui_item(ID_STRIP));
    hold(1, 0);
    /* Turning repeats while a key is held, as moving and duplicating do. */
    for (step = 1; step <= 3; step++) {
        send_key(t->key, step > 1 ? KF_REPEAT : 0);
        check(queued(step, ROTATE, page, t->turns, ""), name, "wrong events from the shortcut");
    }
    hold(0, 0);
    clear_events();
    if (!check(button != NULL, name, "a rotate button is missing")) return;
    click(button);
    check(queued(1, ROTATE, page, t->turns, ""), name, "wrong event from a click");
    clear_events();
    SetFocus(button);
    if (!check(GetFocus() == button, name, "a rotate button cannot take the focus")) return;
    send_key(VK_RETURN, 0);
    check(queued(1, ROTATE, page, t->turns, ""), name, "wrong event from Enter");
}

static void test_turns(int pages, int page, const char *name) {
    static const TurnCase cases[] = {{L"Rotate left", 'L', 3}, {L"Rotate right", 'R', 1}};
    bp_ui_update((uint64_t)pages, (uint64_t)page, 0, NULL, 0);
    test_turn(&cases[0], page, name);
    test_turn(&cases[1], page, name);
}

static const WCHAR *const captions[] = {L"Rotate left", L"Rotate right", L"Crop"};

/* Sends all three shortcuts and clicks. The driver would count a dialog. */
static void check_refused(const char *name) {
    static const DialogCase refused = {.name = "Crop while unavailable", .key = VK_ESCAPE};
    UINT_PTR timer = SetTimer(NULL, 0, 20, drive_dialog);
    size_t i;
    if (!check(timer != 0, name, "cannot schedule the dialog driver")) return;
    driven = &refused;
    opened = ticks = elapsed = 0;
    clear_events();
    for (i = 0; i < 3; i++) {
        HWND button = page_button(captions[i]);
        if (check(button != NULL, name, "a page button is missing")) click(button);
    }
    hold(1, 0);
    send_key('L', 0);
    send_key('R', 0);
    hold(1, 1);
    send_key('C', 0);
    hold(0, 0);
    KillTimer(NULL, timer);
    check(ui.head == NULL && opened == 0, name, "a page action ran");
}

static void check_enabled(int on, const char *name) {
    size_t i;
    for (i = 0; i < 3; i++) {
        HWND button = page_button(captions[i]);
        check(button && (IsWindowEnabled(button) != 0) == on, name, "a page button has the wrong state");
    }
}

static void test_unavailable(void) {
    bp_ui_update(0, 0, 0, NULL, 0);
    check_enabled(0, "No pages");
    SetFocus(ui_item(ID_ADD));
    check_refused("No pages");
    bp_ui_update(3, 1, 0, NULL, 0);
    check_enabled(1, "Selected page");
    SetFocus(ui_item(ID_STRIP));
    ui.batch = 1;
    check_refused("During a save");
    ui.batch = 0;
    /* The save itself drops the keys that waited in the queue while it ran. */
    clear_events();
    hold(1, 0);
    post_key(ui_item(ID_STRIP), 'L', 0);
    post_key(ui_item(ID_STRIP), 'R', 0);
    check(bp_ui_cancel_pending() == 0, "Queued during a save", "the save was cancelled");
    hold(0, 0);
    check(ui.head == NULL, "Queued during a save", "a page action ran");
}

/* No key may stand for two commands. */
static void test_shortcuts(void) {
    size_t count = sizeof key_table / sizeof key_table[0], i, k;
    int unique = 1;
    for (i = 0; i < count; i++)
        for (k = i + 1; k < count; k++)
            if (key_table[i].key == key_table[k].key && key_table[i].fVirt == key_table[k].fVirt) unique = 0;
    check(unique, "Shortcut table", "a shortcut is used twice");
}

/* The smallest window and the dialog at 100 to 200 percent, with a long page count. */
static void test_layout(void) {
    static const int scales[] = {96, 120, 144, 192};
    static const DialogCase dialog = {.name = "Crop dialog layout", .key = VK_ESCAPE, .measure = 1};
    RECT smallest = {0, 0, 1, 1}, client;
    size_t i, k;
    for (i = 0; i < sizeof scales / sizeof scales[0]; i++) {
        on_restyle(scales[i], &smallest);
        bp_ui_update(1000, 999, 0, NULL, 0);
        check(crop_by_shortcut(&dialog, 0) == 1, dialog.name, "the dialog did not open once at this DPI");
        GetClientRect(ui.window, &client);
        if (client.right < ui_px(MIN_W) || client.bottom < ui_px(MIN_H)) {
            skips++;
            printf("SKIP window layout at %d DPI: this screen limits it to %ldx%ld\n", scales[i],
                (long)client.right, (long)client.bottom);
            continue;
        }
        check(client.right <= ui_px(MIN_W) + 1 && client.bottom <= ui_px(MIN_H) + 1,
            "Window layout", "the window is not at its smallest size");
        check_places(ui.window, "Window layout");
        for (k = 0; k < UI_CONTROL_COUNT; k++)
            if (ui_controls[k].row < 2 || ui_controls[k].id == ID_COUNT)
                check_text(ui_item(ui_controls[k].id), scales[i], DT_SINGLELINE, "Window layout");
    }
}

/* A batch can report several long file names. The old byte limit split the last name. */
static void test_status_utf8(void) {
    static const char tail[] = "\xe6\x9d\x8e.pdf (unsupported_pdf)    Check remaining files";
    static const char short_text[] = "Ready";
    char message[1022 + sizeof tail];
    WCHAR shown[1200];
    HWND status = ui_item(ID_STATUS);
    memset(message, 'x', 1022);
    memcpy(message + 1022, tail, sizeof tail);
    bp_ui_update(0, 0, 0, (const uint8_t *)message, sizeof message - 1);
    int n = GetWindowTextW(status, shown, 1200);
    check(n > 1022 && !wcscmp(shown + 1022, L"\x674e.pdf (unsupported_pdf)    Check remaining files"),
          "Long status", "a file name or trailing warning was truncated");
    check(SendMessageW(status, EM_GETLINECOUNT, 0, 0) > 1 && SendMessageW(status, EM_LINESCROLL, 0, 3)
          && SendMessageW(status, EM_GETFIRSTVISIBLELINE, 0, 0) > 0,
          "Long status", "the last errors cannot be reached by scrolling");
    bp_ui_update(0, 0, 0, (const uint8_t *)short_text, sizeof short_text - 1);
    GetWindowTextW(status, shown, 1200);
    check(!wcscmp(shown, L"Ready") && !SendMessageW(status, EM_GETFIRSTVISIBLELINE, 0, 0),
          "Short status", "the next status did not replace the long one");
}

int main(void) {
    if (!bp_ui_open()) {
        fprintf(stderr, "FAIL workspace did not open\n");
        return 1;
    }
    hold(0, 0);
    SetActiveWindow(ui.window);
    test_shortcuts();
    test_status_utf8();
    test_turns(3, 1, "Middle of three pages");
    test_turns(1, 0, "Only page");
    test_dialog_values();
    test_long_value();
    test_held_crop();
    test_unavailable();
    test_layout();
    clear_events();
    check(!IsWindowVisible(ui.window), "Cleanup", "the window was shown");
    bp_ui_close();
    if (failures) {
        fprintf(stderr, "windows_page_edits: %d of %d checks failed\n", failures, checks);
        return 1;
    }
    printf("windows_page_edits: %d checks passed, %d layouts skipped\n", checks, skips);
    return 0;
}
