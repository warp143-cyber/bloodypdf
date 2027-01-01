/* Checks the zoom of the page preview in the Windows workspace on a hidden window. The zoom is
   read from pictures of the panes, and controls are found by their name, so the program also
   builds without them. Needs pdfium.dll beside it. No arguments. Returns 0 when all pass. */
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0601
#endif
#include <windows.h>
#include <math.h>
#include <oleacc.h>
#include <stdarg.h>
#include <stdio.h>

/* bp_ui_open shows its window. Only child windows may change visibility here. */
static BOOL WINAPI fixture_show(HWND w, int command) {
    return GetWindowLongPtrW(w, GWL_STYLE) & WS_CHILD ? ShowWindow(w, command) : FALSE;
}

static BOOL WINAPI fixture_foreground(HWND w) {
    (void)w;
    return TRUE;
}

/* Colours of two high contrast themes of Windows 11, dark and light. */
enum { THEME_NORMAL, THEME_DARK, THEME_LIGHT, THEME_COUNT };
static int fixture_theme, fixture_track = -1;

static BOOL WINAPI fixture_parameters(UINT action, UINT n, void *out, UINT flags) {
    BOOL ok = SystemParametersInfoW(action, n, out, flags);
    if (action == SPI_GETHIGHCONTRAST) ((HIGHCONTRASTW *)out)->dwFlags = fixture_theme ? HCF_HIGHCONTRASTON : 0;
    return ok;
}

static DWORD WINAPI fixture_color(int index) {
    int light = fixture_theme == THEME_LIGHT;
    if (fixture_theme == THEME_NORMAL) return GetSysColor(index);
    switch (index) {
    case COLOR_WINDOW: return light ? RGB(255, 250, 239) : RGB(0, 0, 0);
    case COLOR_WINDOWTEXT: return light ? RGB(61, 61, 61) : RGB(255, 255, 255);
    case COLOR_GRAYTEXT: return light ? RGB(103, 103, 103) : RGB(166, 166, 166);
    case COLOR_HIGHLIGHT: return light ? RGB(144, 57, 9) : RGB(214, 180, 253);
    case COLOR_HIGHLIGHTTEXT: return light ? RGB(255, 245, 227) : RGB(43, 43, 43);
    default: return GetSysColor(index);
    }
}

/* Windows fills in nTrackPos only while a person drags the box of a scroll bar. */
static BOOL WINAPI fixture_scroll_info(HWND w, int bar, SCROLLINFO *info) {
    BOOL ok = GetScrollInfo(w, bar, info);
    if (ok && fixture_track >= 0) info->nTrackPos = fixture_track;
    return ok;
}

/* The state of the mouse button. The messages here come from no real button. */
static int fixture_button;

static SHORT WINAPI fixture_key_state(int key) {
    if (key != VK_LBUTTON && key != VK_RBUTTON) return GetAsyncKeyState(key);
    return (SHORT)(fixture_button ? -32768 : 0);
}

#define GetAsyncKeyState fixture_key_state
#define ShowWindow fixture_show
#define SetForegroundWindow fixture_foreground
#define SystemParametersInfoW fixture_parameters
#define GetSysColor fixture_color
#define GetScrollInfo fixture_scroll_info
#if __has_include("../../apps/desktop/windows_zoom.h")
#define bp_render_part fixture_render_part
#endif
#include "../../apps/desktop/windows.c"
#undef GetScrollInfo
#include "windows_zoom_view.h"

/* Pages wider than fail_above pixels fail to render. 0 is no limit. */
static int fail_above, renders;

#ifdef bp_render_part
#undef bp_render_part
HBITMAP bp_render_part(const uint8_t *pdf, size_t length, uint64_t index, int width, int height, const RECT *part);

HBITMAP fixture_render_part(const uint8_t *pdf, size_t length, uint64_t index, int width, int height, const RECT *part) {
    renders++;
    return fail_above && width > fail_above ? NULL : bp_render_part(pdf, length, index, width, height, part);
}
#endif

enum { PAGES = 3, WIDE = 900, HIGH = 500, STEP_COUNT = 11, MEMORY_LIMIT_MB = 100 };

static const int steps[STEP_COUNT] = {25, 33, 50, 67, 75, 100, 125, 150, 200, 300, 400};
static const WCHAR *const names[] = {L"Zoom out", L"Zoom in", L"Fit page"};
static const char status[] = "original 12,345 B    estimate 12,345 B";

/* At 100 percent the first page is wider than half the preview but not than all of it. */
static const TestPage first[] = {{480, 210, 8, 40}, {480, 210, 8, 90}, {300, 400, 8, 140}};
static const TestPage edited[] = {{480, 210, 8, 50}, {480, 210, 8, 100}, {300, 400, 8, 150}};
static const TestPage smaller[] = {{480, 210, 8, 45}, {480, 210, 8, 95}, {300, 400, 8, 145}};
static TestPdf first_pdf, edited_pdf, smaller_pdf;
static const TestPage *shown_page;

static void clear_events(void) {
    UiEvent *e;
    while ((e = ui.head) != NULL) {
        ui.head = e->next;
        free(e);
    }
    ui.tail = NULL;
}

static void update(int pages, int selected) {
    bp_ui_update((uint64_t)pages, (uint64_t)selected, FLAG_SAVE | FLAG_UNDO,
        (const uint8_t *)status, sizeof status - 1);
    settle();
}

static void load(const TestPdf *pdf, const TestPage *pages, int count, int selected) {
    bp_ui_preview(pdf->bytes, pdf->len);
    update(count, selected);
    shown_page = &pages[selected];
}

/* The core sends the smaller copy after the document and before the update. */
static void load_pair(int mode, int selected) {
    bp_ui_preview(first_pdf.bytes, first_pdf.len);
    if (mode) bp_ui_compare((uint64_t)mode, mode == 2 ? smaller_pdf.bytes : NULL, mode == 2 ? smaller_pdf.len : 0);
    update(PAGES, selected);
    shown_page = &first[selected];
}

static void clear_document(void) {
    bp_ui_preview(NULL, 0);
    update(0, 0);
}

static void resize(int wide, int high) {
    RECT r = {0, 0, ui_px(wide), ui_px(high)};
    AdjustWindowRectEx(&r, WS_OVERLAPPEDWINDOW, FALSE, 0);
    SetWindowPos(ui.window, NULL, 0, 0, r.right - r.left, r.bottom - r.top, SWP_NOZORDER | SWP_NOACTIVATE);
    settle();
}

static void change_dpi(int dpi) {
    RECT r = {0, 0, 1, 1};
    test_dpi = dpi;
    SendMessageW(ui.window, WM_DPICHANGED, MAKEWPARAM(dpi, dpi), (LPARAM)&r);
    settle();
}

/* A fresh document at Fit. mode is the comparison. */
static void restart(int mode) {
    clear_document();
    resize(WIDE, HIGH);
    load_pair(mode, 0);
    SetFocus(ui_item(ID_STRIP));
    clear_events();
}

static const TestPage *after_page(void) {
    return compare.mode == COMPARE_SAME ? shown_page : &smaller[shown_page - first];
}

static Shown see(const char *name) {
    Shown s;
    check(look(0, shown_page, &s), name, "the preview shows too little of the page to measure it");
    return s;
}

static Shown see_after(const char *name) {
    Shown s;
    check(look(1, after_page(), &s), name, "the After pane shows too little of the page to measure it");
    return s;
}

/* Only edges between cells are measured, so up to two pixels can be missing. */
static double slack(const Shown *s) {
    return 0.002 + 3.0 / max(min(s->seen.right - s->seen.left, s->seen.bottom - s->seen.top), 1);
}

static double percent_of(const Shown *s) { return s->scale * 7200 / test_dpi; }

static void check_percent(const Shown *s, int percent, const char *name) {
    double across = percent_of(s), down = s->scale_y * 7200 / test_dpi;
    check(zoom_text() == percent, name, "the text shows %d%% instead of %d%%", zoom_text(), percent);
    check(fabs(across - percent) <= percent * slack(s) && fabs(down - percent) <= percent * slack(s), name,
        "the page is shown at %.1f%% by %.1f%% instead of %d%%", across, down, percent);
}

/* px is how far the picture may be off. */
static void check_near(double got, double want, double scale, double px, const char *name, const char *what) {
    check(fabs(got - want) * scale <= px, name, "%s is %.1f pt instead of %.1f pt, %.1f pixels off",
        what, got, want, (got - want) * scale);
}

static void check_same_place(const Shown *a, const Shown *b, double px, const char *name) {
    check_near(across_at(b, b->box.left), across_at(a, a->box.left), a->scale, px, name, "the left edge of the view");
    check_near(down_at(b, b->box.top), down_at(a, a->box.top), a->scale, px, name, "the top edge of the view");
}

/* The core learns of an action only through the queue. Without an event, the saved file, the
   undo history and the size estimate cannot change. */
static void check_no_effect(const char *name) {
    WCHAR text[128] = L"";
    char narrow[128] = "";
    GetWindowTextW(ui_item(ID_STATUS), text, 128);
    WideCharToMultiByte(CP_UTF8, 0, text, -1, narrow, 128, NULL, NULL);
    check(ui.head == NULL, name, "event %d reached the core", ui.head ? (int)ui.head->kind : 0);
    check(strcmp(narrow, status) == 0, name, "the status changed to \"%s\"", narrow);
    check(IsWindowEnabled(ui_item(ID_UNDO)) && !IsWindowEnabled(ui_item(ID_REDO)), name, "Undo or Redo changed");
    clear_events();
}

/* The next step, or 0 at the limit. */
static int next_step(int now, int direction) {
    int i;
    if (direction > 0) {
        for (i = 0; i < STEP_COUNT; i++)
            if (steps[i] > now) return steps[i];
    } else {
        for (i = STEP_COUNT - 1; i >= 0; i--)
            if (steps[i] < now) return steps[i];
    }
    return 0;
}

static int is_on(const WCHAR *name) {
    HWND w = button(name);
    return w && IsWindowEnabled(w);
}

/* Without the controls a test ends here with one failed check. */
static int zoom_to(int percent, const char *name) {
    int i;
    click(L"Fit page");
    if (zoom_text() == percent) click(percent < 400 ? L"Zoom in" : L"Zoom out"); /* Fit can round to a step. */
    for (i = 0; i < STEP_COUNT && zoom_text() != percent; i++)
        click(zoom_text() < percent ? L"Zoom in" : L"Zoom out");
    return check(zoom_text() == percent, name, "the buttons do not reach %d%%", percent);
}

static POINT spot(const Shown *s, double x, double y) {
    return (POINT){s->box.left + (int)((s->box.right - s->box.left) * x),
        s->box.top + (int)((s->box.bottom - s->box.top) * y)};
}

static void check_accessible_name(HWND w, const WCHAR *want, const char *name) {
    IAccessible *object = NULL;
    VARIANT self = {.vt = VT_I4};
    BSTR found = NULL;
    if (SUCCEEDED(AccessibleObjectFromWindow(w, (DWORD)OBJID_CLIENT, &IID_IAccessible, (void **)&object)) && object) {
        object->lpVtbl->get_accName(object, self, &found);
        object->lpVtbl->Release(object);
    }
    check(found && wcscmp(found, want) == 0, name, "a screen reader hears \"%ls\" instead of \"%ls\"",
        found ? found : L"", want);
    SysFreeString(found);
}

static void test_controls(void) {
    static const char name[] = "Controls";
    WCHAR text[16] = L"";
    int i;
    restart(0);
    for (i = 0; i < 3; i++) {
        HWND w = button(names[i]);
        RECT r;
        if (!check(w != NULL, name, "there is no %ls button", names[i])) continue;
        r = place_of(w);
        check(has_style(w, WS_VISIBLE) && has_style(w, WS_TABSTOP), name, "%ls is hidden or has no tab stop", names[i]);
        check(r.top - ui.preview.bottom <= ui_px(48) && ui.preview.top - r.bottom <= ui_px(48), name,
            "%ls is not near the preview", names[i]);
        check_accessible_name(w, names[i], name);
    }
    if (!check(zoom_label() != NULL, name, "no label shows the zoom")) return;
    GetWindowTextW(zoom_label(), text, 16);
    check(has_style(zoom_label(), WS_VISIBLE), name, "the zoom is hidden");
    check_accessible_name(zoom_label(), text, name);
}

static void test_contrast(void) {
    static const struct { UINT state; double limit; const char *name; } states[] = {
        {0, 4.5, "Contrast"}, {ODS_FOCUS, 4.5, "Contrast with focus"},
        {ODS_SELECTED, 4.5, "Contrast while pressed"}, {ODS_DISABLED, 3, "Contrast at the limit"},
    };
    size_t i, k;
    restart(0);
    for (fixture_theme = 0; fixture_theme < THEME_COUNT; fixture_theme++) {
        SendMessageW(ui.window, WM_SETTINGCHANGE, SPI_SETHIGHCONTRAST, 0);
        settle();
        for (i = 0; i < sizeof states / sizeof states[0]; i++)
            for (k = 0; k < 3; k++) {
                double ratio = button(names[k]) ? text_contrast(button(names[k]), states[i].state) : 0;
                check(ratio >= states[i].limit, states[i].name, "%ls has %.1f in theme %d", names[k], ratio, fixture_theme);
            }
        check(zoom_label() && text_contrast(zoom_label(), 0) >= 4.5, "Contrast", "the zoom text is unreadable in theme %d",
            fixture_theme);
    }
    fixture_theme = THEME_NORMAL;
    SendMessageW(ui.window, WM_SETTINGCHANGE, SPI_SETHIGHCONTRAST, 0);
    settle();
}

static void check_limits(int percent, const char *name) {
    check(is_on(L"Zoom in") == (percent < 400), name, "Zoom in has the wrong state at %d%%", percent);
    check(is_on(L"Zoom out") == (percent > 25), name, "Zoom out has the wrong state at %d%%", percent);
}

/* Follows every step from Fit to the end and compares each with the picture. */
static void walk(int direction, const char *name) {
    const WCHAR *way = direction > 0 ? L"Zoom in" : L"Zoom out";
    int percent = zoom_text(), want;
    Shown s;
    while ((want = next_step(percent, direction)) != 0) {
        click(way);
        s = see(name);
        check_percent(&s, want, name);
        check_limits(want, name);
        percent = want;
    }
    press(direction > 0 ? VK_ADD : VK_SUBTRACT, 1, 0);
    check(zoom_text() == percent, name, "a key went past the limit to %d%%", zoom_text());
    SetFocus(ui_item(ID_STRIP));
}

static void test_steps(void) {
    static const char name[] = "Steps";
    Shown fit, s;
    int percent;
    restart(0);
    percent = zoom_text();
    fit = see(name);
    if (!check(percent > 0, name, "no zoom is shown for Fit")) return;
    check(fabs(percent_of(&fit) - percent) <= 0.6 + percent * slack(&fit), name,
        "Fit shows %d%% for %.1f%%", percent, percent_of(&fit));
    walk(1, "Steps up from Fit");
    click(L"Fit page");
    check(zoom_text() == percent, name, "Fit page shows %d%% instead of %d%%", zoom_text(), percent);
    s = see(name);
    check(EqualRect(&s.seen, &fit.seen), name, "Fit page shows the page elsewhere than at the start");
    walk(-1, "Steps down from Fit");
    walk(1, "Steps up from 25%");
    walk(-1, "Steps down from 400%");
    check_no_effect(name);
}

/* Fit can lie beyond both ends of the steps. */
static void test_beyond(void) {
    static const TestPage extreme[] = {{24, 12, 1, 60}, {14400, 7200, 240, 70}};
    static const char name[] = "Fit beyond the steps";
    TestPdf pdf = make_pdf(extreme, 2);
    restart(0);
    load(&pdf, extreme, 2, 0);
    check(zoom_text() > 400 && !is_on(L"Zoom in") && is_on(L"Zoom out"), name, "wrong buttons at %d%%", zoom_text());
    click(L"Zoom out");
    check(zoom_text() == 400, name, "Zoom out leads to %d%%", zoom_text());
    click(L"Fit page");
    load(&pdf, extreme, 2, 1);
    check(zoom_text() > 0 && zoom_text() < 25 && is_on(L"Zoom in") && !is_on(L"Zoom out"), name,
        "wrong buttons at %d%%", zoom_text());
    click(L"Zoom in");
    check(zoom_text() == 25, name, "Zoom in leads to %d%%", zoom_text());
    free(pdf.bytes);
}

static void test_keys(void) {
    static const struct { const char *name; WPARAM key; int shift, want; } cases[] = {
        {"Ctrl and plus", VK_OEM_PLUS, 1, 125}, {"Ctrl and =", VK_OEM_PLUS, 0, 125},
        {"Ctrl and number pad plus", VK_ADD, 0, 125}, {"Ctrl and minus", VK_OEM_MINUS, 0, 75},
        {"Ctrl and number pad minus", VK_SUBTRACT, 0, 75}, {"Ctrl and 0", '0', 0, 0},
        {"Ctrl and number pad 0", VK_NUMPAD0, 0, 0},
    };
    int focus[] = {ID_STRIP, ID_ADD, ID_CROP}, fit;
    size_t i, k;
    restart(0);
    fit = zoom_text();
    for (i = 0; i < sizeof cases / sizeof cases[0]; i++)
        for (k = 0; k < (i ? 1 : sizeof focus / sizeof focus[0]); k++) {
            if (!zoom_to(100, cases[i].name)) return;
            SetFocus(ui_item(focus[k]));
            press(cases[i].key, 1, cases[i].shift);
            check(zoom_text() == (cases[i].want ? cases[i].want : fit), cases[i].name, "it leads to %d%%", zoom_text());
        }
    /* Zooming with Enter ends on a disabled button, which cannot keep the focus. */
    if (!zoom_to(300, "Focus at the limit")) return;
    SetFocus(button(L"Zoom in"));
    press(VK_RETURN, 0, 0);
    check(zoom_text() == 400, "Focus at the limit", "Enter on Zoom in leads to %d%%", zoom_text());
    check(GetFocus() && IsWindowEnabled(GetFocus()) && IsChild(ui.window, GetFocus()), "Focus at the limit", "the focus is lost");
    check_no_effect("Keys");
}

/* The same characters must arrive as in a field of a program without zoom. */
static void test_typing(void) {
    static const WPARAM keys[] = {'2', VK_OEM_PLUS, VK_OEM_MINUS, '0', VK_ADD, VK_SUBTRACT, VK_NUMPAD0};
    static const char name[] = "Typing in the target field";
    HWND field = ui_item(ID_TARGET);
    WCHAR text[32], want[32] = L"";
    int before;
    size_t i;
    restart(0);
    before = zoom_text();
    for (i = 0; i < sizeof keys / sizeof keys[0]; i++)
        want[i] = (WCHAR)(MapVirtualKeyW((UINT)keys[i], MAPVK_VK_TO_CHAR) & 0xFFFF);
    want[6] = L'0'; /* Num Lock is off in this thread, but the key code already says 0. */
    SetWindowTextW(field, L"");
    SetFocus(field);
    for (i = 0; i < sizeof keys / sizeof keys[0]; i++) press(keys[i], 0, 0);
    GetWindowTextW(field, text, 32);
    check(wcscmp(text, want) == 0, name, "the field holds \"%ls\" instead of \"%ls\"", text, want);
    check(zoom_text() == before, name, "typing changed the zoom to %d%%", zoom_text());
    press(VK_OEM_MINUS, 1, 0);
    press('0', 1, 0);
    GetWindowTextW(field, text, 32);
    check(wcscmp(text, want) == 0, name, "a shortcut changed the text to \"%ls\"", text);
    SetWindowTextW(field, L"");
    check_no_effect(name);
}

/* The page point under the pointer stays there. */
static void test_wheel_zoom(void) {
    static const char name[] = "Ctrl and wheel";
    int targets[] = {0, ID_STRIP, ID_ADD}, i;
    Shown a, b;
    POINT at;
    restart(0);
    if (!zoom_to(200, name)) return;
    a = see(name);
    for (i = 0; i < 3; i++) {
        /* Windows can also send the wheel to the control with the focus. */
        at = spot(&a, i ? 0.7 : 0.25, i ? 0.3 : 0.75);
        wheel_to(i ? ui_item(targets[i]) : window_at(at), at, WHEEL_DELTA, MK_CONTROL);
        settle();
        b = see(name);
        check_percent(&b, 300, name);
        check_near(across_at(&b, at.x), across_at(&a, at.x), b.scale, 4, name, "the page across under the pointer");
        check_near(down_at(&b, at.y), down_at(&a, at.y), b.scale, 4, name, "the page down under the pointer");
        wheel(at, -WHEEL_DELTA, MK_CONTROL);
        b = see(name);
        check_percent(&b, 200, name);
        check_same_place(&a, &b, 4, name);
    }
    wheel(at, 40, MK_CONTROL);
    wheel(at, 40, MK_CONTROL);
    check(zoom_text() == 200, name, "two thirds of a step lead to %d%%", zoom_text());
    wheel(at, 40, MK_CONTROL);
    check(zoom_text() == 300, name, "three thirds of a step lead to %d%%", zoom_text());
    wheel(at, 20 * WHEEL_DELTA, MK_CONTROL);
    check(zoom_text() == 400, name, "a long turn leads to %d%%", zoom_text());
    wheel(at, -20 * WHEEL_DELTA, MK_CONTROL);
    check(zoom_text() == 25, name, "a long turn back leads to %d%%", zoom_text());
    check_no_effect(name);
}

/* Which edges of the page are in view: bits 1 left, 2 top, 4 right and 8 bottom. */
static int edges(const Shown *s) {
    const TestPage *p = shown_page;
    double px = 2.5 / s->scale;
    return (fabs(across_at(s, s->box.left)) <= px ? 1 : 0) | (fabs(down_at(s, s->box.top)) <= px ? 2 : 0)
        | (fabs(across_at(s, s->box.right) - p->w) <= px ? 4 : 0)
        | (fabs(down_at(s, s->box.bottom) - p->h) <= px ? 8 : 0);
}

static void send_bar(int vertical, int code) {
    SendMessageW(ui.window, vertical ? WM_VSCROLL : WM_HSCROLL, MAKEWPARAM(code, max(fixture_track, 0)),
        (LPARAM)scroll_bar(vertical));
    settle();
}

/* dx and dy are the directions, and the page must move by at most one view. */
static void check_moved(Shown *before, int dx, int dy, const char *name, const char *how) {
    Shown s = see(name);
    double x = across_at(&s, s.box.left) - across_at(before, before->box.left);
    double y = down_at(&s, s.box.top) - down_at(before, before->box.top);
    double px = 2.5 / s.scale, wide = (s.box.right - s.box.left) / s.scale + px, high = (s.box.bottom - s.box.top) / s.scale + px;
    int right = dx ? x * dx > px && x * dx <= wide : fabs(x) <= px;
    int down = dy ? y * dy > px && y * dy <= high : fabs(y) <= px;
    check(right && down, name, "%s moves the page by %.1f, %.1f pt", how, x, y);
    *before = s;
}

static void test_wheel_move(void) {
    static const char name[] = "Moving with the wheel";
    static const struct { int delta, keys, edge; } ends[] = {
        {WHEEL_DELTA, 0, 2}, {-WHEEL_DELTA, 0, 8}, {WHEEL_DELTA, MK_SHIFT, 1}, {-WHEEL_DELTA, MK_SHIFT, 4},
    };
    Shown s;
    POINT at;
    int i, k;
    restart(0);
    if (!zoom_to(400, name)) return;
    s = see(name);
    at = spot(&s, 0.5, 0.5);
    wheel(at, -WHEEL_DELTA, 0);
    check_moved(&s, 0, 1, name, "the wheel towards you");
    wheel(at, WHEEL_DELTA, 0);
    check_moved(&s, 0, -1, name, "the wheel away from you");
    wheel(at, -WHEEL_DELTA, MK_SHIFT);
    check_moved(&s, 1, 0, name, "Shift and the wheel towards you");
    wheel(at, WHEEL_DELTA, MK_SHIFT);
    check_moved(&s, -1, 0, name, "Shift and the wheel away from you");
    for (i = 0; i < 4; i++) {
        for (k = 0; k < 100; k++) wheel_to(window_at(at), at, ends[i].delta, ends[i].keys);
        settle();
        s = see(name);
        check(edges(&s) & ends[i].edge, name, "edge %d of the page is not reached", ends[i].edge);
    }
    check_percent(&s, 400, name);
    check_no_effect(name);
}

static void check_bar(int vertical, const char *name) {
    SCROLLINFO info = {.cbSize = sizeof info, .fMask = SIF_ALL};
    HWND bar = scroll_bar(vertical);
    Shown s = see(name);
    double page = vertical ? shown_page->h : shown_page->w, part, at;
    if (!check(bar && IsWindowEnabled(bar), name, "bar %d is missing", vertical)) return;
    GetScrollInfo(bar, SB_CTL, &info);
    part = (vertical ? s.box.bottom - s.box.top : s.box.right - s.box.left) / (s.scale * page);
    at = (vertical ? down_at(&s, s.box.top) : across_at(&s, s.box.left)) / page;
    check(fabs((double)info.nPage / (info.nMax - info.nMin + 1) - part) < 0.01, name,
        "bar %d shows the wrong part of the page", vertical);
    check(fabs((double)(info.nPos - info.nMin) / (info.nMax - info.nMin + 1) - at) < 0.01, name,
        "bar %d shows the wrong position", vertical);
}

static void test_bars(void) {
    static const char name[] = "Scroll bars";
    SCROLLINFO info = {.cbSize = sizeof info, .fMask = SIF_ALL};
    Shown s;
    int v;
    restart(0);
    check(!scroll_bar(0) && !scroll_bar(1), name, "a bar is shown at Fit");
    if (!zoom_to(400, name)) return;
    for (v = 0; v < 2; v++) {
        if (!check(scroll_bar(v) != NULL, name, "bar %d is missing", v)) return;
        send_bar(v, SB_TOP);
        s = see(name);
        check(edges(&s) & (v ? 2 : 1), name, "bar %d does not reach the start", v);
        send_bar(v, SB_LINEDOWN);
        check_moved(&s, !v, v, name, "a line forward");
        send_bar(v, SB_PAGEDOWN);
        check_moved(&s, !v, v, name, "a page forward");
        check_bar(v, name);
        send_bar(v, SB_LINEUP);
        check_moved(&s, -!v, -v, name, "a line back");
        send_bar(v, SB_PAGEUP);
        check_moved(&s, -!v, -v, name, "a page back");
        GetScrollInfo(scroll_bar(v), SB_CTL, &info);
        fixture_track = (info.nMax + 1) / 2;
        send_bar(v, SB_THUMBTRACK);
        send_bar(v, SB_THUMBPOSITION);
        send_bar(v, SB_ENDSCROLL);
        s = see(name);
        check_near(v ? down_at(&s, s.box.top) : across_at(&s, s.box.left), (v ? shown_page->h : shown_page->w) / 2.0,
            s.scale, 3, name, "the start of the view after dragging the box");
        fixture_track = -1;
        check_bar(v, name);
        send_bar(v, SB_BOTTOM);
        s = see(name);
        check(edges(&s) & (v ? 8 : 4), name, "bar %d does not reach the end", v);
    }
    click(L"Fit page");
    check(!scroll_bar(0) && !scroll_bar(1), name, "a bar stays after Fit page");
    check_no_effect(name);
}

static void test_drag(void) {
    static const char name[] = "Dragging";
    Shown a, b;
    POINT from, to;
    int after;
    for (after = 0; after < 2; after++) {
        restart(after ? 2 : 0);
        if (!zoom_to(400, name)) return;
        a = after ? see_after(name) : see(name);
        from = spot(&a, 0.6, 0.6);
        to = spot(&a, 0.35, 0.3);
        drag(from, to);
        b = after ? see_after(name) : see(name);
        check_near(across_at(&b, to.x), across_at(&a, from.x), b.scale, 4, name, "the page across under the pointer");
        check_near(down_at(&b, to.y), down_at(&a, from.y), b.scale, 4, name, "the page down under the pointer");
        check(GetCapture() == NULL, name, "the mouse is still held");
        a = b;
        mouse(WM_MOUSEMOVE, from, 0);
        settle();
        b = after ? see_after(name) : see(name);
        check_same_place(&a, &b, 1, name);
    }
    check_no_effect(name);
}

/* The bars take the focus, and either of them moves the page both ways. */
static void test_move_keys(void) {
    static const struct { WPARAM key; int dx, dy; const char *name; } cases[] = {
        {VK_RIGHT, 1, 0, "Right"}, {VK_LEFT, -1, 0, "Left"}, {VK_DOWN, 0, 1, "Down"},
        {VK_UP, 0, -1, "Up"}, {VK_NEXT, 0, 1, "Page Down"}, {VK_PRIOR, 0, -1, "Page Up"},
    };
    static const char name[] = "Moving with the keyboard";
    Shown s;
    size_t i;
    int v;
    restart(0);
    if (!zoom_to(400, name)) return;
    for (v = 0; v < 2; v++) {
        HWND bar = scroll_bar(v);
        if (!check(bar && has_style(bar, WS_TABSTOP), name, "bar %d has no tab stop", v)) return;
        SetFocus(bar);
        if (!check(GetFocus() == bar, name, "bar %d cannot take the focus", v)) return;
        s = see(name);
        for (i = 0; i < sizeof cases / sizeof cases[0]; i++) {
            press(cases[i].key, 0, 0);
            check_moved(&s, cases[i].dx, cases[i].dy, name, cases[i].name);
        }
        press(VK_END, 0, 0);
        s = see(name);
        check(edges(&s) & 8, name, "End does not reach the end");
        press(VK_HOME, 0, 0);
        s = see(name);
        check(edges(&s) & 2, name, "Home does not reach the start");
    }
    click(L"Fit page");
    check(GetFocus() && IsWindowEnabled(GetFocus()) && has_style(GetFocus(), WS_VISIBLE), name,
        "the focus stays on a hidden bar");
    check_no_effect(name);
}

/* The page strip handles its own keys at every zoom, and they do not move the page. */
static void test_strip(void) {
    static const struct { WPARAM key; int page; } cases[] = {
        {VK_RIGHT, 2}, {VK_LEFT, 0}, {VK_HOME, 0}, {VK_END, 2}, {VK_DOWN, 2}, {VK_UP, 0},
    };
    static const char name[] = "Keys of the page strip";
    Shown a = {0}, b;
    size_t i;
    int zoomed;
    for (zoomed = 0; zoomed < 2; zoomed++) {
        restart(0);
        if (zoomed && !zoom_to(400, name)) return;
        for (i = 0; i < sizeof cases / sizeof cases[0]; i++) {
            load_pair(0, 1);
            if (zoomed) a = see(name);
            clear_events();
            SetFocus(ui_item(ID_STRIP));
            press(cases[i].key, 0, 0);
            check(ui.head && ui.head == ui.tail && ui.head->kind == EVENT_SELECT && ui.head->a == (uint64_t)cases[i].page,
                name, "key %d selects %d", (int)cases[i].key, ui.head ? (int)ui.head->a : -1);
            clear_events();
            if (!zoomed) continue;
            b = see(name);
            check_same_place(&a, &b, 1, name);
        }
    }
}

static void check_pair(const char *what) {
    static char name[64];
    Shown a, b;
    snprintf(name, sizeof name, "Before and After, %s", what);
    a = see(name);
    b = see_after(name);
    check(fabs(a.scale - b.scale) <= a.scale * slack(&a) && fabs(a.scale_y - b.scale_y) <= a.scale * slack(&a), name,
        "the zooms are %.1f%% and %.1f%%", percent_of(&a), percent_of(&b));
    check(abs((a.box.right - a.box.left) - (b.box.right - b.box.left)) <= 1
        && abs((a.box.bottom - a.box.top) - (b.box.bottom - b.box.top)) <= 1, name, "the panes differ in size");
    check_same_place(&a, &b, 2, name);
}

static void test_pair(void) {
    Shown a, b;
    POINT at;
    int mode;
    for (mode = 1; mode <= 2; mode++) {
        restart(mode);
        check_pair("Fit");
        if (!zoom_to(100, "Before and After")) return;
        check_pair("100%");
        zoom_to(300, "Before and After");
        check_pair("300%");
        a = see_after("Before and After");
        at = spot(&a, 0.3, 0.7);
        wheel(at, -WHEEL_DELTA, 0);
        check_pair("wheel");
        wheel(at, -WHEEL_DELTA, MK_SHIFT);
        check_pair("Shift and wheel");
        a = see_after("Before and After");
        wheel(at, WHEEL_DELTA, MK_CONTROL);
        check_pair("Ctrl and wheel over After");
        b = see_after("Before and After");
        check_near(across_at(&b, at.x), across_at(&a, at.x), b.scale, 4, "Ctrl and wheel over After", "the page across");
        check_near(down_at(&b, at.y), down_at(&a, at.y), b.scale, 4, "Ctrl and wheel over After", "the page down");
        drag(spot(&a, 0.6, 0.6), spot(&a, 0.3, 0.4));
        check_pair("drag");
        send_bar(1, SB_BOTTOM);
        send_bar(0, SB_BOTTOM);
        check_pair("end of the page");
        /* Smaller cells, so that a small pane still shows enough of them to measure. */
        zoom_to(200, "Before and After");
        send_bar(1, SB_BOTTOM);
        send_bar(0, SB_BOTTOM);
        resize(WIDE - 60, HIGH - 30);
        check_pair("another window size");
        update(PAGES, 2);
        shown_page = &first[2];
        check_pair("another page");
        click(L"Fit page");
        check_pair("back to Fit");
    }
    check_no_effect("Before and After");
}

/* Puts a mouse message in the queue, as Windows does. */
static void queue_mouse(HWND to, UINT message, POINT at, int down) {
    MapWindowPoints(ui.window, to, &at, 1);
    PostMessageW(to, message, down ? MK_LBUTTON : 0, MAKELPARAM(at.x, at.y));
}

static void post_mouse(UINT message, POINT at, int down) {
    queue_mouse(GetCapture() ? GetCapture() : window_at(at), message, at, down);
    settle();
}

/* The press, one move and the release are waiting before the window handles any of them. The
   release alone can also tell where the mouse went, and a move can come without the button. */
enum { MOVE_NONE, MOVE_BARE, MOVE_HELD };

static void check_quick_drag(int after, int move, const char *name) {
    Shown a = after ? see_after(name) : see(name), b;
    POINT from = spot(&a, 0.4, 0.4), to = {from.x + ui_px(40), from.y + ui_px(25)};
    HWND pane = window_at(from);
    queue_mouse(pane, WM_LBUTTONDOWN, from, 1);
    if (move) queue_mouse(pane, WM_MOUSEMOVE, to, move == MOVE_HELD);
    queue_mouse(pane, WM_LBUTTONUP, to, 0);
    settle();
    b = after ? see_after(name) : see(name);
    check(fabs(across_at(&b, to.x) - across_at(&a, from.x)) * b.scale <= 3
        && fabs(down_at(&b, to.y) - down_at(&a, from.y)) * b.scale <= 3, name,
        "quick drag %d moves the page %.0f, %.0f pixels and the mouse %ld, %ld", move,
        (across_at(&a, a.box.left) - across_at(&b, b.box.left)) * b.scale,
        (down_at(&a, a.box.top) - down_at(&b, b.box.top)) * b.scale, to.x - from.x, to.y - from.y);
    check(GetCapture() == NULL, name, "the mouse is still held after quick drag %d", move);
}

/* A move can come without the button although it is down, and then the drag goes on. When the
   button is up and its release was lost, the page stays and the drag ends. */
static void check_bare_moves(int after, const char *name) {
    Shown a = after ? see_after(name) : see(name), b;
    POINT from = spot(&a, 0.6, 0.6), to = {from.x - ui_px(30), from.y - ui_px(20)};
    fixture_button = 1;
    post_mouse(WM_LBUTTONDOWN, from, 1);
    post_mouse(WM_MOUSEMOVE, to, 0);
    b = after ? see_after(name) : see(name);
    check_near(across_at(&b, to.x), across_at(&a, from.x), b.scale, 3, name, "with the button down, the page across");
    check_near(down_at(&b, to.y), down_at(&a, from.y), b.scale, 3, name, "with the button down, the page down");
    fixture_button = 0;
    post_mouse(WM_MOUSEMOVE, from, 0);
    a = after ? see_after(name) : see(name);
    check_same_place(&b, &a, 1, name);
    check(GetCapture() == NULL, name, "the mouse is still held after a lost release");
}

/* A real mouse sends many small moves. The page follows each of them, in one pane and in
   both panes of the comparison. */
static void test_small_moves(void) {
    static const struct { int mode, pane; const char *name; } cases[] = {
        {0, 0, "Small moves"}, {2, 0, "Small moves over Before"}, {2, 1, "Small moves over After"},
    };
    size_t i;
    int k;
    for (i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        const char *name = cases[i].name;
        Shown a, b;
        POINT from, at;
        restart(cases[i].mode);
        resize(WIDE, HIGH + 120); /* Room for enough cells in both panes. */
        if (!zoom_to(400, name)) return;
        b = a = cases[i].pane ? see_after(name) : see(name);
        at = from = spot(&a, 0.7, 0.7);
        post_mouse(WM_MOUSEMOVE, at, 0);
        post_mouse(WM_LBUTTONDOWN, at, 1);
        for (k = 1; k <= 8; k++) {
            at = (POINT){from.x - ui_px(7) * k, from.y - ui_px(5) * k};
            post_mouse(WM_MOUSEMOVE, at, 1);
            b = cases[i].pane ? see_after(name) : see(name);
            check_near(across_at(&b, at.x), across_at(&a, from.x), b.scale, 3, name, "the page across under the pointer");
            check_near(down_at(&b, at.y), down_at(&a, from.y), b.scale, 3, name, "the page down under the pointer");
        }
        post_mouse(WM_LBUTTONUP, at, 0);
        check(GetCapture() == NULL, name, "the mouse is still held");
        a = b;
        post_mouse(WM_MOUSEMOVE, from, 0);
        b = cases[i].pane ? see_after(name) : see(name);
        check_same_place(&a, &b, 1, name);
        for (k = MOVE_NONE; k <= MOVE_HELD; k++) check_quick_drag(cases[i].pane, k, name);
        check_bare_moves(cases[i].pane, name);
        if (cases[i].mode) check_pair(name);
        check_no_effect(name);
    }
}

/* Gives the first event to the core, which must be this one. */
static int take(int kind, const char *name) {
    int right = ui.head && ui.head->kind == kind;
    if (!check(right, name, "event %d came instead of %d", ui.head ? (int)ui.head->kind : 0, kind)) {
        clear_events();
        return 0;
    }
    return bp_ui_next() == kind;
}

/* The keyboard needs a control that has the focus, is shown and works. */
static void check_focus(const char *name) {
    HWND w = GetFocus();
    check(w && IsChild(ui.window, w) && IsWindowEnabled(w) && has_style(w, WS_VISIBLE) && has_style(w, WS_TABSTOP),
        name, "the focus is on control %d, which cannot be used", w ? GetDlgCtrlID(w) : 0);
}

/* A deleted page can take the use of the control that has the focus. */
static void test_focus(void) {
    static const TestPage pages[] = {{480, 210, 8, 40}, {14400, 7200, 240, 70}};
    static const char last[] = "Focus after deleting the only page", large[] = "Focus on Zoom out before a huge page";
    TestPdf one = make_pdf(pages, 1), both = make_pdf(pages, 2), huge = make_pdf(pages + 1, 1);
    int i;
    for (i = 0; i < 4; i++) {
        HWND from;
        restart(0);
        load(&one, pages, 1, 0);
        if (i == 3 && !zoom_to(400, last)) break;
        from = i < 3 ? button(names[i]) : scroll_bar(1);
        if (!check(from != NULL, last, "control %d is missing", i)) break;
        SetFocus(from);
        check(GetFocus() == from, last, "control %d does not take the focus", i);
        click(L"Delete");
        if (take(EVENT_DELETE, last)) clear_document();
        check_focus(last);
    }
    for (i = 0; i < 2 && button(L"Zoom out"); i++) {
        restart(0);
        load(&both, pages, 2, 0);
        SetFocus(button(L"Zoom out"));
        if (i) {
            update(2, 1);
        } else {
            click(L"Delete");
            if (take(EVENT_DELETE, large)) load(&huge, pages + 1, 1, 0);
        }
        check(zoom_text() < 25 && !is_on(L"Zoom out"), large, "the page fits at %d%%", zoom_text());
        check_focus(large);
    }
    clear_events();
    free(one.bytes);
    free(both.bytes);
    free(huge.bytes);
}

/* A reload ends the comparison and starts it again. A bar that is needed only by the comparison
   is hidden for a moment, but the person who uses it must not lose it. */
static void test_focus_bar(void) {
    static const TestPage plain[] = {{480, 460, 10, 40}}, plain_after[] = {{480, 460, 10, 45}};
    static const TestPage turned[] = {{460, 480, 10, 40}}, turned_after[] = {{460, 480, 10, 45}};
    static const TestPage small[] = {{120, 60, 5, 40}};
    static const char kept[] = "Focus on a scroll bar after a rotation", lost[] = "Focus on a scroll bar that is hidden";
    TestPdf pdf = make_pdf(plain, 1), after = make_pdf(plain_after, 1), less = make_pdf(small, 1);
    TestPdf pdf2 = make_pdf(turned, 1), after2 = make_pdf(turned_after, 1);
    int v, i;
    for (v = 0; v < 2; v++) {
        HWND bar;
        restart(0);
        bp_ui_preview(pdf.bytes, pdf.len);
        bp_ui_compare(2, after.bytes, after.len);
        update(1, 0);
        shown_page = plain;
        if (!zoom_to(100, kept)) break;
        bar = scroll_bar(v);
        if (!check(bar != NULL, kept, "bar %d is missing", v)) break;
        SetFocus(bar);
        for (i = 0; i < 2; i++) { /* Rotated, and rotated again. */
            press('R', 1, 0);
            if (!take(EVENT_ROTATE, kept)) break;
            bp_ui_preview(i ? pdf.bytes : pdf2.bytes, i ? pdf.len : pdf2.len);
            bp_ui_compare(2, i ? after.bytes : after2.bytes, i ? after.len : after2.len);
            update(1, 0);
            check(scroll_bar(v) == bar, kept, "bar %d is not shown any more", v);
            check(GetFocus() == bar, kept, "the focus moved from bar %d to control %d", v,
                GetFocus() ? GetDlgCtrlID(GetFocus()) : 0);
        }
        load(&less, small, 1, 0); /* Fits at 100 percent, and there is no comparison. */
        check(!scroll_bar(v), lost, "bar %d is still shown", v);
        check_focus(lost);
    }
    clear_events();
    free(pdf.bytes);
    free(after.bytes);
    free(less.bytes);
    free(pdf2.bytes);
    free(after2.bytes);
}

static void move_away(void) {
    int v;
    for (v = 0; v < 2 && scroll_bar(v); v++) {
        send_bar(v, SB_PAGEDOWN);
        send_bar(v, SB_LINEDOWN);
    }
}

static void test_reload(void) {
    static const char name[] = "Reload";
    Shown a, b;
    int fit, i;
    restart(0);
    fit = zoom_text();
    if (!zoom_to(300, name)) return;
    move_away();
    a = see(name);
    update(PAGES, 0);
    b = see("Status update");
    check_same_place(&a, &b, 1, "Status update");
    load(&first_pdf, first, PAGES, 0);
    b = see(name);
    check_percent(&b, 300, name);
    check_same_place(&a, &b, 1, name);
    load(&edited_pdf, edited, PAGES, 0);
    b = see("Edit");
    check_percent(&b, 300, "Edit");
    check_same_place(&a, &b, 1, "Edit");
    for (i = 1; i < PAGES; i++) {
        move_away();
        update(PAGES, i);
        shown_page = &edited[i];
        b = see("Another page");
        check_percent(&b, 300, "Another page");
        check(edges(&b) & 2, "Another page", "it starts %.1f pt below its top", down_at(&b, b.box.top));
    }
    clear_document();
    for (i = 0; i < 3; i++) check(!is_on(names[i]), "No pages", "%ls is not disabled", names[i]);
    press(VK_ADD, 1, 0);
    check(!scroll_bar(0) && !scroll_bar(1), "No pages", "a scroll bar is shown");
    load_pair(0, 0);
    b = see("After clearing");
    check(zoom_text() == fit, "After clearing", "the zoom is %d%% instead of Fit, %d%%", zoom_text(), fit);
    bp_ui_preview((const uint8_t *)"no page", 7);
    update(1, 0);
    for (i = 0; i < 3; i++) check(!is_on(names[i]), "Page without a preview", "%ls is not disabled", names[i]);
    check_no_effect(name);
}

/* The core ends a comparison and starts it again in every reload. At 100 percent this page
   needs a scroll bar only while the comparison is shown. */
static void test_reload_pair(void) {
    static const char name[] = "Reload of Before and After";
    Shown a, b;
    int percent;
    for (percent = 100; percent <= 300; percent += 200) {
        restart(2);
        if (!zoom_to(percent, name)) return;
        send_bar(0, SB_BOTTOM);
        send_bar(1, SB_BOTTOM);
        a = see(name);
        load_pair(2, 0);
        b = see(name);
        check_percent(&b, percent, name);
        check_same_place(&a, &b, 1, name);
        check_pair("reload");
        /* An edit must show the new document, not an image or page kept from the old one. */
        load(&edited_pdf, edited, PAGES, 0);
        b = see("Edit without the comparison");
        check_percent(&b, percent, "Edit without the comparison");
        bp_ui_preview(smaller_pdf.bytes, smaller_pdf.len);
        bp_ui_compare(2, edited_pdf.bytes, edited_pdf.len);
        update(PAGES, 0);
        shown_page = smaller;
        a = see("Edit of Before and After");
        check(look(1, edited, &b), "Edit of Before and After", "After still shows another document");
        check_same_place(&a, &b, 2, "Edit of Before and After");
    }
}

static void test_order(void) {
    static const TestPage a_b[] = {{480, 210, 8, 40}, {480, 210, 8, 90}}, b_a[] = {{480, 210, 8, 90}, {480, 210, 8, 40}};
    static const char moved[] = "Moving the shown page", undone[] = "Undo of a move";
    TestPdf before = make_pdf(a_b, 2), after = make_pdf(b_a, 2);
    Shown a, b;
    restart(0);
    load(&before, a_b, 2, 0);
    if (zoom_to(300, moved)) {
        move_away();
        a = see(moved);
        click(L"Move right");
        if (take(EVENT_MOVE, moved)) load(&after, b_a, 2, 1);
        b = see(moved);
        check_percent(&b, 300, moved);
        check_same_place(&a, &b, 1, moved);
        /* The core selects the page that an undo affects. That is the other page, although the
           selected number stays the same. */
        SetFocus(ui_item(ID_STRIP));
        press(VK_LEFT, 0, 0);
        if (take(EVENT_SELECT, undone)) update(2, 0);
        shown_page = &b_a[0];
        zoom_to(400, undone);
        move_away();
        a = see(undone);
        check(!(edges(&a) & 2), undone, "the first page did not move down");
        click(L"Undo");
        if (take(EVENT_UNDO, undone)) load(&before, a_b, 2, 0);
        b = see(undone);
        check(edges(&b) & 2, undone, "the page starts %.1f pt below its top", down_at(&b, b.box.top));
    }
    free(before.bytes);
    free(after.bytes);
}

/* Undo and Redo of a page edit keep the selected number and the zoom. The page starts at its top. */
static void test_undo_edit(void) {
    static const TestPage plain[] = {{300, 400, 8, 40}, {480, 210, 8, 90}};
    static const TestPage turned[] = {{300, 400, 8, 40}, {210, 480, 8, 90}};
    static const TestPage cropped[] = {{300, 400, 8, 40}, {400, 180, 8, 90}};
    static const struct { const TestPage *pages; const char *undo, *redo; } cases[] = {
        {turned, "Undo of a rotation", "Redo of a rotation"}, {cropped, "Undo of a crop", "Redo of a crop"},
    };
    TestPdf before = make_pdf(plain, 2);
    size_t i;
    for (i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        TestPdf after = make_pdf(cases[i].pages, 2);
        const char *name = cases[i].undo;
        Shown s;
        restart(0);
        load(&after, cases[i].pages, 2, 1);
        if (zoom_to(300, name)) {
            move_away();
            s = see(name);
            check(!(edges(&s) & 2), name, "the page did not move down");
            click(L"Undo");
            if (take(EVENT_UNDO, name)) load(&before, plain, 2, 1);
            s = see(name);
            check_percent(&s, 300, name);
            check(edges(&s) & 2, name, "the page starts %.1f pt below its top", down_at(&s, s.box.top));
            name = cases[i].redo;
            bp_ui_update(2, 1, FLAG_SAVE | FLAG_REDO, (const uint8_t *)status, sizeof status - 1);
            settle();
            move_away();
            s = see(name);
            check(!(edges(&s) & 2), name, "the page did not move down");
            click(L"Redo");
            if (take(EVENT_REDO, name)) load(&after, cases[i].pages, 2, 1);
            s = see(name);
            check_percent(&s, 300, name);
            check(edges(&s) & 2, name, "the page starts %.1f pt below its top", down_at(&s, s.box.top));
        }
        free(after.bytes);
    }
    free(before.bytes);
}

/* A very long or thin page has too few cells in view to measure, so this checks the place
   that the page takes and the cells at both ends of the view. end is 1 for the right end of
   the page. */
static void check_extent(int after, const TestPage *page, int percent, int end, const char *name) {
    Shown s;
    double scale = percent * test_dpi / 7200.0, from;
    int wide, high, box_wide, box_high, left, right;
    look(after, page, &s);
    wide = s.seen.right - s.seen.left;
    high = s.seen.bottom - s.seen.top;
    box_wide = min(s.box.right - s.box.left, (int)(page->w * scale + 0.5));
    box_high = min(s.box.bottom - s.box.top, max((int)(page->h * scale + 0.5), 1));
    check(s.seen.right > 0 && abs(wide - box_wide) <= 3 && abs(high - box_high) <= 2, name,
        "pane %d shows %dx%d pixels of the page instead of %dx%d at %d%%", after, s.seen.right ? wide : 0,
        s.seen.right ? high : 0, box_wide, box_high, percent);
    from = end ? page->w - box_wide / scale : 0;
    left = (int)(from / page->cell);
    right = (int)((from + (box_wide - 1) / scale) / page->cell);
    check(abs(s.first_column - left) <= 1 && abs(s.last_column - right) <= 1, name,
        "pane %d shows the cells %d to %d instead of %d to %d at %d%%", after, s.first_column, s.last_column,
        left, right, percent);
}

static void test_thin(void) {
    static const struct { TestPage page; const char *name; } cases[] = {
        {{14400, 36, 80, 60}, "Page of 14400x36 pt"}, {{1200, 1, 10, 70}, "Page of 1200x1 pt"},
    };
    size_t i;
    int percent, mode, end;
    for (i = 0; i < 2; i++) {
        const char *name = cases[i].name;
        TestPdf pdf = make_pdf(&cases[i].page, 1);
        for (mode = 0; mode <= 2; mode += 2) {
            restart(0);
            bp_ui_preview(pdf.bytes, pdf.len);
            if (mode) bp_ui_compare(2, pdf.bytes, pdf.len);
            update(1, 0);
            shown_page = &cases[i].page;
            if (!zoom_to(25, name)) break;
            for (percent = 25; percent; percent = next_step(percent, 1)) {
                if (percent > 25) click(L"Zoom in");
                check(zoom_text() == percent, name, "the zoom is %d%% instead of %d%%", zoom_text(), percent);
                check(!has_style(ui_item(ID_TITLE), WS_VISIBLE), name, "an error replaces the page at %d%%", percent);
                for (end = 0; end < 2; end++) {
                    if (scroll_bar(0)) send_bar(0, end ? SB_BOTTOM : SB_TOP);
                    check_extent(0, shown_page, percent, end, name);
                    if (mode) check_extent(1, shown_page, percent, end, name);
                }
            }
        }
        free(pdf.bytes);
    }
}

/* What a person does while the program is busy. Windows keeps it in the queue. */
static void post_input(POINT at, int control) {
    static const WPARAM keys[] = {VK_NEXT, VK_RIGHT};
    static const WPARAM zoom_keys[] = {VK_ADD, '0'};
    LPARAM here = MAKELPARAM(at.x, at.y), there = MAKELPARAM(at.x - 30, at.y - 20);
    POINT screen = at;
    int i;
    ClientToScreen(ui.window, &screen);
    for (i = 0; i < 2; i++) PostMessageW(GetFocus(), WM_KEYDOWN, control ? zoom_keys[i] : keys[i], 1);
    PostMessageW(ui.window, WM_MOUSEWHEEL, MAKEWPARAM(control ? MK_CONTROL : 0, -WHEEL_DELTA),
        MAKELPARAM(screen.x, screen.y));
    if (control) return;
    PostMessageW(ui.window, WM_MOUSEWHEEL, MAKEWPARAM(MK_SHIFT, -WHEEL_DELTA), MAKELPARAM(screen.x, screen.y));
    PostMessageW(ui.window, WM_LBUTTONDOWN, MK_LBUTTON, here);
    PostMessageW(ui.window, WM_MOUSEMOVE, MK_LBUTTON, there);
    PostMessageW(ui.window, WM_LBUTTONUP, 0, there);
}

/* Follows the calls of the core for an import and a save. */
static void test_busy(void) {
    static const struct { int kind, control; const char *name; } cases[] = {
        {EVENT_ADD, 0, "Moving during an import"}, {EVENT_ADD, 1, "Zooming during an import"},
        {EVENT_SAVE, 0, "Moving during a save"}, {EVENT_SAVE, 1, "Zooming during a save"},
    };
    size_t i;
    for (i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        const char *name = cases[i].name;
        Shown a, b;
        POINT at;
        restart(0);
        if (!zoom_to(300, name)) return;
        move_away();
        a = see(name);
        at = spot(&a, 0.6, 0.6);
        SetFocus(scroll_bar(1));
        push_event(cases[i].kind, 0, 0, "x", 1);
        if (!take(cases[i].kind, name)) return;
        hold(cases[i].control, 0);
        if (cases[i].kind == EVENT_SAVE) {
            bp_ui_update(PAGES, 0, FLAG_UNDO, (const uint8_t *)status, sizeof status - 1);
            post_input(at, cases[i].control);
            check(!bp_ui_cancel_pending(), name, "the save was cancelled");
        } else {
            bp_ui_preview(first_pdf.bytes, first_pdf.len);
        }
        post_input(at, cases[i].control);
        bp_ui_update(PAGES, 0, FLAG_SAVE | FLAG_UNDO, (const uint8_t *)status, sizeof status - 1);
        push_event(EVENT_SELECT, 0, 0, NULL, 0); /* Lets bp_ui_next return. */
        bp_ui_next();
        settle();
        hold(0, 0);
        b = see(name);
        check_percent(&b, 300, name);
        check_same_place(&a, &b, 1, name);
        check_no_effect(name);
    }
}

/* The mouse button is released during a save, which drops waiting input. */
static void test_lost_release(void) {
    static const char name[] = "Release during a save";
    Shown a, b;
    POINT at, to;
    restart(0);
    if (!zoom_to(300, name)) return;
    a = see(name);
    at = spot(&a, 0.6, 0.6);
    to = (POINT){at.x - ui_px(30), at.y - ui_px(20)};
    mouse(WM_LBUTTONDOWN, at, 1);
    mouse(WM_MOUSEMOVE, to, 1);
    push_event(EVENT_SAVE, 0, 0, "x", 1);
    if (!take(EVENT_SAVE, name)) return;
    bp_ui_update(PAGES, 0, FLAG_UNDO, (const uint8_t *)status, sizeof status - 1);
    queue_mouse(ui.window, WM_LBUTTONUP, to, 0);
    check(!bp_ui_cancel_pending(), name, "the save was cancelled");
    bp_ui_update(PAGES, 0, FLAG_SAVE | FLAG_UNDO, (const uint8_t *)status, sizeof status - 1);
    push_event(EVENT_SELECT, 0, 0, NULL, 0); /* Lets bp_ui_next return. */
    bp_ui_next();
    settle();
    check(GetCapture() == NULL, name, "the mouse is still held");
    a = see(name);
    mouse(WM_MOUSEMOVE, at, 0);
    settle();
    b = see(name);
    check_same_place(&a, &b, 1, name);
    check_no_effect(name);
}

static void test_press_first(void) {
    static const char name[] = "Press before Ctrl and wheel";
    Shown a, b;
    POINT at, to;
    double x, y;
    int i;
    restart(0);
    a = see(name);
    at = spot(&a, 0.55, 0.6);
    to = (POINT){at.x - ui_px(12), at.y - ui_px(9)};
    mouse(WM_LBUTTONDOWN, at, 1);
    for (i = 0; i < 6; i++) wheel(at, WHEEL_DELTA, MK_CONTROL);
    if (!check(zoom_text() > 100, name, "the zoom is %d%%", zoom_text())) return;
    a = see(name);
    mouse(WM_MOUSEMOVE, to, 1);
    settle();
    b = see(name);
    x = (across_at(&b, b.box.left) - across_at(&a, a.box.left)) * b.scale;
    y = (down_at(&b, b.box.top) - down_at(&a, a.box.top)) * b.scale;
    check(fabs(x - (at.x - to.x)) <= 2 && fabs(y - (at.y - to.y)) <= 2, name,
        "the page moves %.0f, %.0f pixels and the mouse %ld, %ld", x, y, at.x - to.x, at.y - to.y);
    mouse(WM_LBUTTONUP, to, 0);
    settle();
    check_no_effect(name);
}

/* As before zoom existed: the largest size that fits, in the middle. */
static void check_fit(const char *name) {
    Shown s = see(name);
    int w = s.box.right - s.box.left, h = s.box.bottom - s.box.top;
    double scale = min((double)w / shown_page->w, (double)h / shown_page->h);
    check(fabs(s.scale - scale) <= scale * slack(&s), name, "the scale is %.3f instead of %.3f", s.scale, scale);
    check(abs((s.seen.left + s.seen.right) - (s.box.left + s.box.right)) <= 2
        && abs((s.seen.top + s.seen.bottom) - (s.box.top + s.box.bottom)) <= 2, name, "the page is not in the middle");
}

/* A page that cannot be rendered at one step must not take away the way back. */
static void test_failure(void) {
    static const char *const ways[] = {"Zoom out after a failure", "Fit page after a failure", "Ctrl and 0 after a failure"};
    int mode, way, fit, want;
    for (mode = 0; mode <= 2; mode += 2)
        for (way = 0; way < 3; way++) {
            const char *name = ways[way];
            Shown s;
            restart(mode);
            fit = zoom_text();
            if (!zoom_to(300, name)) return;
            fail_above = (int)(shown_page->w * 3.5 * test_dpi / 72);
            click(L"Zoom in");
            check(is_on(L"Zoom out") && is_on(L"Fit page"), name, "the buttons are disabled");
            want = way ? fit : next_step(zoom_text() > 0 ? zoom_text() : 400, -1);
            if (way == 2) {
                press('0', 1, 0);
            } else {
                HWND from = button(way ? L"Fit page" : L"Zoom out");
                SetFocus(from);
                click(way ? L"Fit page" : L"Zoom out");
                check(GetFocus() == from, name, "the focus moved to control %d", GetFocus() ? GetDlgCtrlID(GetFocus()) : 0);
            }
            fail_above = 0;
            s = see(name);
            if (way) {
                check(zoom_text() == want, name, "the zoom is %d%% instead of Fit, %d%%", zoom_text(), want);
                check_fit(name);
            } else {
                check_percent(&s, want, name);
            }
            if (mode) check_pair(name);
            check_no_effect(name);
        }
}

static void test_resize(void) {
    static const char name[] = "Window size";
    Shown a, b;
    int fit, other = test_dpi == 96 ? 144 : 96, dpi = test_dpi;
    restart(0);
    check_fit(name);
    fit = zoom_text();
    SendMessageW(ui.window, WM_ENTERSIZEMOVE, 0, 0);
    resize(WIDE - 80, HIGH - 40);
    check_fit("While resizing");
    SendMessageW(ui.window, WM_EXITSIZEMOVE, 0, 0);
    settle();
    check_fit("After resizing");
    check(fit < 0 || zoom_text() < fit, name, "Fit still shows %d%% in a smaller window", zoom_text());
    update(PAGES, 2);
    shown_page = &first[2];
    check_fit("Another page at Fit");
    restart(0);
    if (!zoom_to(200, name)) return;
    send_bar(0, SB_BOTTOM);
    send_bar(1, SB_BOTTOM);
    SendMessageW(ui.window, WM_ENTERSIZEMOVE, 0, 0);
    resize(WIDE - 80, HIGH - 40);
    SendMessageW(ui.window, WM_EXITSIZEMOVE, 0, 0);
    settle();
    a = see(name);
    check_percent(&a, 200, name);
    send_bar(0, SB_BOTTOM);
    send_bar(1, SB_BOTTOM);
    resize(WIDE, HIGH);
    b = see(name);
    check_percent(&b, 200, name);
    check((edges(&b) & 12) == 12, name, "a larger window shows room past the end of the page");
    change_dpi(other);
    resize(WIDE, HIGH);
    b = see("Another display scale");
    check_percent(&b, 200, "Another display scale");
    change_dpi(dpi);
    check_no_effect(name);
}

static int within_memory_limit(size_t before, size_t peak) {
    return before > 0 && peak >= before && ((peak - before) >> 20) < MEMORY_LIMIT_MB;
}

static int memory_controls(void) {
    const size_t mb = 1u << 20;
    return !within_memory_limit(0, 50 * mb) && !within_memory_limit(50 * mb, 0)
        && !within_memory_limit(50 * mb, 49 * mb) && within_memory_limit(50 * mb, 50 * mb)
        && within_memory_limit(50 * mb, 149 * mb) && !within_memory_limit(50 * mb, 150 * mb);
}

static volatile LONG watching;

/* Only the worker writes the peak. Leave it at zero if any reading fails or no sample arrives. */
static DWORD WINAPI watch_memory(void *data) {
    size_t *peak = data;
    while (InterlockedCompareExchange(&watching, 0, 0)) {
        size_t sample = committed();
        if (!sample) {
            *peak = 0;
            break;
        }
        if (sample > *peak) *peak = sample;
    }
    return 0;
}

/* A whole A3 page at 400 percent and a scale of 2 would need about 450 MB for each pane. */
static void test_memory(void) {
    static const TestPage a3[] = {{842, 1191, 10, 40}}, a3_after[] = {{842, 1191, 10, 45}};
    static const char name[] = "Memory";
    TestPdf pdf = make_pdf(a3, 1), after = make_pdf(a3_after, 1);
    size_t before, peak = 0;
    DWORD objects;
    HANDLE thread;
    Shown s;
    int i;
    restart(0);
    resize(4000, 4000); /* Windows limits this to the screen. */
    before = committed();
    InterlockedExchange(&watching, 1);
    thread = CreateThread(NULL, 0, watch_memory, &peak, 0, NULL);
    if (!thread) {
        check(0, name, "could not start the memory sampler");
        goto cleanup;
    }
    bp_ui_preview(pdf.bytes, pdf.len);
    bp_ui_compare(2, after.bytes, after.len);
    update(1, 0);
    shown_page = a3;
    if (zoom_to(400, name)) {
        s = see(name);
        check_percent(&s, 400, name);
        send_bar(0, SB_BOTTOM);
        send_bar(1, SB_BOTTOM);
        s = see(name);
        check((edges(&s) & 12) == 12, name, "the last corner of the page is not reached");
        objects = GetGuiResources(GetCurrentProcess(), GR_GDIOBJECTS);
        for (i = 0; i < 12; i++) {
            send_bar(i & 1, i & 2 ? SB_TOP : SB_BOTTOM);
            click(i & 4 ? L"Zoom in" : L"Zoom out");
        }
        zoom_to(400, name);
        check(GetGuiResources(GetCurrentProcess(), GR_GDIOBJECTS) <= objects + 4, name, "%lu graphics objects became %lu",
            objects, GetGuiResources(GetCurrentProcess(), GR_GDIOBJECTS));
    }
    InterlockedExchange(&watching, 0);
    if (WaitForSingleObject(thread, INFINITE) != WAIT_OBJECT_0) {
        fprintf(stderr, "windows_zoom: could not join the memory sampler\n");
        exit(1); /* The worker may still use the address of peak. */
    }
    CloseHandle(thread);
    if (!before || peak < before) {
        check(0, name, "missing or inconsistent committed memory reading");
        goto cleanup;
    }
    check(within_memory_limit(before, peak), name, "%d MB were in use", (int)((peak - before) >> 20));
    printf("Memory at %d DPI: at most %d MB for a pane of %ldx%ld\n", test_dpi, (int)((peak - before) >> 20),
        ui.preview.right - ui.preview.left, ui.preview.bottom - ui.preview.top);
cleanup:
    clear_document();
    free(pdf.bytes);
    free(after.bytes);
}

/* Every visible control must lie inside the window and cover no other. */
static void check_places(const char *name) {
    RECT client, a, b, both;
    HWND w, other;
    int cut = 0, one = 0, two = 0;
    GetClientRect(ui.window, &client);
    for (w = GetWindow(ui.window, GW_CHILD); w; w = GetWindow(w, GW_HWNDNEXT)) {
        if (!has_style(w, WS_VISIBLE)) continue;
        a = place_of(w);
        if (a.left < 0 || a.top < 0 || a.right > client.right || a.bottom > client.bottom
                || a.left >= a.right || a.top >= a.bottom) cut = GetDlgCtrlID(w);
        for (other = GetWindow(w, GW_HWNDNEXT); other; other = GetWindow(other, GW_HWNDNEXT)) {
            b = place_of(other);
            if (has_style(other, WS_VISIBLE) && IntersectRect(&both, &a, &b))
                one = GetDlgCtrlID(w), two = GetDlgCtrlID(other);
        }
    }
    check(!cut, name, "control %d is cut off by the window", cut);
    check(!one, name, "controls %d and %d overlap", one, two);
}

static void check_label(HWND w, const WCHAR *text, UINT style, const char *name) {
    RECT r, need;
    HDC dc = GetDC(w);
    HGDIOBJ old = SelectObject(dc, (HFONT)SendMessageW(w, WM_GETFONT, 0, 0));
    GetClientRect(w, &r);
    need = r;
    DrawTextW(dc, text, -1, &need, DT_CALCRECT | DT_NOPREFIX | style);
    SelectObject(dc, old);
    ReleaseDC(w, dc);
    check(need.right <= r.right && need.bottom <= r.bottom, name, "\"%ls\" needs %ldx%ld and has %ldx%ld", text,
        need.right, need.bottom, r.right, r.bottom);
}

/* The part of the text, up to the end of a word, that a label of this size shows in full. */
static int shown_text(HWND w, const WCHAR *text, int wide, int high) {
    HDC dc = GetDC(w);
    HGDIOBJ old = SelectObject(dc, (HFONT)SendMessageW(w, WM_GETFONT, 0, 0));
    int i, shown = 0;
    for (i = 1; text[i - 1]; i++) {
        RECT need = {0, 0, wide, 0};
        if (text[i] && text[i] != L' ') continue;
        DrawTextW(dc, text, i, &need, DT_CALCRECT | DT_NOPREFIX | DT_WORDBREAK | DT_EXPANDTABS);
        if (need.right > wide || need.bottom > high) break;
        shown = i;
    }
    SelectObject(dc, old);
    ReleaseDC(w, dc);
    return shown;
}

/* Before zoom existed, the status had the whole width of the window and 40 units of height. */
static void check_status_room(const char *name) {
    static const char notices[] = "Saved    original 200,000,001 B    estimate 100,000,000 B    actual 100,000,000 B"
        "    Check signatures    Omitted some attachments, some page labels, metadata, some links"
        "    Check accessibility, named destinations, renamed files, forms, bookmarks";
    HWND w = ui_item(ID_STATUS);
    WCHAR text[400] = L"";
    RECT client, r;
    int before, now;
    bp_ui_update(1000, 1, FLAG_SAVE | FLAG_UNDO, (const uint8_t *)notices, sizeof notices - 1);
    settle();
    GetWindowTextW(w, text, 400);
    GetClientRect(ui.window, &client);
    GetClientRect(w, &r);
    before = shown_text(w, text, client.right - 2 * ui_px(16), ui_px(40));
    now = shown_text(w, text, r.right, r.bottom);
    check(before > 0 && now >= before, name, "a status of %d characters shows %d instead of %d", lstrlenW(text), now, before);
    check(has_style(ui_item(ID_COUNT), WS_VISIBLE), name, "the page number is hidden");
    check_label(ui_item(ID_COUNT), L"Page 1000 of 1000 selected", DT_SINGLELINE, name);
    check_places(name);
    update(1000, 1); /* A short status again. */
    check_label(w, L"original 12,345 B    estimate 12,345 B", DT_WORDBREAK, name);
    check_label(ui_item(ID_COUNT), L"Page 1000 of 1000 selected", DT_SINGLELINE, name);
    check_places(name);
}

static void test_layout(void) {
    static const WCHAR *const long_status[] = {
        L"Limit exceeded. Best 200,000,001 B, limit 100,000,000 B. Remove pages or raise the limit.",
        L"Saved    original 200,000,001 B    estimate 100,000,000 B    actual 100,000,000 B",
    };
    static const char *const states[] = {"Smallest window", "Smallest window at 400%",
        "Smallest comparison", "Smallest comparison at 400%", "Smallest window without pages"};
    RECT client;
    size_t i, k;
    for (i = 0; i < 5; i++) {
        restart(0);
        change_dpi(test_dpi);
        GetClientRect(ui.window, &client);
        if (!check(client.right <= ui_px(MIN_W) + 1 && client.bottom <= ui_px(MIN_H) + 1 && client.right >= ui_px(MIN_W)
                && client.bottom >= ui_px(MIN_H), states[i], "the window is %ldx%ld", client.right, client.bottom)) return;
        if (i < 4) load_pair(i & 2, 1);
        else clear_document();
        if (i < 4) update(1000, 1);
        if (i < 4 && (i & 1) && !zoom_to(400, states[i])) continue;
        check_places(states[i]);
        for (k = 0; k < 2; k++) check_label(ui_item(ID_STATUS), long_status[k], DT_WORDBREAK, states[i]);
        check_label(ui_item(ID_COUNT), L"Page 1000 of 1000 selected", DT_SINGLELINE, states[i]);
        if (zoom_label()) check_label(zoom_label(), L"400%", DT_SINGLELINE, states[i]);
        if (i < 4) check_status_room(states[i]);
    }
}

static WNDPROC limited_proc;

/* Windows limits a window to the size of the screen unless the window allows more. */
static LRESULT CALLBACK unlimited_proc(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    LRESULT result = CallWindowProcW(limited_proc, w, m, wp, lp);
    if (m == WM_GETMINMAXINFO) ((MINMAXINFO *)lp)->ptMaxTrackSize = (POINT){20000, 20000};
    return result;
}

/* The visible part of the page with its margin has more than 40 million pixels here. */
static void test_large(void) {
    enum { LARGE_W = 7449, LARGE_H = 2970 };
    static const TestPage a4[] = {{595, 842, 10, 40}};
    static const char name[] = "A4 at 400% in a large window";
    TestPdf pdf = make_pdf(a4, 1);
    int i, drawn;
    change_dpi(288);
    limited_proc = (WNDPROC)SetWindowLongPtrW(ui.window, GWLP_WNDPROC, (LONG_PTR)unlimited_proc);
    restart(0);
    load(&pdf, a4, 1, 0);
    if (zoom_to(400, name)) {
        for (i = 0; i < 2; i++) { /* A second time, in case the bars changed. */
            RECT r;
            GetWindowRect(ui.window, &r);
            SetWindowPos(ui.window, NULL, 0, 0, r.right - r.left + LARGE_W - (ui.preview.right - ui.preview.left),
                r.bottom - r.top + LARGE_H - (ui.preview.bottom - ui.preview.top), SWP_NOZORDER | SWP_NOACTIVATE);
            settle();
        }
        check(abs(ui.preview.right - ui.preview.left - LARGE_W) <= 4 && abs(ui.preview.bottom - ui.preview.top - LARGE_H) <= 4,
            name, "the preview has %ldx%ld pixels", ui.preview.right - ui.preview.left, ui.preview.bottom - ui.preview.top);
        for (i = 0; i < 6; i++) {
            Shown s;
            if (i == 0) send_bar(1, SB_TOP);
            else send_bar(i < 5, i < 5 ? SB_PAGEDOWN : SB_BOTTOM);
            s = see(name);
            check_percent(&s, 400, name);
            check(abs(s.seen.left - s.box.left) <= 3 && abs(s.seen.top - s.box.top) <= 3
                && abs(s.seen.right - s.box.right) <= 3 && abs(s.seen.bottom - s.box.bottom) <= 3, name,
                "place %d shows the page in %ldx%ld of %ldx%ld pixels", i, s.seen.right - s.seen.left,
                s.seen.bottom - s.seen.top, s.box.right - s.box.left, s.box.bottom - s.box.top);
            if (i != 2) continue;
            drawn = renders;
            drag((POINT){1000, 1000}, (POINT){980, 980});
            check(renders == drawn, name, "a move of 20 pixels rendered the page again");
        }
    }
    clear_document();
    SetWindowLongPtrW(ui.window, GWLP_WNDPROC, (LONG_PTR)limited_proc);
    free(pdf.bytes);
}

/* The pixels of the window as they are now, without asking it to paint. */
static Picture window_picture(void) {
    RECT client;
    Picture p;
    HDC dc = GetDCEx(ui.window, NULL, DCX_CACHE); /* Includes the child windows. */
    GetClientRect(ui.window, &client);
    p = new_picture(client.right, client.bottom);
    BitBlt(p.dc, 0, 0, p.w, p.h, dc, 0, 0, SRCCOPY);
    GdiFlush();
    ReleaseDC(ui.window, dc);
    return p;
}

/* The colour behind the text, read in the corner of the window. */
static uint32_t empty_color(const Picture *p) { return p->pixels[(p->h - 2) * p->w + 2] & 0xFFFFFF; }

/* Pixels below the page strip that hold text, such as the page number. */
static int text_pixels(const Picture *p) {
    int i, count = 0;
    for (i = (ui.strip.bottom + 1) * p->w; i < p->w * p->h; i++) count += (p->pixels[i] & 0xFFFFFF) != empty_color(p);
    return count;
}

/* Pixels below the page strip that are empty in the finished picture but not in this one. */
static int stale_pixels(const Picture *now, const Picture *finished) {
    uint32_t empty = empty_color(finished);
    int i, count = 0;
    for (i = (ui.strip.bottom + 1) * now->w; i < now->w * now->h; i++)
        if ((finished->pixels[i] & 0xFFFFFF) == empty && (now->pixels[i] & 0xFFFFFF) != empty) count++;
    return count;
}

/* The status and the page number change places with the length of the status. A save sets the
   status and then does not paint for a while, so the old text must be gone at once. Only a
   window on the screen is painted. */
static void test_status_change(void) {
    static const char name[] = "Status in the smallest window";
    static const char *const texts[] = {
        "Saved    original 200,000,001 B    estimate 100,000,000 B    actual 100,000,000 B    Check signatures"
        "    Omitted some attachments, some page labels, metadata, some links    Check accessibility, forms",
        status, "Limit exceeded. Best 200,000,001 B, limit 100,000,000 B. Remove pages or raise the limit.", "",
        "Saved    original 200,000,001 B    estimate 100,000,000 B    actual 100,000,000 B    Check signatures"
        "    Omitted some attachments, some page labels, metadata, some links, layer configs/radio groups",
        "Saving...", status,
    };
    size_t i;
    restart(0);
    change_dpi(test_dpi); /* The smallest size. */
    SetWindowPos(ui.window, HWND_TOP, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW);
    settle();
    for (i = 0; i < sizeof texts / sizeof texts[0]; i++) {
        Picture at_once, later, finished;
        int first_count, later_count;
        bp_ui_update(1000, 1, FLAG_SAVE | FLAG_UNDO, (const uint8_t *)texts[i], strlen(texts[i]));
        at_once = window_picture();
        settle();
        later = window_picture();
        RedrawWindow(ui.window, NULL, NULL, RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_UPDATENOW);
        settle();
        finished = window_picture();
        first_count = stale_pixels(&at_once, &finished);
        later_count = stale_pixels(&later, &finished);
        check(!first_count, name, "%d pixels of the old text stay beside text %d until the window paints", first_count, (int)i);
        check(!later_count, name, "%d pixels of the old text stay beside text %d", later_count, (int)i);
        check(text_pixels(&finished) > 100, name, "the picture of the window shows no text");
        free_picture(&at_once);
        free_picture(&later);
        free_picture(&finished);
    }
    SetWindowPos(ui.window, NULL, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_HIDEWINDOW);
    settle();
    clear_events();
}

int main(void) {
    static void (*const tests[])(void) = {
        test_controls, test_contrast, test_steps, test_beyond, test_keys, test_typing, test_wheel_zoom,
        test_wheel_move, test_bars, test_drag, test_move_keys, test_strip, test_pair, test_small_moves, test_focus,
        test_focus_bar, test_reload,
        test_reload_pair, test_order, test_undo_edit, test_thin, test_busy,
        test_lost_release, test_press_first, test_failure, test_resize, test_memory, test_layout,
    };
    static const int scales[] = {96, 144, 192};
    size_t i, k;
    if (!memory_controls()) {
        fprintf(stderr, "windows_zoom: invalid memory verdict\n");
        return 1;
    }
    if (!bp_ui_open()) {
        fprintf(stderr, "FAIL workspace did not open\n");
        return 1;
    }
    first_pdf = make_pdf(first, PAGES);
    edited_pdf = make_pdf(edited, PAGES);
    smaller_pdf = make_pdf(smaller, PAGES);
    hold(0, 0);
    SetActiveWindow(ui.window);
    for (i = 0; i < sizeof scales / sizeof scales[0]; i++) {
        change_dpi(scales[i]);
        for (k = 0; k < sizeof tests / sizeof tests[0]; k++) tests[k]();
    }
    test_large();
    for (i = 0; i < sizeof scales / sizeof scales[0]; i++) {
        change_dpi(scales[i]);
        test_status_change();
    }
    check(!IsWindowVisible(ui.window), "Cleanup", "the window was shown");
    clear_events();
    bp_ui_close();
    if (failures) {
        fprintf(stderr, "windows_zoom: %d of %d checks failed\n", failures, checks);
        return 1;
    }
    printf("windows_zoom: %d checks passed\n", checks);
    return 0;
}
