/* Workspace state, tokens, layout and drawing. Included only by windows.c. */
#ifndef BP_WINDOWS_VIEW_H
#define BP_WINDOWS_VIEW_H

#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0601
#endif
#include <windows.h>
#include <stddef.h>
#include <stdint.h>
#include "ui_tokens.h"

enum {
    ID_ADD = 100, ID_SAVE, ID_UNDO, ID_REDO, ID_TARGET_LABEL, ID_TARGET, ID_APPLY,
    ID_LEFT, ID_RIGHT, ID_DUPLICATE, ID_DELETE, ID_COUNT, ID_STRIP,
    ID_TITLE, ID_DETAIL, ID_STATUS, ID_QUIT, ID_JPEG, ID_PNG,
    ID_BEFORE_LABEL, ID_AFTER_LABEL, ID_AFTER,
    ID_FILE = 141, /* 140 is ID_PHOTO in windows_actions.h. */
    ID_ROTATE_LEFT, ID_ROTATE_RIGHT, ID_CROP,
    ID_ZOOM_OUT, ID_ZOOM, ID_ZOOM_IN, ID_FIT, ID_ACROSS, ID_DOWN
};

enum { FLAG_UNDO = 1, FLAG_REDO = 2, FLAG_SAVE = 4, DRAG_TIMER = 1 };

/* Logical units at 96 DPI. TOP_Y is the top margin of the photo dialog. At MIN_H the
   preview keeps about 155 units, and the window still fits a 1080-pixel screen at 200%. */
enum {
    GAP = BP_MARGIN, CONTROL_H = BP_HIT, TOP_Y = 12, CARD_W = 108, CARD_H = 112,
    EDIT_H = 20, STATUS_H = 40, COUNT_X = 394, COUNT_W = 186,
    MIN_W = 780, MIN_H = 460, START_W = 1000, START_H = 720
};

typedef struct UiEvent {
    struct UiEvent *next;
    int32_t kind;
    uint64_t a, b;
    size_t len;
    uint8_t text[];
} UiEvent;

typedef struct {
    COLORREF bg, surface, border, text, disabled;
    COLORREF accent, accent_down, on_accent, tint, focus;
    HBRUSH bg_brush, surface_brush;
    HFONT font, title_font;
    int contrast; /* Windows high contrast is on. */
} UiTheme;

typedef struct {
    int on, moved, from, start_x, last_x, gap;
} UiDrag;

/* The document copy, and the image with the page and box it was rendered for. The box is
   empty when a zoom is set. scale is in pixels per point, and part is what the image shows
   of the page at that scale. */
typedef struct {
    uint8_t *pdf;
    size_t len;
    HBITMAP image;
    int page, w, h, stale;
    double scale;
    RECT part;
} UiPreview;

/* percent is 0 for Fit. The page size and the position are in points. */
typedef struct {
    int percent, pages, bars, waiting, dragging, wheel;
    double wide, high, left, top;
    POINT last;
    RECT area; /* The preview area with its scroll bars. */
} UiZoom;

typedef struct {
    HWND window, last_focus;
    HWND pending_focus;  /* Control that lost focus because a save or import disabled it. */
    HWND fallback_focus; /* Control that took over the focus from pending_focus. */
    WNDPROC strip_base;
    HACCEL keys, edit_keys;
    int dpi, column, quit, batch, flush, sizing;
    int importing; /* The current add event is followed by another one. */
    int pages, selected;
    uint64_t flags;
    WCHAR applied[32]; /* Target last sent to the core. */
    UiTheme theme;
    UiDrag drag;
    UiPreview view;
    UiZoom zoom;
    RECT preview, strip, target;
    UiEvent *head, *tail, *current;
} UiState;

static UiState ui;

/* Row 0 is the toolbar, row 1 the page actions, row 2 is placed by ui_layout. Row 3 is on the
   line of row 1, for controls that show something else than their text above.
   A negative x is measured from the right edge. */
typedef struct {
    int id;
    const WCHAR *kind, *text;
    DWORD style;
    int row, x, w;
} UiControl;

#define UI_BUTTON (WS_TABSTOP | BS_OWNERDRAW)
#define UI_LABEL (SS_NOPREFIX | SS_CENTERIMAGE)

static const UiControl ui_controls[] = {
    {ID_ADD, L"BUTTON", L"Add files", UI_BUTTON, 0, 16, 88},
    {ID_SAVE, L"BUTTON", L"Save a copy", UI_BUTTON, 0, 112, 108},
    {ID_UNDO, L"BUTTON", L"Undo", UI_BUTTON, 0, 236, 68},
    {ID_REDO, L"BUTTON", L"Redo", UI_BUTTON, 0, 312, 68},
    /* At MIN_W the target label starts 16 units after the File button. */
    {ID_FILE, L"BUTTON", L"File", UI_BUTTON, 0, 396, 56},
    {ID_TARGET_LABEL, L"STATIC", L"Target size (MB)", UI_LABEL | SS_RIGHT, 0, -312, 116},
    {ID_TARGET, L"EDIT", L"", WS_TABSTOP | ES_AUTOHSCROLL, 2, 0, 0},
    {ID_APPLY, L"BUTTON", L"Apply", UI_BUTTON, 0, -92, 76},
    {ID_LEFT, L"BUTTON", L"Move left", UI_BUTTON, 1, 16, 78},
    {ID_RIGHT, L"BUTTON", L"Move right", UI_BUTTON, 1, 98, 88},
    {ID_DUPLICATE, L"BUTTON", L"Duplicate", UI_BUTTON, 1, 190, 78},
    {ID_DELETE, L"BUTTON", L"Delete", UI_BUTTON, 1, 272, 60},
    {ID_ROTATE_LEFT, L"BUTTON", L"Rotate left", UI_BUTTON, 1, 336, 84},
    {ID_ROTATE_RIGHT, L"BUTTON", L"Rotate right", UI_BUTTON, 1, 424, 94},
    {ID_CROP, L"BUTTON", L"Crop", UI_BUTTON, 1, 522, 50},
    /* The text is the name for screen readers. At MIN_W this starts 8 units after Crop. */
    {ID_ZOOM_OUT, L"BUTTON", L"Zoom out", UI_BUTTON, 3, -200, 48},
    {ID_ZOOM, L"STATIC", L"", UI_LABEL | SS_CENTER, 3, -152, 44},
    {ID_ZOOM_IN, L"BUTTON", L"Zoom in", UI_BUTTON, 3, -108, 48},
    {ID_FIT, L"BUTTON", L"Fit page", UI_BUTTON, 3, -60, 44},
    {ID_COUNT, L"STATIC", L"", UI_LABEL | SS_RIGHT, 2, 0, 0},
    {ID_ACROSS, L"SCROLLBAR", L"Move the page sideways", WS_TABSTOP | SBS_HORZ, 2, 0, 0},
    {ID_DOWN, L"SCROLLBAR", L"Move the page up and down", WS_TABSTOP | SBS_VERT, 2, 0, 0},
    {ID_STRIP, L"LISTBOX", L"Pages", WS_TABSTOP | WS_HSCROLL | LBS_NOTIFY | LBS_MULTICOLUMN |
        LBS_OWNERDRAWFIXED | LBS_HASSTRINGS | LBS_NOINTEGRALHEIGHT, 2, 0, 0},
    {ID_TITLE, L"STATIC", L"", SS_NOPREFIX | SS_CENTER, 2, 0, 0},
    {ID_DETAIL, L"STATIC", L"", SS_NOPREFIX | SS_CENTER, 2, 0, 0},
    /* Keyboard scrolling and copying keep long reports accessible without narrowing the footer. */
    {ID_STATUS, L"EDIT", L"", WS_TABSTOP | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL, 2, 0, 0},
    {ID_BEFORE_LABEL, L"STATIC", L"Before", UI_LABEL | SS_CENTER, 2, 0, 0},
    {ID_AFTER_LABEL, L"STATIC", L"After", UI_LABEL | SS_CENTER, 2, 0, 0},
    {ID_AFTER, L"STATIC", L"After preview", SS_OWNERDRAW, 2, 0, 0},
};

#define UI_CONTROL_COUNT (sizeof ui_controls / sizeof ui_controls[0])

static int ui_px(int logical) { return MulDiv(logical, ui.dpi, 96); }

/* Owner-drawn list rows cannot be taller than 255 pixels. */
static int ui_card_height(void) { return min(ui_px(CARD_H), 255); }

static HWND ui_item(int id) { return GetDlgItem(ui.window, id); }

/* Ctrl+A arrives as character 1. A classic Windows text field ignores it. */
static int ui_select_all(HWND edit, WPARAM character) {
    if (character != 1) return 0;
    SendMessageW(edit, EM_SETSEL, 0, -1);
    return 1;
}

#include "windows_theme.h"

static void compare_attach(void);
static void compare_layout(void);

static void zoom_attach(void); /* These are defined in windows_zoom.h. */
static void zoom_layout(void);
static void zoom_move(double left, double top);
static void zoom_sync(void);
static HBITMAP zoom_image(const uint8_t *pdf, size_t n);

/* Per-monitor DPI calls are looked up because older Windows versions lack them. */
static void ui_dpi_aware(void) {
    typedef BOOL(WINAPI *Aware)(HANDLE);
    Aware aware = (Aware)(void *)GetProcAddress(GetModuleHandleW(L"user32.dll"),
        "SetProcessDpiAwarenessContext");
    if (!aware || !aware((HANDLE)(INT_PTR)-4)) SetProcessDPIAware();
    ui.dpi = 96;
}

static int ui_window_dpi(void) {
    typedef UINT(WINAPI *WindowDpi)(HWND);
    WindowDpi window_dpi = (WindowDpi)(void *)GetProcAddress(GetModuleHandleW(L"user32.dll"),
        "GetDpiForWindow");
    HDC dc = GetDC(ui.window);
    int dpi = window_dpi ? (int)window_dpi(ui.window) : GetDeviceCaps(dc, LOGPIXELSY);
    ReleaseDC(ui.window, dc);
    return dpi > 0 ? dpi : 96;
}

static int ui_create_children(void) {
    size_t i;
    for (i = 0; i < UI_CONTROL_COUNT; i++) {
        const UiControl *u = &ui_controls[i];
        if (!CreateWindowExW(0, u->kind, u->text, u->style | WS_CHILD | WS_VISIBLE, 0, 0, 0, 0,
                ui.window, (HMENU)(INT_PTR)u->id, GetModuleHandleW(NULL), NULL)) return 0;
    }
    SendMessageW(ui_item(ID_TARGET), EM_SETLIMITTEXT, 1024, 0);
    compare_attach();
    zoom_attach();
    return 1;
}

static void ui_place(int id, int x, int y, int w, int h) {
    MoveWindow(ui_item(id), x, y, max(w, 0), max(h, 0), TRUE);
}

/* The page count is beside the zoom buttons. In a window without room for it there, it is
   beside the status, or below a status that needs the whole width. */
static void ui_place_status(void) {
    HWND status = ui_item(ID_STATUS);
    RECT c, need = {0};
    int gap = ui_px(GAP), high = ui_px(STATUS_H), count = ui_px(COUNT_W), y, w;
    WCHAR text[1024];
    HGDIOBJ old;
    HDC dc;
    GetClientRect(ui.window, &c);
    y = c.bottom - gap - high;
    w = c.right - 2 * gap;
    if (c.right - ui_px(COUNT_X) >= ui_px(578)) { /* 6 units after the Crop button. */
        ui_place(ID_COUNT, c.right - ui_px(COUNT_X), ui.strip.top - ui_px(BP_GAP) - ui_px(CONTROL_H),
            count, ui_px(CONTROL_H));
        ui_place(ID_STATUS, gap, y, w, high);
        return;
    }
    need.right = w - count - gap;
    GetWindowTextW(status, text, 1024);
    dc = GetDC(status);
    old = SelectObject(dc, ui.theme.font);
    DrawTextW(dc, text, -1, &need, DT_CALCRECT | DT_WORDBREAK | DT_NOPREFIX | DT_EXPANDTABS);
    SelectObject(dc, old);
    ReleaseDC(status, dc);
    if (need.bottom <= high && need.right <= w - count - gap) {
        w -= count + gap;
        ui_place(ID_COUNT, c.right - gap - count, y, count, high / 2);
    } else {
        y -= ui_px(6);
        ui_place(ID_COUNT, c.right - gap - count, y + high, count, high / 2);
    }
    ui_place(ID_STATUS, gap, y, w, high);
    InvalidateRect(status, NULL, TRUE); /* The old text wraps at the old width. */
}

static void ui_set_status(const WCHAR *text) {
    HWND status = ui_item(ID_STATUS);
    RECT before, after;
    GetWindowRect(status, &before);
    SetWindowTextW(status, text);
    if (!IsIconic(ui.window)) ui_place_status();
    GetWindowRect(status, &after);
    /* An import can block painting next, so clear the old places at once. */
    if (EqualRect(&before, &after)) UpdateWindow(status);
    else RedrawWindow(ui.window, NULL, NULL, RDW_UPDATENOW | RDW_ALLCHILDREN);
}

/* Reapplies fonts and metrics after creation, a DPI change or a theme change. */
static void ui_style_children(void) {
    HWND strip = ui_item(ID_STRIP);
    size_t i;
    for (i = 0; i < UI_CONTROL_COUNT; i++) {
        int id = ui_controls[i].id;
        HFONT font = id == ID_TITLE ? ui.theme.title_font : ui.theme.font;
        SendMessageW(ui_item(id), WM_SETFONT, (WPARAM)font, TRUE);
    }
    ui.column = ui_px(CARD_W);
    SendMessageW(strip, LB_SETITEMHEIGHT, 0, MAKELPARAM(ui_card_height(), 0));
    SendMessageW(strip, LB_SETCOLUMNWIDTH, (WPARAM)ui.column, 0);
}

static void ui_layout(void) {
    RECT c;
    int width, gap = ui_px(GAP), control = ui_px(CONTROL_H), space = ui_px(BP_GAP);
    int inset = ui_px(4); /* With space at the sides, the list clears the round corners. */
    int strip_h, page_y, status_y, middle;
    size_t i;
    if (!ui.window || !ui_item(ID_STATUS) || IsIconic(ui.window)) return;
    GetClientRect(ui.window, &c);
    width = c.right - 2 * gap;
    status_y = c.bottom - gap - ui_px(STATUS_H);
    /* Follows the real card height, because room for a second row would put two pages in
       each column and break the drag positions. */
    strip_h = ui_card_height() + ui_px(8) + GetSystemMetrics(SM_CYHSCROLL) + 2 * inset;
    SetRect(&ui.strip, gap, status_y - space - strip_h, gap + width, status_y - space);
    page_y = ui.strip.top - space - control;
    SetRect(&ui.preview, gap, gap + control + ui_px(12), gap + width, page_y - ui_px(12));
    zoom_layout();
    compare_layout();
    /* The pane may show less or more of the page now. A reload can end a comparison and start
       it again, so the position waits for zoom_measure. */
    if (!ui.view.stale) zoom_move(ui.zoom.left, ui.zoom.top);
    SetRect(&ui.target, c.right - ui_px(188), gap, c.right - ui_px(100), gap + control);
    for (i = 0; i < UI_CONTROL_COUNT; i++) {
        const UiControl *u = &ui_controls[i];
        int x = u->x < 0 ? c.right + ui_px(u->x) : ui_px(u->x);
        if (u->row != 2) ui_place(u->id, x, u->row ? page_y : gap, ui_px(u->w), control);
    }
    ui_place_status();
    /* A click on the frame around the field also focuses it, so the frame is the target. */
    ui_place(ID_TARGET, ui.target.left + ui_px(10),
        ui.target.top + ui_px((CONTROL_H - EDIT_H) / 2),
        ui.target.right - ui.target.left - ui_px(20), ui_px(EDIT_H));
    ui_place(ID_STRIP, ui.strip.left + space, ui.strip.top + inset, width - 2 * space,
        strip_h - 2 * inset);
    middle = (ui.preview.top + ui.preview.bottom) / 2;
    width = ui.preview.right - ui.preview.left;
    ui_place(ID_TITLE, gap * 2, middle - ui_px(34), width - 2 * gap, ui_px(28));
    ui_place(ID_DETAIL, gap * 2, middle, width - 2 * gap, ui_px(40));
    InvalidateRect(ui.window, NULL, FALSE);
}

static void ui_start_size(void) {
    RECT r = {0, 0, START_W, START_H};
    int w, h;
    SystemParametersInfoW(SPI_GETWORKAREA, 0, &r, 0);
    w = min(ui_px(START_W), (int)(r.right - r.left));
    h = min(ui_px(START_H), (int)(r.bottom - r.top));
    SetWindowPos(ui.window, NULL, (r.left + r.right - w) / 2, (r.top + r.bottom - h) / 2, w, h,
        SWP_NOZORDER | SWP_NOACTIVATE);
}

#include "windows_compare.h"

/* The zoom buttons show less than their name. */
static const WCHAR *ui_short_text(UINT id) {
    switch (id) {
    case ID_ZOOM_OUT: return L"\x2212"; /* A minus sign as wide as the plus. */
    case ID_ZOOM_IN: return L"+";
    case ID_FIT: return L"Fit";
    default: return NULL;
    }
}

static void ui_draw_button(const DRAWITEMSTRUCT *d) {
    const UiTheme *t = &ui.theme;
    UiButtonColors c = ui_button_colors(d->CtlID == ID_ADD, (d->itemState & ODS_SELECTED) != 0);
    RECT r = d->rcItem;
    WCHAR text[32];
    if (compare_draw(d)) return;
    if (d->itemState & ODS_DISABLED) {
        c.fill = t->bg;
        c.ink = t->disabled;
    }
    FillRect(d->hDC, &r, t->bg_brush);
    if (d->itemState & ODS_FOCUS) ui_round(d->hDC, &r, t->bg, t->focus, ui_px(2));
    InflateRect(&r, -ui_px(4), -ui_px(4));
    ui_round(d->hDC, &r, c.fill, c.edge, 1);
    GetWindowTextW(d->hwndItem, text, 32);
    ui_caption(d->hDC, ui_short_text(d->CtlID) ? ui_short_text(d->CtlID) : text, r, c.ink);
}

#include "windows_thumbnails.h"

static void ui_draw_card(const DRAWITEMSTRUCT *d) {
    const UiTheme *t = &ui.theme;
    int chosen = (d->itemState & ODS_SELECTED) != 0;
    RECT r = d->rcItem;
    WCHAR text[32];
    if (d->itemID == (UINT)-1) return;
    FillRect(d->hDC, &r, t->surface_brush);
    InflateRect(&r, -ui_px(4), -ui_px(4));
    ui_round(d->hDC, &r, chosen ? t->tint : t->bg, chosen ? t->accent : t->border,
        chosen ? ui_px(2) : 1);
    wsprintfW(text, L"Page %d", (int)d->itemID + 1);
    thumbnail_draw(d, r, text);
}

static LRESULT ui_control_color(HDC dc, HWND control) {
    int id = GetDlgCtrlID(control);
    int raised = id == ID_TARGET || id == ID_STRIP || id == ID_TITLE || id == ID_DETAIL;
    SetTextColor(dc, ui.theme.text);
    SetBkColor(dc, raised ? ui.theme.surface : ui.theme.bg);
    return (LRESULT)(raised ? ui.theme.surface_brush : ui.theme.bg_brush);
}

static void ui_sync_strip(void) {
    HWND strip = ui_item(ID_STRIP);
    WCHAR text[32];
    int have = (int)SendMessageW(strip, LB_GETCOUNT, 0, 0);
    if (have != ui.pages) {
        SendMessageW(strip, WM_SETREDRAW, FALSE, 0);
        while (have < ui.pages) {
            wsprintfW(text, L"Page %d", have + 1);
            if (SendMessageW(strip, LB_ADDSTRING, 0, (LPARAM)text) < 0) break;
            have++;
        }
        while (have > ui.pages) SendMessageW(strip, LB_DELETESTRING, (WPARAM)--have, 0);
        SendMessageW(strip, WM_SETREDRAW, TRUE, 0);
        InvalidateRect(strip, NULL, TRUE);
    }
    SendMessageW(strip, LB_SETCURSEL, (WPARAM)(ui.pages ? ui.selected : -1), 0);
}

/* Ends the drag but leaves the list selection and scroll position alone. Clearing on
   first keeps the WM_CAPTURECHANGED from ReleaseCapture from cancelling again. */
static void drag_stop(void) {
    HWND strip = ui_item(ID_STRIP);
    if (!ui.drag.on) return;
    ui.drag.on = 0;
    KillTimer(strip, DRAG_TIMER);
    if (GetCapture() == strip) ReleaseCapture();
    InvalidateRect(strip, NULL, TRUE);
}

/* Abandons the drag and shows the selected page again. */
static void drag_cancel(void) {
    if (!ui.drag.on) return;
    drag_stop();
    ui_sync_strip();
}

/* The title and detail fill the preview area only when there is no page image. */
static void ui_sync_text(void) {
    WCHAR text[96];
    int show = ui.view.image ? SW_HIDE : SW_SHOWNA;
    ShowWindow(ui_item(ID_TITLE), show);
    ShowWindow(ui_item(ID_DETAIL), show);
    compare_render();
    zoom_sync();
    if (!ui.pages) {
        SetWindowTextW(ui_item(ID_COUNT), L"No pages");
        SetWindowTextW(ui_item(ID_TITLE), L"Add files to start");
        SetWindowTextW(ui_item(ID_DETAIL),
            L"Press Ctrl+O to choose PDFs or images. Your files stay on this computer.");
        return;
    }
    wsprintfW(text, L"Page %d of %d selected", ui.selected + 1, ui.pages);
    SetWindowTextW(ui_item(ID_COUNT), text);
    wsprintfW(text, L"Page %d", ui.selected + 1);
    SetWindowTextW(ui_item(ID_TITLE), text);
    SetWindowTextW(ui_item(ID_DETAIL),
        L"The preview for this page could not be shown. You can still arrange the pages.");
}

/* Covers controls only. The File popup reads the state each time it opens. */
static void ui_enable(int id, int on) {
    HWND control = ui_item(id);
    if (control && (IsWindowEnabled(control) != 0) != (on != 0)) EnableWindow(control, on != 0);
}

/* Gives focus back after a save or the last file of an import, unless it has moved on
   from the fallback control. While another app is active, only the control that gets
   focus on return changes. */
static void ui_restore_focus(void) {
    HWND back = ui.pending_focus, focus = GetFocus();
    if (ui.importing) return;
    ui.pending_focus = NULL;
    if (!back || !IsWindowEnabled(back)) return;
    if (focus == ui.fallback_focus) SetFocus(back);
    else if (!focus && ui.last_focus == ui.fallback_focus) ui.last_focus = back;
}

/* Brings every control in line with the state, keeping focus on a usable control. */
static void ui_refresh(void) {
    HWND focus = GetFocus();
    int any = ui.pages > 0;
    ui_sync_strip();
    ui_sync_text();
    ui_enable(ID_SAVE, any && (ui.flags & FLAG_SAVE));
    ui_enable(ID_UNDO, (ui.flags & FLAG_UNDO) != 0);
    ui_enable(ID_REDO, (ui.flags & FLAG_REDO) != 0);
    ui_enable(ID_LEFT, any && ui.selected > 0);
    ui_enable(ID_RIGHT, any && ui.selected + 1 < ui.pages);
    ui_enable(ID_DUPLICATE, any);
    ui_enable(ID_DELETE, any);
    ui_enable(ID_ROTATE_LEFT, any);
    ui_enable(ID_ROTATE_RIGHT, any);
    ui_enable(ID_CROP, any);
    ui_enable(ID_STRIP, any);
    if (focus && IsChild(ui.window, focus) && !IsWindowEnabled(focus)) {
        ui.pending_focus = ui.flush || ui.importing ? focus : NULL;
        ui.fallback_focus = ui_item(any ? ID_STRIP : ID_ADD);
        SetFocus(ui.fallback_focus);
    } else {
        ui_restore_focus();
    }
}

#endif
