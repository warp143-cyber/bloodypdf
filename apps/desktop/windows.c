/* Native Windows workspace. Collects actions for the Blood core and shows its state. */
#include "windows_actions.h"
#include <limits.h>

void bp_ui_close(void);
enum { EDIT_KEY_COUNT = 13 };
static const WCHAR class_name[] = L"BloodyPdfWorkspace";
static int key_held; /* Set by ui_dispatch. Valid only for a command sent by a shortcut. */

/* The first EDIT_KEY_COUNT keys also work while the target field has focus. */
static ACCEL key_table[] = {
    {FVIRTKEY | FCONTROL, 'O', ID_ADD}, {FVIRTKEY | FCONTROL, 'S', ID_SAVE},
    {FVIRTKEY | FCONTROL, 'Q', ID_QUIT}, {FVIRTKEY | FCONTROL | FSHIFT, 'P', ID_PHOTO},
    {FVIRTKEY | FALT, 'F', ID_FILE}, {FVIRTKEY, VK_F10, ID_FILE},
    /* The plus key types = without Shift on many keyboards. */
    {FVIRTKEY | FCONTROL, VK_OEM_PLUS, ID_ZOOM_IN}, {FVIRTKEY | FCONTROL | FSHIFT, VK_OEM_PLUS, ID_ZOOM_IN},
    {FVIRTKEY | FCONTROL, VK_ADD, ID_ZOOM_IN},
    {FVIRTKEY | FCONTROL, VK_OEM_MINUS, ID_ZOOM_OUT}, {FVIRTKEY | FCONTROL, VK_SUBTRACT, ID_ZOOM_OUT},
    {FVIRTKEY | FCONTROL, '0', ID_FIT}, {FVIRTKEY | FCONTROL, VK_NUMPAD0, ID_FIT},
    {FVIRTKEY | FCONTROL, 'Z', ID_UNDO},
    {FVIRTKEY | FCONTROL | FSHIFT, 'Z', ID_REDO}, {FVIRTKEY | FCONTROL, 'Y', ID_REDO},
    {FVIRTKEY | FCONTROL, 'D', ID_DUPLICATE}, {FVIRTKEY, VK_DELETE, ID_DELETE},
    {FVIRTKEY | FALT, VK_LEFT, ID_LEFT}, {FVIRTKEY | FALT, VK_RIGHT, ID_RIGHT},
    {FVIRTKEY | FCONTROL, 'L', ID_ROTATE_LEFT}, {FVIRTKEY | FCONTROL, 'R', ID_ROTATE_RIGHT},
    {FVIRTKEY | FCONTROL | FSHIFT, 'C', ID_CROP},
};

/* Marks the insertion point while a page is dragged. */
static void ui_draw_gap(HWND strip) {
    RECT r;
    HBRUSH brush;
    HDC dc;
    int top = (int)SendMessageW(strip, LB_GETTOPINDEX, 0, 0);
    int x = (ui.drag.gap - top) * ui.column;
    if (!ui.drag.on || !ui.drag.moved) return;
    GetClientRect(strip, &r);
    r.left = max(x - ui_px(2), 0);
    r.right = r.left + ui_px(4);
    dc = GetDC(strip);
    brush = CreateSolidBrush(ui.theme.accent);
    FillRect(dc, &r, brush);
    DeleteObject(brush);
    ReleaseDC(strip, dc);
}

static void drag_begin(HWND strip, int x) {
    int page = (int)SendMessageW(strip, LB_GETTOPINDEX, 0, 0) + x / ui.column;
    SetFocus(strip);
    if (ui.batch || page < 0 || page >= ui.pages) return;
    SendMessageW(strip, LB_SETCURSEL, (WPARAM)page, 0);
    ui.drag = (UiDrag){1, 0, page, x, x, page};
    SetCapture(strip);
    SetTimer(strip, DRAG_TIMER, 120, NULL);
}

static void drag_track(HWND strip, int x) {
    int top = (int)SendMessageW(strip, LB_GETTOPINDEX, 0, 0);
    int gap = min(top + (max(x, 0) + ui.column / 2) / ui.column, ui.pages);
    int was_moved = ui.drag.moved;
    if (!ui.drag.on) return;
    ui.drag.last_x = x;
    if (abs(x - ui.drag.start_x) >= max(GetSystemMetrics(SM_CXDRAG), ui_px(4))) ui.drag.moved = 1;
    if (gap == ui.drag.gap && was_moved == ui.drag.moved) return;
    ui.drag.gap = gap;
    InvalidateRect(strip, NULL, TRUE);
}

static void drag_scroll(HWND strip) {
    RECT r;
    int top = (int)SendMessageW(strip, LB_GETTOPINDEX, 0, 0), next = top;
    if (!ui.drag.on || !ui.drag.moved) return;
    GetClientRect(strip, &r);
    if (ui.drag.last_x < ui_px(20) && top > 0) next--;
    if (ui.drag.last_x > r.right - ui_px(20) && top + 1 < ui.pages) next++;
    if (next == top) return;
    SendMessageW(strip, LB_SETTOPINDEX, (WPARAM)next, 0);
    /* The list stops once its last page is in view, before next reaches the page count. */
    if ((int)SendMessageW(strip, LB_GETTOPINDEX, 0, 0) == top) return;
    InvalidateRect(strip, NULL, TRUE);
    drag_track(strip, ui.drag.last_x);
}

/* Once an event is queued, the next bp_ui_update sets the selection. Restoring the old
   one here would scroll a long strip away from the page that was just clicked. */
static void drag_finish(HWND strip, int x) {
    UiDrag done;
    int to, queued = 0;
    if (!ui.drag.on) return;
    drag_track(strip, x);
    done = ui.drag;
    drag_stop();
    to = done.gap > done.from ? done.gap - 1 : done.gap;
    if (done.moved && to != done.from) queued = push_event(EVENT_MOVE, done.from, to, NULL, 0);
    else if (done.from != ui.selected) queued = push_event(EVENT_SELECT, done.from, 0, NULL, 0);
    if (!queued) ui_sync_strip();
}

static LRESULT CALLBACK strip_proc(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    int x = (short)LOWORD(lp);
    LRESULT result;
    switch (m) {
    case WM_MOUSEWHEEL:
    case WM_MOUSEHWHEEL:
        /* Windows can send the wheel to the control with the focus instead of the pointer. */
        if (zoom_wheel(m, wp, lp)) return 0;
        break;
    case WM_LBUTTONDOWN:
    case WM_LBUTTONDBLCLK: drag_begin(w, x); return 0;
    case WM_MOUSEMOVE: drag_track(w, x); return 0;
    case WM_LBUTTONUP: drag_finish(w, x); return 0;
    case WM_CAPTURECHANGED: drag_cancel(); break;
    case WM_TIMER:
        if (wp != DRAG_TIMER) break;
        drag_scroll(w);
        return 0;
    }
    result = CallWindowProcW(ui.strip_base, w, m, wp, lp);
    if (m == WM_PAINT) ui_draw_gap(w);
    return result;
}

static void on_command(WPARAM wp, LPARAM lp) {
    int id = LOWORD(wp), code = HIWORD(wp), page;
    if (lp && id == ID_TARGET) {
        if (code == EN_SETFOCUS || code == EN_KILLFOCUS) InvalidateRect(ui.window, &ui.target, FALSE);
    } else if (lp && id == ID_STRIP) {
        if (code == LBN_SETFOCUS || code == LBN_KILLFOCUS) InvalidateRect(ui.window, &ui.strip, FALSE);
        page = (int)SendMessageW((HWND)lp, LB_GETCURSEL, 0, 0);
        if (code == LBN_SELCHANGE && page >= 0 && page != ui.selected)
            push_page_event(EVENT_SELECT, page, 0);
    } else if (id == IDOK) {
        id = GetDlgCtrlID(GetFocus());
        run_command(id == ID_TARGET ? ID_APPLY : id);
    } else if (!lp || code == BN_CLICKED || code == BN_DOUBLECLICKED) {
        /* Owner-drawn buttons report every second rapid click as a double click. */
        run_command(id);
    }
}

static void on_restyle(int dpi, const RECT *place) {
    if (ui.dpi != dpi) thumbnails_reset();
    ui.dpi = dpi;
    ui_theme_load();
    ui_style_children();
    if (place) SetWindowPos(ui.window, NULL, place->left, place->top, place->right - place->left,
        place->bottom - place->top, SWP_NOZORDER | SWP_NOACTIVATE);
    ui_layout();
    preview_render();
    RedrawWindow(ui.window, NULL, NULL, RDW_INVALIDATE | RDW_ALLCHILDREN);
}

static LRESULT draw_message(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    switch (m) {
    case WM_ERASEBKGND: return 1;
    case WM_PAINT: {
        PAINTSTRUCT p;
        HDC dc = BeginPaint(w, &p);
        ui_paint(dc, &p.rcPaint);
        EndPaint(w, &p);
        return 0;
    }
    case WM_PRINTCLIENT: {
        RECT rect;
        if (wp && GetClientRect(w, &rect)) ui_paint((HDC)wp, &rect);
        return 0;
    }
    case WM_MEASUREITEM:
        if (((MEASUREITEMSTRUCT *)lp)->CtlType != ODT_MENU) break;
        return ui_measure_menu((MEASUREITEMSTRUCT *)lp);
    case WM_MENUCHAR:
        if (!(HIWORD(wp) & MF_SYSMENU)) return ui_menu_key(wp, lp);
        break;
    case WM_DRAWITEM:
        if (((const DRAWITEMSTRUCT *)lp)->CtlType == ODT_MENU) return ui_draw_menu((const DRAWITEMSTRUCT *)lp);
        if (wp == ID_STRIP) ui_draw_card((const DRAWITEMSTRUCT *)lp);
        else ui_draw_button((const DRAWITEMSTRUCT *)lp);
        return TRUE;
    case WM_CTLCOLORSTATIC:
    case WM_CTLCOLOREDIT:
    case WM_CTLCOLORLISTBOX: return ui_control_color((HDC)wp, (HWND)lp);
    }
    return DefWindowProcW(w, m, wp, lp);
}

static void ui_min_size(MINMAXINFO *info) {
    RECT r = {0, 0, ui_px(MIN_W), ui_px(MIN_H)};
    AdjustWindowRectEx(&r, WS_OVERLAPPEDWINDOW, FALSE, 0);
    info->ptMinTrackSize = (POINT){r.right - r.left, r.bottom - r.top};
}

/* Size, scale and theme changes, plus the system menu. */
static LRESULT frame_message(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    WPARAM system = wp & 0xFFF0;
    switch (m) {
    case WM_GETMINMAXINFO: ui_min_size((MINMAXINFO *)lp); return 0;
    case WM_ENTERSIZEMOVE: ui.sizing = 1; return 0;
    case WM_EXITSIZEMOVE: ui.sizing = 0; preview_render(); return 0;
    case WM_SIZE: ui_layout(); preview_render(); return 0;
    case WM_DPICHANGED: on_restyle(HIWORD(wp), (const RECT *)lp); return 0;
    case WM_SYSCOLORCHANGE:
    case WM_SETTINGCHANGE: on_restyle(ui.dpi, NULL); return 0;
    case WM_SYSCOMMAND:
        /* An open menu, a move or a resize would hold up the work and take its Escape. */
        if (ui.batch && (system == SC_KEYMENU || system == SC_MOUSEMENU ||
                system == SC_MOVE || system == SC_SIZE)) return 0;
        break;
    }
    return draw_message(w, m, wp, lp);
}

static LRESULT CALLBACK window_proc(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    POINT at = {(short)LOWORD(lp), (short)HIWORD(lp)};
    HWND back = ui.last_focus;
    if (!ui.window) return DefWindowProcW(w, m, wp, lp);
    if (zoom_message(m, wp, lp)) return m == WM_SETCURSOR;
    switch (m) {
    case WM_COMMAND: if (lp || HIWORD(wp) != 1 || !key_held || !runs_once(LOWORD(wp))) on_command(wp, lp); return 0;
    case WM_TIMER: if (wp == TOOLS_TIMER) { tools_poll(); return 0; } break;
    case WM_CLOSE: request_quit(); return 0;
    case WM_SETFOCUS: SetFocus(back && IsWindowEnabled(back) ? back : ui_item(ID_ADD)); return 0;
    case WM_ACTIVATE:
        if (LOWORD(wp) == WA_INACTIVE && IsChild(w, GetFocus())) ui.last_focus = GetFocus();
        break;
    case WM_LBUTTONDOWN:
        if (PtInRect(&ui.target, at)) SetFocus(ui_item(ID_TARGET));
        break;
    }
    return frame_message(w, m, wp, lp);
}

/* Looks only at the end of the command line, because CommandLineToArgvW would load
   shell32.dll at every start. A path that ends the line and contains spaces is quoted. */
static int install_check_asked(void) {
    static const WCHAR option[] = L" --check-install";
    const WCHAR *line = GetCommandLineW();
    size_t length = wcslen(line), wanted = sizeof option / sizeof option[0] - 1;
    return length > wanted && !wcscmp(line + length - wanted, option);
}

/* The installer runs "BloodyPDF.exe --check-install" once. Exits with 0 if the bundled
   PDFium can be used, else 1. No window opens, and Windows shows no message of its own
   for a damaged file. */
static void check_install(void) {
    int ready;
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
    ready = bp_render_ready();
    bp_render_cleanup();
    ExitProcess(ready ? 0 : 1);
}

int32_t bp_ui_open(void) {
    WNDCLASSW c = {.style = CS_HREDRAW | CS_VREDRAW, .lpfnWndProc = window_proc,
        .hInstance = GetModuleHandleW(NULL), .lpszClassName = class_name};
    if (ui.window) return 1;
    if (install_check_asked()) check_install();
    ui_dpi_aware();
    c.hCursor = LoadCursorW(NULL, (LPCWSTR)IDC_ARROW);
    c.hIcon = LoadIconW(c.hInstance, MAKEINTRESOURCEW(1)); /* The icon in package.blood. */
    if (!RegisterClassW(&c) && GetLastError() != ERROR_CLASS_ALREADY_EXISTS) return 0;
    ui.window = CreateWindowExW(0, class_name, L"BloodyPDF - Workspace",
        WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN, CW_USEDEFAULT, CW_USEDEFAULT, START_W, START_H,
        NULL, NULL, c.hInstance, NULL);
    ui.keys = CreateAcceleratorTableW(key_table, (int)(sizeof key_table / sizeof key_table[0]));
    ui.edit_keys = CreateAcceleratorTableW(key_table, EDIT_KEY_COUNT);
    if (!ui.window || !ui.keys || !ui.edit_keys || !ui_create_children()) {
        bp_ui_close();
        return 0;
    }
    ui.strip_base = (WNDPROC)SetWindowLongPtrW(ui_item(ID_STRIP), GWLP_WNDPROC, (LONG_PTR)strip_proc);
    on_restyle(ui_window_dpi(), NULL);
    ui_start_size();
    ui_refresh();
    ShowWindow(ui.window, SW_SHOWNORMAL);
    SetForegroundWindow(ui.window);
    return 1;
}

/* Windows tracks frame buttons, scroll bars and context menus in its own message loop,
   which can take Escape. No press reaches it, so the close button quits when pressed. */
static int drop_mouse(const MSG *m) {
    int twice = m->message == WM_NCLBUTTONDBLCLK;
    if ((twice || m->message == WM_NCLBUTTONDOWN) && m->wParam == HTCLOSE) ui.quit = 1;
    if (twice && m->wParam == HTSYSMENU) ui.quit = 1;
    return (m->message >= WM_NCLBUTTONDOWN && m->message <= WM_NCRBUTTONDBLCLK) ||
        (m->message >= WM_LBUTTONDOWN && m->message <= WM_RBUTTONDBLCLK);
}

/* Swallows clicks and keys made during a save so that they cannot start a second one or
   edit pages later. Ctrl+Q, Alt+F4 and the close button still quit. */
static int drop_input(const MSG *m) {
    if (m->message == WM_KEYDOWN && m->wParam == 'Q' && GetKeyState(VK_CONTROL) < 0) ui.quit = 1;
    if (m->message == WM_SYSKEYDOWN && m->wParam == VK_F4 && (HIWORD(m->lParam) & KF_ALTDOWN)) ui.quit = 1;
    if (m->message == WM_KEYDOWN || m->message == WM_SYSKEYDOWN) return 1;
    /* The menu key opens a context menu when it is released. */
    if (m->message == WM_CONTEXTMENU || (m->message == WM_KEYUP && m->wParam == VK_APPS)) return 1;
    return drop_mouse(m);
}

static void discard_input(void) {
    MSG m;
    while (PeekMessageW(&m, NULL, WM_KEYDOWN, WM_KEYDOWN, PM_REMOVE)) drop_input(&m);
    while (PeekMessageW(&m, NULL, WM_SYSKEYDOWN, WM_SYSKEYDOWN, PM_REMOVE)) drop_input(&m);
    while (PeekMessageW(&m, NULL, WM_LBUTTONDOWN, WM_LBUTTONDBLCLK, PM_REMOVE)) continue;
    while (PeekMessageW(&m, NULL, WM_MOUSEWHEEL, WM_MOUSEHWHEEL, PM_REMOVE)) continue;
    if (GetCapture() == ui.window) ReleaseCapture(); /* The release may be among them. */
}

static int32_t take_event(void) {
    UiEvent *e = ui.current = ui.head;
    int image = e->kind == EVENT_JPEG || e->kind == EVENT_PNG;
    ui.head = e->next;
    if (!ui.head) ui.tail = NULL;
    ui.flush = image || e->kind == EVENT_SAVE;
    ui.importing = e->kind == EVENT_ADD && ui.head && ui.head->kind == EVENT_ADD;
    if (e->kind == EVENT_ADD) ui_set_status(L"Adding files\x2026");
    if (e->kind == EVENT_SAVE) ui_set_status(L"Saving a copy\x2026");
    if (image) ui_set_status(L"Saving the page image\x2026");
    if (e->kind == EVENT_PHOTO) ui_set_status(L"Applying photo settings\x2026");
    if (e->kind == EVENT_ADD || ui.flush) SetCursor(LoadCursorW(NULL, (LPCWSTR)IDC_WAIT));
    return e->kind;
}

static void ui_dispatch(MSG *m) {
    HWND focus = GetFocus();
    int editing = focus == ui_item(ID_TARGET) || focus == ui_item(ID_STATUS);
    HACCEL keys = editing ? ui.edit_keys : ui.keys;
    key_held = (m->message == WM_KEYDOWN || m->message == WM_SYSKEYDOWN) && (HIWORD(m->lParam) & KF_REPEAT);
    if (key_held && m->wParam == VK_RETURN && runs_once(GetDlgCtrlID(GetFocus()))) return;
    if (m->message == WM_CHAR && editing && m->hwnd == focus && ui_select_all(focus, m->wParam)) return;
    if (TranslateAcceleratorW(ui.window, keys, m) || IsDialogMessageW(ui.window, m)) return;
    TranslateMessage(m);
    DispatchMessageW(m);
}

/* Handles the messages that arrived during an add. While batch is set, commands and page
   actions are refused, but repaint, quit, focus moves and typing a target still work. */
static void drain_batch(void) {
    MSG m;
    ui.batch = 1;
    while (!ui.quit && PeekMessageW(&m, NULL, 0, 0, PM_REMOVE)) {
        if (m.message == WM_QUIT) ui.quit = 1;
        else ui_dispatch(&m);
    }
    /* A button still held down must not act on the new page when it is released. */
    ReleaseCapture();
    /* Arrow keys move the list selection even though the core never hears of it. */
    ui_sync_strip();
    ui.batch = 0;
}

int32_t bp_ui_next(void) {
    MSG m;
    int changed_pages = ui.current && (ui.current->kind == EVENT_ADD || ui.current->kind == EVENT_PHOTO);
    free(ui.current);
    ui.current = NULL;
    if (!ui.window) return 0;
    SetCursor(LoadCursorW(NULL, (LPCWSTR)IDC_ARROW));
    if (ui.flush) discard_input();
    /* Also runs after the last file, whose page the waiting input was not meant for. A
       save queued behind its target starts at once, which leaves Escape and close for
       bp_ui_cancel_pending. */
    if (changed_pages) drain_batch();
    while (!ui.quit && !ui.head) {
        if (GetMessageW(&m, NULL, 0, 0) <= 0) ui.quit = 1;
        else ui_dispatch(&m);
    }
    return ui.quit ? 0 : take_event();
}

/* Called after preparation and once more after staging, before publication. Handles the
   waiting window messages and returns 1 for Escape or a close request, else 0. */
int32_t bp_ui_cancel_pending(void) {
    MSG m;
    int cancelled = 0;
    if (!ui.window) return 0;
    ui.batch = 1;
    while (PeekMessageW(&m, NULL, 0, 0, PM_REMOVE)) {
        if (m.message == WM_QUIT) ui.quit = 1;
        else if (m.message == WM_KEYDOWN && m.wParam == VK_ESCAPE) cancelled = 1;
        else if (!drop_input(&m)) ui_dispatch(&m);
    }
    ui.batch = 0;
    return cancelled || ui.quit;
}

uint64_t bp_ui_a(void) { return ui.current ? ui.current->a : 0; }
uint64_t bp_ui_b(void) {
    if (ui.current && ui.current->kind == EVENT_ADD) return (uint64_t)ui.importing;
    if (ui.current && ui.current->kind == EVENT_TARGET) return ui.head && ui.head->kind == EVENT_SAVE;
    return ui.current ? ui.current->b : 0;
}
uint64_t bp_ui_len(void) { return ui.current ? ui.current->len : 0; }
void bp_ui_copy(uint8_t *out, size_t n) {
    if (out && ui.current) memcpy(out, ui.current->text, min(n, ui.current->len));
}

void bp_ui_update(uint64_t pages, uint64_t selected, uint64_t flags, const uint8_t *status, size_t n) {
    WCHAR small[1024], *text = small;
    int chars = 0;
    if (!ui.window) return;
    drag_stop(); /* ui_refresh selects the new page below. */
    ui.pages = (int)min(pages, (uint64_t)INT_MAX - 1);
    ui.selected = ui.pages ? (int)min(selected, (uint64_t)ui.pages - 1) : 0;
    ui.flags = flags;
    preview_render();
    ui_refresh();
    /* A failed import can include many paths. Convert the complete UTF-8 message
       so a file name or a later failure is never cut at an arbitrary byte. */
    if (status && n) {
        if (n >= sizeof small / sizeof small[0]) text = n < INT_MAX ? malloc((n + 1) * sizeof *text) : NULL;
        if (text) chars = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)status, (int)n, text, (int)n);
    }
    if (status && n && !chars) {
        ui_set_status(L"Could not display the full report. Try fewer files at a time.");
    } else {
        text[chars] = 0;
        ui_set_status(text);
    }
    if (text != small) free(text);
    if (!ui.flush) return;
    /* The write may start next and block painting, so show the pending state now. */
    RedrawWindow(ui.window, NULL, NULL, RDW_UPDATENOW | RDW_ALLCHILDREN);
    GdiFlush();
}

/* The following bp_ui_update renders the selected page from the new bytes. */
void bp_ui_preview(const uint8_t *pdf, size_t n) {
    if (ui.window) preview_load(pdf, n);
}

void bp_ui_close(void) {
    UiEvent *e;
    tools_detach();
    if (ui.window) DestroyWindow(ui.window);
    if (ui.keys) DestroyAcceleratorTable(ui.keys);
    if (ui.edit_keys) DestroyAcceleratorTable(ui.edit_keys);
    preview_load(NULL, 0);
    bp_render_cleanup();
    ui_theme_free();
    free(ui.current);
    while ((e = ui.head) != NULL) {
        ui.head = e->next;
        free(e);
    }
    ZeroMemory(&ui, sizeof ui);
    ZeroMemory(&photo_applied, sizeof photo_applied);
    UnregisterClassW(class_name, GetModuleHandleW(NULL));
}
