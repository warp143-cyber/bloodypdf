/* Checks that the labels, values and drop-down arrows of unavailable fields in Photo settings stay readable in
   Windows, and that each is drawn again when its field changes state. The dialog appears for a moment.
   No arguments. Returns 0 when all pass. */
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0601
#endif
#include <windows.h>
#include <math.h>
#include <stdio.h>

/* bp_ui_open shows its window. Only child windows may change visibility here. */
static BOOL WINAPI fixture_show(HWND w, int command) {
    return GetWindowLongPtrW(w, GWL_STYLE) & WS_CHILD ? ShowWindow(w, command) : FALSE;
}

#define ShowWindow fixture_show
#include "../../apps/desktop/windows.c"

enum { LABEL_W = 400, LABEL_H = 100 };
/* The limits for ordinary text and for icons, also when unavailable. */
static const double readable = 4.5, visible = 3;

typedef struct {
    COLORREF pixel[LABEL_H][LABEL_W];
    int w, h;
} Shot;

static int checks, failures, visited;

static int check(int ok, const char *name, const char *what) {
    checks++;
    if (ok) return 1;
    failures++;
    fprintf(stderr, "FAIL %s: %s\n", name, what);
    return 0;
}

static double channel(int value) {
    double part = value / 255.0;
    return part <= 0.04045 ? part / 12.92 : pow((part + 0.055) / 1.055, 2.4);
}

static double luminance(COLORREF c) {
    return 0.2126 * channel(GetRValue(c)) + 0.7152 * channel(GetGValue(c)) + 0.0722 * channel(GetBValue(c));
}

static double contrast(COLORREF a, COLORREF b) {
    double x = luminance(a), y = luminance(b);
    return (max(x, y) + 0.05) / (min(x, y) + 0.05);
}

static void take(HWND w, const RECT *r, Shot *shot) {
    HDC dc = GetDC(w);
    int x, y;
    ZeroMemory(shot, sizeof *shot);
    shot->w = min(r->right - r->left, LABEL_W);
    shot->h = min(r->bottom - r->top, LABEL_H);
    for (y = 0; y < shot->h; y++)
        for (x = 0; x < shot->w; x++) shot->pixel[y][x] = GetPixel(dc, r->left + x, r->top + y);
    ReleaseDC(w, dc);
}

/* The mark is the colour furthest from the background, which fills the first corner. */
static double mark_contrast(const Shot *shot) {
    double best = 1;
    int x, y;
    for (y = 0; y < shot->h; y++)
        for (x = 0; x < shot->w; x++) best = max(best, contrast(shot->pixel[y][x], shot->pixel[0][0]));
    return best;
}

/* Compares what is on screen with a fresh drawing, which must reach the limit. */
static void check_mark(const char *name, const char *kind, int field, HWND w, const RECT *r, double limit) {
    static Shot seen, fresh;
    char what[96];
    double ratio;
    UpdateWindow(w);
    take(w, r, &seen);
    RedrawWindow(w, NULL, NULL, RDW_INVALIDATE | RDW_ERASE | RDW_UPDATENOW);
    take(w, r, &fresh);
    ratio = mark_contrast(&fresh);
    if (field == PHOTO_SHEET && strcmp(kind, "value") == 0)
        printf("%s: photos per sheet contrast %.2f:1\n", name, ratio);
    snprintf(what, sizeof what, "%s %d has a contrast of %.2f", kind, field, ratio);
    check(ratio >= limit, name, what);
    snprintf(what, sizeof what, "%s %d was not drawn again", kind, field);
    check(memcmp(&seen, &fresh, sizeof seen) == 0, name, what);
}

static void check_fields(const char *name, int unavailable) {
    int i, found = 0;
    for (i = 0; i < PHOTO_FIELDS; i++) {
        HWND label = photo_item(PHOTO_LABEL_ID + i), field = photo_item(PHOTO_ID + i);
        COMBOBOXINFO info = {.cbSize = sizeof info};
        RECT r;
        GetClientRect(label, &r);
        check_mark(name, "label", i, label, &r, readable);
        if (photo_fields[i].choices && check(GetComboBoxInfo(field, &info), name, "no arrow was found")) {
            InflateRect(&info.rcButton, -3, -3); /* Leaves out the edge of the arrow button. */
            check_mark(name, "arrow", i, field, &info.rcButton, visible);
        }
        check(IsWindowEnabled(label) == IsWindowEnabled(field), name, "a label and its field differ");
        found += !IsWindowEnabled(label);
    }
    check(found == unavailable, name, "the wrong number of fields is unavailable");
}

static void choose_paper(int paper) {
    SendMessageW(photo_item(PHOTO_ID + PHOTO_PAPER), CB_SETCURSEL, (WPARAM)paper, 0);
    SendMessageW(photo.window, WM_COMMAND, MAKEWPARAM(PHOTO_ID + PHOTO_PAPER, CBN_SELCHANGE),
        (LPARAM)photo_item(PHOTO_ID + PHOTO_PAPER));
}

/* The value of an unavailable drop-down in the colours of the white contrast theme. */
static void check_contrast_values(const char *name) {
    UiTheme *t = &ui.theme;
    UiTheme before = *t;
    int i;
    t->contrast = 1;
    t->bg = t->surface = RGB(255, 250, 239);
    t->border = t->text = RGB(61, 61, 61);
    t->disabled = RGB(103, 103, 103);
    /* Paint the new palette before comparing two redraws of the same state. */
    RedrawWindow(photo.window, NULL, NULL, RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_UPDATENOW);
    int checked = 0;
    for (i = 0; i < PHOTO_FIELDS; i++) {
        HWND field = photo_item(PHOTO_ID + i);
        COMBOBOXINFO info = {.cbSize = sizeof info};
        if (!photo_fields[i].choices || IsWindowEnabled(field)) continue;
        if (!check(GetComboBoxInfo(field, &info), name, "no value was found")) continue;
        InflateRect(&info.rcItem, -photo_px(BP_GAP), -photo_px(BP_GAP)); /* Leaves out the frame. */
        check_mark(name, "value", i, field, &info.rcItem, readable);
        if (i == PHOTO_SHEET) checked = 1;
    }
    check(checked, name, "photos per sheet was not measured");
    *t = before;
    RedrawWindow(photo.window, NULL, NULL, RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_UPDATENOW);
}

/* Runs inside the message loop of the open dialog and closes it. */
static void CALLBACK drive(HWND w, UINT m, UINT_PTR id, DWORD time) {
    (void)w, (void)m, (void)time;
    if (!photo.window || !IsWindowVisible(photo.window)) return;
    KillTimer(NULL, id);
    visited++;
    check_fields("Original paper", 7);
    check_contrast_values("White contrast theme");
    choose_paper(PAPER_A4);
    check_fields("A4", 2);
    choose_paper(PAPER_CUSTOM);
    check_fields("Custom paper", 0);
    choose_paper(PAPER_ORIGINAL);
    check_fields("Original paper again", 7);
    PostMessageW(photo.window, WM_COMMAND, IDCANCEL, 0);
}

int main(void) {
    static PhotoForm form;
    if (!bp_ui_open()) {
        fprintf(stderr, "FAIL workspace did not open\n");
        return 1;
    }
    SetTimer(NULL, 0, 50, drive);
    check(photo_dialog(&form) == 0, "Photo settings", "the dialog did not close with Cancel");
    check(visited == 1, "Photo settings", "the dialog was not checked");
    bp_ui_close();
    if (failures) {
        fprintf(stderr, "windows_photo_labels: %d of %d checks failed\n", failures, checks);
        return 1;
    }
    printf("windows_photo_labels: %d checks passed\n", checks);
    return 0;
}
