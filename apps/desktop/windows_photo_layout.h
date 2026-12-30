/* Photo dialog geometry and drawing. Included only by the photo dialog headers. */
#ifndef BP_WINDOWS_PHOTO_LAYOUT_H
#define BP_WINDOWS_PHOTO_LAYOUT_H

#include "ui_tokens.h"
#include "windows_view.h"
#include "windows_photo_controls.h"
#include <commctrl.h>

enum {
    PHOTO_ID = 200, PHOTO_LABEL_ID = 220,
    PHOTO_GRAY_ID = 240, PHOTO_WARNING_ID, PHOTO_ERROR_ID, PHOTO_RESET_ID
};

/* Logical units at 96 DPI. The fields scroll when the screen is too small for them.
   The footer with the error and the buttons always stays in view. */
enum {
    PHOTO_W = 636, PHOTO_COLUMN = 314, PHOTO_ROW = BP_HIT + BP_GAP, PHOTO_ROWS = 7,
    PHOTO_GRAY_ROW = 4, PHOTO_LABEL_W = 120, PHOTO_INPUT_W = 170, PHOTO_LINE_H = 24,
    PHOTO_TEXT_H = 20, PHOTO_BUTTON_W = 112, PHOTO_RESET_W = 150,
    PHOTO_RESET_MIN = 120, /* Still shows the whole Reset text. */
    PHOTO_FIELDS_H = BP_MARGIN + PHOTO_ROWS * PHOTO_ROW + PHOTO_LINE_H,
    PHOTO_H = PHOTO_FIELDS_H + BP_GAP + PHOTO_LINE_H + BP_GAP + BP_HIT + BP_MARGIN
};

typedef struct {
    HWND window;
    HFONT font;
    int dpi;
    PhotoForm *form;
    WNDPROC edit_base, combo_base, label_base;
    RECT fields;  /* The client area above the footer. */
    POINT scroll; /* Pixels hidden to the left of and above that area. */
    int wheel;
    int moving; /* Set while the user drags the dialog. */
} PhotoDialog;

static PhotoDialog photo;

static int photo_px(int logical) { return MulDiv(logical, photo.dpi, 96); }

static HWND photo_item(int id) { return GetDlgItem(photo.window, id); }

/* Places a control among the scrolling fields and cuts off what would cover the footer. */
static void photo_put(int id, int x, int y, int w, int h) {
    HWND control = photo_item(id);
    int top = photo_px(y) - photo.scroll.y;
    HRGN part = NULL;
    RECT r;
    MoveWindow(control, photo_px(x) - photo.scroll.x, top, photo_px(w), photo_px(h), TRUE);
    GetWindowRect(control, &r);
    if (top + r.bottom - r.top > photo.fields.bottom)
        part = CreateRectRgn(0, 0, r.right - r.left, max(photo.fields.bottom - top, 0));
    SetWindowRgn(control, part, TRUE);
}

/* The number of open list rows that fit above or below any control on this screen. */
static int photo_list_rows(int count) {
    MONITORINFO monitor = {.cbSize = sizeof monitor};
    int row = photo_px(BP_HIT), rows;
    if (!GetMonitorInfoW(MonitorFromWindow(photo.window, MONITOR_DEFAULTTONEAREST), &monitor))
        return count;
    rows = (monitor.rcWork.bottom - monitor.rcWork.top - row) / 2 / row;
    return max(min(rows, count), 1);
}

static void photo_place_fields(void) {
    int i;
    for (i = 0; i < PHOTO_FIELDS; i++) {
        const PhotoField *f = &photo_fields[i];
        int x = BP_MARGIN + f->column * PHOTO_COLUMN, y = BP_MARGIN + f->row * PHOTO_ROW;
        /* The height of a combo box includes its open list. */
        int list = f->choices ? photo_list_rows(f->count) * BP_HIT + BP_GAP : 0;
        photo_put(PHOTO_LABEL_ID + i, x, y, PHOTO_LABEL_W, BP_HIT);
        photo_put(PHOTO_ID + i, x + PHOTO_LABEL_W, y, PHOTO_INPUT_W, BP_HIT + list);
    }
    photo_put(PHOTO_GRAY_ID, BP_MARGIN + PHOTO_COLUMN, BP_MARGIN + PHOTO_GRAY_ROW * PHOTO_ROW,
        PHOTO_LABEL_W + PHOTO_INPUT_W, BP_HIT);
    photo_put(PHOTO_WARNING_ID, BP_MARGIN + PHOTO_LABEL_W, BP_MARGIN + PHOTO_ROWS * PHOTO_ROW,
        PHOTO_INPUT_W, PHOTO_LINE_H);
}

/* On a narrow screen the buttons give up width, so the gaps between them remain. */
static void photo_place_footer(void) {
    int margin = photo_px(BP_MARGIN), gap = photo_px(BP_GAP), hit = photo_px(BP_HIT);
    int button = photo_px(PHOTO_BUTTON_W), right = photo.fields.right - margin, y;
    int room = max(right - margin - 2 * gap, 0);
    int reset = min(room - 2 * button, photo_px(PHOTO_RESET_W));
    RECT client;
    reset = max(reset, min(photo_px(PHOTO_RESET_MIN), room));
    button = min(button, (room - reset) / 2);
    GetClientRect(photo.window, &client);
    y = client.bottom - margin - hit;
    MoveWindow(photo_item(PHOTO_ERROR_ID), margin, photo.fields.bottom + gap,
        max(right - margin, 0), max(y - photo.fields.bottom - 2 * gap, 0), TRUE);
    MoveWindow(photo_item(PHOTO_RESET_ID), margin, y, reset, hit, TRUE);
    MoveWindow(photo_item(IDCANCEL), right - 2 * button - gap, y, button, hit, TRUE);
    MoveWindow(photo_item(IDOK), right - button, y, button, hit, TRUE);
}

static void photo_set_bar(int bar, DWORD style, int extent, int page, LONG *position) {
    SCROLLINFO info = {.cbSize = sizeof info, .fMask = SIF_RANGE | SIF_PAGE | SIF_POS};
    *position = max(min(*position, extent - page), 0);
    if (!(GetWindowLongW(photo.window, GWL_STYLE) & style)) return;
    info.nMax = extent - 1;
    info.nPage = (UINT)page;
    info.nPos = *position;
    SetScrollInfo(photo.window, bar, &info, TRUE);
}

static void photo_arrange(void) {
    photo_set_bar(SB_VERT, WS_VSCROLL, photo_px(PHOTO_FIELDS_H), photo.fields.bottom,
        &photo.scroll.y);
    photo_set_bar(SB_HORZ, WS_HSCROLL, photo_px(PHOTO_W), photo.fields.right, &photo.scroll.x);
    photo_place_fields();
    photo_place_footer();
    InvalidateRect(photo.window, NULL, TRUE);
}

/* A narrow dialog needs a second line for the error. */
static void photo_measure(void) {
    int footer = photo_px(PHOTO_H) - photo_px(PHOTO_FIELDS_H);
    GetClientRect(photo.window, &photo.fields);
    if (photo.fields.right < photo_px(PHOTO_W)) footer += photo_px(PHOTO_LINE_H);
    photo.fields.bottom = max(photo.fields.bottom - footer, 0);
}

/* One scroll bar takes room that can make the other one necessary, hence two passes. */
static void photo_layout(void) {
    int pass;
    ShowScrollBar(photo.window, SB_BOTH, FALSE);
    photo_measure();
    for (pass = 0; pass < 2; pass++) {
        if (photo.fields.bottom < photo_px(PHOTO_FIELDS_H))
            ShowScrollBar(photo.window, SB_VERT, TRUE);
        photo_measure();
        if (photo.fields.right < photo_px(PHOTO_W)) ShowScrollBar(photo.window, SB_HORZ, TRUE);
        photo_measure();
    }
    photo_arrange();
}

/* Makes closed boxes exactly as tall as the minimum target, whatever border they have. */
static void photo_size_lists(void) {
    int i, row = photo_px(BP_HIT);
    for (i = 0; i < PHOTO_FIELDS; i++) {
        HWND control = photo_item(PHOTO_ID + i);
        int border;
        RECT r;
        if (!photo_fields[i].choices) continue;
        SendMessageW(control, CB_SETMINVISIBLE,
            (WPARAM)photo_list_rows(photo_fields[i].count), 0);
        SendMessageW(control, CB_SETITEMHEIGHT, 0, row);
        SendMessageW(control, CB_SETITEMHEIGHT, (WPARAM)-1, row);
        GetWindowRect(control, &r);
        border = (int)(r.bottom - r.top) - row;
        if (border > 0 && border < row / 2)
            SendMessageW(control, CB_SETITEMHEIGHT, (WPARAM)-1, row - border);
    }
}

/* The dialog keeps its own font because the workspace may replace its font meanwhile. */
static void photo_style(void) {
    HFONT old = photo.font;
    LOGFONTW face;
    HWND child;
    if (GetObjectW(ui.theme.font, sizeof face, &face)) {
        face.lfHeight = -photo_px(14);
        photo.font = CreateFontIndirectW(&face);
    }
    for (child = GetWindow(photo.window, GW_CHILD); child; child = GetWindow(child, GW_HWNDNEXT))
        SendMessageW(child, WM_SETFONT, (WPARAM)photo.font, FALSE);
    if (old && old != photo.font) DeleteObject(old);
    photo_layout();
    photo_size_lists();
    photo_arrange();
}

/* The size of a scroll bar at the dialog's DPI. System metrics use the system DPI. */
static int photo_bar_size(int metric) {
    HDC dc = GetDC(NULL);
    int size = GetSystemMetrics(metric), dpi = GetDeviceCaps(dc, LOGPIXELSX);
    ReleaseDC(NULL, dc);
    return max(size, MulDiv(size, photo.dpi, max(dpi, 1))) + 1;
}

/* The outer size for the planned client area, limited to the screen. */
static SIZE photo_outer(const RECT *work) {
    int wide = work->right - work->left, high = work->bottom - work->top;
    RECT outer, client;
    SIZE size;
    GetWindowRect(photo.window, &outer);
    GetClientRect(photo.window, &client);
    size.cx = photo_px(PHOTO_W) + (outer.right - outer.left) - client.right;
    size.cy = photo_px(PHOTO_H) + (outer.bottom - outer.top) - client.bottom;
    if (size.cx > wide) {
        size.cx = wide;
        size.cy += photo_bar_size(SM_CYHSCROLL) + photo_px(PHOTO_LINE_H);
    }
    if (size.cy > high) {
        size.cy = high;
        size.cx = min(size.cx + photo_bar_size(SM_CXVSCROLL), wide);
    }
    return size;
}

/* Sizes the dialog for its screen and keeps all of it inside the work area. Centers it
   over the workspace unless it keeps its place. */
static void photo_fit(int keep_place) {
    MONITORINFO monitor = {.cbSize = sizeof monitor};
    HWND anchor = keep_place ? photo.window : ui.window;
    RECT at, *work = &monitor.rcWork;
    SIZE size;
    int x, y;
    GetWindowRect(anchor, &at);
    if (!GetMonitorInfoW(MonitorFromWindow(anchor, MONITOR_DEFAULTTONEAREST), &monitor))
        *work = at;
    ShowScrollBar(photo.window, SB_BOTH, FALSE);
    size = photo_outer(work);
    x = keep_place ? at.left : (at.left + at.right - size.cx) / 2;
    y = keep_place ? at.top : (at.top + at.bottom - size.cy) / 2;
    x = max(min(x, work->right - size.cx), work->left);
    y = max(min(y, work->bottom - size.cy), work->top);
    SetWindowPos(photo.window, NULL, x, y, size.cx, size.cy, SWP_NOZORDER | SWP_NOACTIVATE);
}

/* The final size and place wait until the end of a drag. */
static void photo_drag(int moving) {
    photo.moving = moving;
    if (moving) return;
    photo_fit(1);
    photo_style();
}

/* During a drag only the place suggested by Windows is safe. Any other size or place
   could put the dialog back on the previous screen and make it jump between the two. */
static void photo_rescale(int dpi, const RECT *place) {
    photo.dpi = dpi;
    photo.scroll = (POINT){0, 0};
    SetWindowPos(photo.window, NULL, place->left, place->top, place->right - place->left,
        place->bottom - place->top, SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED);
    if (!photo.moving) photo_fit(1);
    photo_style();
}

static void photo_fill(HDC dc, const RECT *r, COLORREF color) {
    SetDCBrushColor(dc, color);
    FillRect(dc, r, (HBRUSH)GetStockObject(DC_BRUSH));
}

static void photo_write(HDC dc, const WCHAR *text, RECT r, COLORREF color, UINT format) {
    HGDIOBJ old = SelectObject(dc, photo.font ? photo.font : ui.theme.font);
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, color);
    DrawTextW(dc, text, -1, &r, format | DT_VCENTER | DT_SINGLELINE);
    SelectObject(dc, old);
}

static void photo_frame(HDC dc, const RECT *r, COLORREF fill, int focused) {
    const UiTheme *t = &ui.theme;
    photo_fill(dc, r, t->bg);
    ui_round(dc, r, fill, focused ? t->focus : t->border, focused ? photo_px(2) : 1);
}

/* Draws a list row, or the chosen value inside a closed combo box. */
static void photo_draw_choice(const DRAWITEMSTRUCT *d) {
    const UiTheme *t = &ui.theme;
    int field = (int)d->CtlID - PHOTO_ID, on = IsWindowEnabled(d->hwndItem);
    int closed = (d->itemState & ODS_COMBOBOXEDIT) != 0;
    int picked = !closed && (d->itemState & ODS_SELECTED);
    COLORREF fill = picked ? t->accent : on ? t->surface : t->bg;
    COLORREF ink = picked ? t->on_accent : on ? t->text : t->disabled;
    UINT format = DT_LEFT | DT_NOPREFIX | DT_END_ELLIPSIS;
    const WCHAR *text;
    RECT r = d->rcItem;
    if (field < 0 || field >= PHOTO_FIELDS || !photo_fields[field].choices) return;
    if (closed) photo_frame(d->hDC, &r, fill, (d->itemState & ODS_FOCUS) != 0);
    else photo_fill(d->hDC, &r, fill);
    if (d->itemID >= (UINT)photo_fields[field].count) return;
    InflateRect(&r, -photo_px(BP_GAP), 0);
    text = photo_fields[field].choices[d->itemID].label;
    photo_write(d->hDC, text, r, ink, format);
    /* Smoothing leaves thin strokes too pale in a contrast theme. A second pass fills them. */
    if (!on && t->contrast) photo_write(d->hDC, text, r, ink, format);
}

/* Custom drawing keeps the default-button behavior that owner-drawn buttons lose.
   Without themed controls Windows sends no request and draws the buttons itself. */
static int photo_draw_button(const NMHDR *header) {
    const NMCUSTOMDRAW *d = (const NMCUSTOMDRAW *)header;
    const UiTheme *t = &ui.theme;
    int primary = header->idFrom == IDOK;
    UiButtonColors c;
    RECT r;
    WCHAR text[32];
    if (header->code != NM_CUSTOMDRAW || (!primary && header->idFrom != IDCANCEL
            && header->idFrom != PHOTO_RESET_ID)) return 0;
    if (d->dwDrawStage != CDDS_PREPAINT) return 0;
    r = d->rc;
    c = ui_button_colors(primary, (d->uItemState & CDIS_SELECTED) != 0);
    photo_fill(d->hdc, &r, t->bg);
    if (d->uItemState & CDIS_FOCUS) ui_round(d->hdc, &r, t->bg, t->focus, photo_px(2));
    InflateRect(&r, -photo_px(4), -photo_px(4));
    ui_round(d->hdc, &r, c.fill, c.edge, 1);
    GetWindowTextW(header->hwndFrom, text, 32);
    photo_write(d->hdc, text, r, c.ink, DT_CENTER);
    SetWindowLongPtrW(photo.window, DWLP_MSGRESULT, CDRF_SKIPDEFAULT);
    return 1;
}

/* A line above the footer shows that the fields continue below it. */
static void photo_paint(void) {
    PAINTSTRUCT p;
    HDC dc = BeginPaint(photo.window, &p);
    RECT line = photo.fields;
    line.top = line.bottom;
    line.bottom++;
    if (photo.fields.bottom < photo_px(PHOTO_FIELDS_H)) photo_fill(dc, &line, ui.theme.border);
    EndPaint(photo.window, &p);
}

/* The text area of a number field, centered in its full-height frame. */
static void photo_inner(RECT *r) {
    int space = max((int)(r->bottom - r->top) - photo_px(PHOTO_TEXT_H), 0) / 2;
    InflateRect(r, -min(photo_px(10), (int)(r->right - r->left) / 2), -space);
}

static void photo_draw_edit(HWND control) {
    HDC dc = GetWindowDC(control);
    RECT r, inner;
    if (!dc) return;
    GetWindowRect(control, &r);
    OffsetRect(&r, -r.left, -r.top);
    inner = r;
    photo_inner(&inner);
    ExcludeClipRect(dc, inner.left, inner.top, inner.right, inner.bottom);
    photo_frame(dc, &r, IsWindowEnabled(control) ? ui.theme.surface : ui.theme.bg,
        GetFocus() == control);
    ReleaseDC(control, dc);
}

/* The frame belongs to the number field, so all of it accepts clicks and touch. */
static LRESULT CALLBACK photo_edit_proc(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    LRESULT result;
    switch (m) {
    case WM_NCCALCSIZE:
        photo_inner(wp ? &((NCCALCSIZE_PARAMS *)lp)->rgrc[0] : (RECT *)lp);
        return 0;
    case WM_NCHITTEST: return HTCLIENT;
    case WM_NCPAINT: photo_draw_edit(w); return 0;
    case WM_CHAR:
        if (ui_select_all(w, wp)) return 0;
        break;
    default: break;
    }
    result = CallWindowProcW(photo.edit_base, w, m, wp, lp);
    if (m == WM_SETFOCUS || m == WM_KILLFOCUS || m == WM_ENABLE)
        RedrawWindow(w, NULL, NULL, RDW_FRAME | RDW_INVALIDATE);
    return result;
}

/* Windows draws a disabled label in its own pale grey, whatever colour the dialog sets. */
static LRESULT CALLBACK photo_label_proc(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    const UiTheme *t = &ui.theme;
    WCHAR text[64];
    PAINTSTRUCT paint;
    HGDIOBJ old;
    RECT r;
    if (m == WM_ENABLE) {
        InvalidateRect(w, NULL, TRUE);
        return 0;
    }
    if (m != WM_PAINT || IsWindowEnabled(w))
        return CallWindowProcW(photo.label_base, w, m, wp, lp);
    BeginPaint(w, &paint);
    GetClientRect(w, &r);
    GetWindowTextW(w, text, 64);
    old = SelectObject(paint.hdc, (HFONT)SendMessageW(w, WM_GETFONT, 0, 0));
    SetTextColor(paint.hdc, t->disabled);
    SetBkColor(paint.hdc, t->bg);
    FillRect(paint.hdc, &r, t->bg_brush);
    DrawTextW(paint.hdc, text, -1, &r, wcschr(text, L'\n') ? DT_LEFT : DT_SINGLELINE | DT_VCENTER);
    SelectObject(paint.hdc, old);
    EndPaint(w, &paint);
    return 0;
}

#endif
