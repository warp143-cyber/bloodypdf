/* Zoom and position of the page preview. Included only by windows_actions.h. */
#ifndef BP_WINDOWS_ZOOM_H
#define BP_WINDOWS_ZOOM_H

#include "windows_view.h"

/* ZOOM_LINE is one wheel step or arrow key in logical units. ZOOM_SIDE_MAX keeps the
   pixels of a huge page within an int. */
enum { ZOOM_TIMER = 2, ZOOM_LINE = 48, ZOOM_SIDE_MAX = 1 << 24 };
enum { BAR_ACROSS = 1, BAR_DOWN = 2 };

static const int zoom_steps[] = {25, 33, 50, 67, 75, 100, 125, 150, 200, 300, 400};

static WNDPROC zoom_bar_base;

static RECT preview_box(void); /* These are defined in windows_actions.h. */
static void preview_drop_image(void);
static void preview_render(void);

/* A step that could not be rendered still lets the user choose another one or Fit. */
static int zoom_ready(void) {
    return ui.pages > 0 && ui.zoom.wide > 0 && (ui.view.image || ui.zoom.percent);
}

/* Pixels per point. At 100 percent an inch, or 72 points, has ui.dpi pixels. */
static double zoom_scale(void) {
    RECT box = preview_box();
    if (ui.zoom.percent) return ui.zoom.percent * ui.dpi / 7200.0;
    if (ui.zoom.wide <= 0) return 0;
    return min((box.right - box.left) / ui.zoom.wide, (box.bottom - box.top) / ui.zoom.high);
}

static int zoom_shown(void) {
    double percent = zoom_scale() * 7200 / ui.dpi + 0.5;
    return (int)max(min(percent, 9999.0), 1.0);
}

/* The nearest step in that direction, or 0 at the limit. */
static int zoom_next(int direction) {
    int now = zoom_shown(), below = 0;
    size_t i;
    for (i = 0; i < sizeof zoom_steps / sizeof zoom_steps[0]; i++) {
        if (zoom_steps[i] < now) below = zoom_steps[i];
        if (zoom_steps[i] > now && direction > 0) return zoom_steps[i];
    }
    return direction < 0 ? below : 0;
}

/* The whole page in pixels. */
static SIZE zoom_size(void) {
    double scale = zoom_scale();
    double w = min(ui.zoom.wide * scale + 0.5, (double)ZOOM_SIDE_MAX);
    double h = min(ui.zoom.high * scale + 0.5, (double)ZOOM_SIDE_MAX);
    return (SIZE){(int)max(w, 1.0), (int)max(h, 1.0)};
}

/* A negative offset centers a page that is smaller than its pane. */
static int zoom_offset(double points, int page, int pane) {
    double pixels = points * zoom_scale() + 0.5;
    if (page <= pane) return -((pane - page) / 2);
    return (int)max(min(pixels, (double)(page - pane)), 0.0);
}

/* The page in window coordinates. Most of it can lie outside the pane. */
static RECT zoom_page_rect(void) {
    RECT box = preview_box();
    SIZE page = zoom_size();
    int x = box.left - zoom_offset(ui.zoom.left, page.cx, box.right - box.left);
    int y = box.top - zoom_offset(ui.zoom.top, page.cy, box.bottom - box.top);
    return (RECT){x, y, x + page.cx, y + page.cy};
}

/* The visible part in page pixels, with a margin of one nth of the pane on each side. */
static RECT zoom_part(int n) {
    RECT box = preview_box(), page = zoom_page_rect(), part;
    InflateRect(&box, (box.right - box.left) / n, (box.bottom - box.top) / n);
    IntersectRect(&part, &box, &page);
    OffsetRect(&part, -page.left, -page.top);
    return part;
}

/* The bars that the page needs. A bar takes room, which can make the other one necessary. */
static int zoom_bars_needed(void) {
    SIZE page = zoom_size();
    RECT keep = ui.preview, box;
    int bars = 0, i;
    for (i = 0; ui.zoom.percent && ui.zoom.wide > 0 && i < 2; i++) {
        ui.preview = ui.zoom.area;
        if (bars & BAR_DOWN) ui.preview.right -= GetSystemMetrics(SM_CXVSCROLL) + ui_px(4);
        if (bars & BAR_ACROSS) ui.preview.bottom -= GetSystemMetrics(SM_CYHSCROLL) + ui_px(4);
        ui.preview = compare_pane(ui.preview);
        box = preview_box();
        if (page.cx > box.right - box.left) bars |= BAR_ACROSS;
        if (page.cy > box.bottom - box.top) bars |= BAR_DOWN;
    }
    ui.preview = keep;
    return bars;
}

/* A hidden bar must not keep the focus. */
static void zoom_show_bar(int id, int on) {
    HWND bar = ui_item(id);
    if (!on && GetFocus() == bar) SetFocus(ui_item(ID_STRIP));
    ui_enable(id, on);
    ShowWindow(bar, on ? SW_SHOWNA : SW_HIDE);
}

static void zoom_show_bars(void) {
    zoom_show_bar(ID_DOWN, ui.zoom.bars & BAR_DOWN);
    zoom_show_bar(ID_ACROSS, ui.zoom.bars & BAR_ACROSS);
}

/* Takes the room for the bars out of the preview area, before a comparison splits it. */
static void zoom_layout(void) {
    int across = GetSystemMetrics(SM_CYHSCROLL), down = GetSystemMetrics(SM_CXVSCROLL);
    int gap = ui_px(4);
    RECT *r = &ui.preview;
    ui.zoom.area = *r;
    ui.zoom.bars = zoom_bars_needed();
    if (ui.zoom.bars & BAR_DOWN) r->right -= down + gap;
    if (ui.zoom.bars & BAR_ACROSS) r->bottom -= across + gap;
    ui_place(ID_DOWN, r->right + gap, r->top, down, r->bottom - r->top);
    ui_place(ID_ACROSS, r->left, r->bottom + gap, r->right - r->left, across);
    /* A reload can end a comparison and start it again. The focused bar waits for zoom_measure. */
    if (!ui.view.stale) zoom_show_bars();
}

static void zoom_redraw(void) {
    InvalidateRect(ui.window, &ui.preview, FALSE);
    if (compare.mode) InvalidateRect(ui_item(ID_AFTER), NULL, FALSE);
}

static void zoom_set_bar(int id, int page, int pane, int at) {
    SCROLLINFO info = {.cbSize = sizeof info, .fMask = SIF_RANGE | SIF_PAGE | SIF_POS,
        .nMax = page - 1, .nPage = (UINT)max(pane, 0), .nPos = max(at, 0)};
    SetScrollInfo(ui_item(id), SB_CTL, &info, TRUE);
}

/* Puts this point of the page, in points, at the top left of the pane, as far as the page
   reaches. The timer comes after waiting input and painting, so a fast series of moves shows
   the old image in its new place and renders only when there is time. */
static void zoom_move(double left, double top) {
    UiZoom *z = &ui.zoom;
    RECT box = preview_box();
    SIZE page = zoom_size();
    int w = box.right - box.left, h = box.bottom - box.top;
    double most_left = z->wide - w / zoom_scale(), most_top = z->high - h / zoom_scale();
    if (!z->percent || z->wide <= 0) {
        z->left = z->top = 0;
        return;
    }
    z->left = max(min(left, most_left), 0.0);
    z->top = max(min(top, most_top), 0.0);
    zoom_set_bar(ID_ACROSS, page.cx, w, zoom_offset(z->left, page.cx, w));
    zoom_set_bar(ID_DOWN, page.cy, h, zoom_offset(z->top, page.cy, h));
    zoom_redraw();
    /* Setting a running timer again would hold it up for as long as the page is dragged. */
    if (!z->waiting) z->waiting = SetTimer(ui.window, ZOOM_TIMER, USER_TIMER_MINIMUM, NULL) != 0;
}

/* Whether the page that is about to be shown is the one on screen. Undo and redo can put
   another page at the same place, so they count as a new page. */
static int zoom_same_page(int page) {
    int kind = ui.current ? ui.current->kind : 0;
    if (kind == EVENT_UNDO || kind == EVENT_REDO) return 0;
    if (kind == EVENT_MOVE) return ui.current->a == (uint64_t)ui.view.page;
    return page == ui.view.page && ui.pages == ui.zoom.pages;
}

/* Reads the size of the page that is about to be shown. Another page starts at its top.
   A reloaded page and a page that only moved in the order keep their position. */
static void zoom_measure(int page) {
    const UiPreview *v = &ui.view;
    UiZoom *z = &ui.zoom;
    int same = zoom_same_page(page);
    z->pages = ui.pages;
    if (!ui.pages) z->percent = 0;
    if (page < 0 || !v->pdf || !bp_page_size(v->pdf, v->len, (uint64_t)page, &z->wide, &z->high))
        z->wide = z->high = 0;
    if (!same) z->left = z->top = 0;
    if (zoom_bars_needed() != z->bars) ui_layout();
    zoom_show_bars();
    zoom_move(z->left, z->top);
}

/* The part of ui.view, taken from this document. */
static HBITMAP zoom_image(const uint8_t *pdf, size_t n) {
    SIZE page = zoom_size();
    return bp_render_part(pdf, n, (uint64_t)ui.view.page, page.cx, page.cy, &ui.view.part);
}

/* Renders the visible part with a margin, so the image size depends on the window and not
   on the zoom. Nothing happens while the image still reaches past the visible part. */
static void zoom_render(void) {
    UiPreview *v = &ui.view;
    int page = ui.pages ? ui.selected : -1, n = 4;
    double scale = zoom_scale();
    RECT part, need, joined;
    KillTimer(ui.window, ZOOM_TIMER);
    ui.zoom.waiting = 0;
    if (!ui.zoom.percent) return;
    /* A pane on a very large screen leaves less room for the margin. */
    for (part = zoom_part(n); n < 1 << 16 && (int64_t)(part.right - part.left) *
            (part.bottom - part.top) > BP_MAX_PIXELS; part = zoom_part(n)) n *= 2;
    need = zoom_part(2 * n);
    UnionRect(&joined, &v->part, &need);
    if (!v->stale && v->page == page && v->scale == scale && EqualRect(&joined, &v->part)) return;
    preview_drop_image();
    v->page = page;
    v->w = v->h = 0; /* The next Fit always renders. */
    v->scale = scale;
    v->part = part;
    v->stale = 0;
    if (v->pdf && page >= 0 && ui.zoom.wide > 0) v->image = zoom_image(v->pdf, v->len);
    ui_sync_text();
    zoom_redraw();
}

/* Brings the zoom text and buttons in line with the state. Disabling a button takes its
   focus away, so that goes to the control that moves the page. */
static void zoom_sync(void) {
    WCHAR text[16] = L"", shown[16];
    HWND focus = GetFocus();
    int on = zoom_ready();
    if (on) wsprintfW(text, L"%d%%", zoom_shown());
    GetWindowTextW(ui_item(ID_ZOOM), shown, 16);
    if (wcscmp(text, shown) != 0) SetWindowTextW(ui_item(ID_ZOOM), text);
    ui_enable(ID_ZOOM_OUT, on && zoom_next(-1));
    ui_enable(ID_ZOOM_IN, on && zoom_next(1));
    ui_enable(ID_FIT, on);
    if (focus && !IsWindowEnabled(focus)) SetFocus(ui_item(ui.zoom.bars & BAR_DOWN ? ID_DOWN
        : ui.zoom.bars ? ID_ACROSS : ID_STRIP));
}

/* A window position inside the pane it belongs to. NULL stands for the middle. */
static POINT zoom_inside(const POINT *at) {
    RECT box = preview_box(), after;
    int w = box.right - box.left, h = box.bottom - box.top;
    POINT p = {w / 2, h / 2};
    if (!at) return p;
    p = (POINT){at->x - box.left, at->y - box.top};
    GetWindowRect(ui_item(ID_AFTER), &after);
    MapWindowPoints(NULL, ui.window, (POINT *)&after, 2);
    if (compare.mode && at->x >= after.left) p.x -= after.left - ui.preview.left;
    return (POINT){max(min(p.x, w), 0), max(min(p.y, h), 0)};
}

/* The page stays in place under the pointer, or in the middle without one. 0 is Fit. */
static void zoom_set(int percent, const POINT *at) {
    RECT box = preview_box(), page = zoom_page_rect();
    POINT p = zoom_inside(at);
    double left, top;
    if (!zoom_ready() || percent == ui.zoom.percent) return;
    left = (box.left + p.x - page.left) / zoom_scale();
    top = (box.top + p.y - page.top) / zoom_scale();
    ui.zoom.percent = percent;
    if (zoom_bars_needed() != ui.zoom.bars) ui_layout();
    p = zoom_inside(at);
    zoom_move(left - p.x / zoom_scale(), top - p.y / zoom_scale());
    if (!percent) {
        /* Fit renders rarely, so it needs no open page and gives the memory back. */
        bp_render_forget(ui.view.pdf);
        bp_render_forget(compare.pdf);
        zoom_redraw();
        preview_render();
    }
    zoom_sync();
}

static void zoom_step(int direction, const POINT *at) {
    int percent = zoom_ready() ? zoom_next(direction) : 0;
    if (percent) zoom_set(percent, at);
}

/* Input that waited during an import or a save was not meant for the page that is shown now,
   so the scroll bars, the wheel and dragging do nothing while batch is set. */
static void zoom_scroll(int bar, int code) {
    SCROLLINFO info = {.cbSize = sizeof info, .fMask = SIF_ALL};
    int to, line = ui_px(ZOOM_LINE), view;
    if (ui.batch || !ui.zoom.bars ||
            !GetScrollInfo(ui_item(bar == SB_HORZ ? ID_ACROSS : ID_DOWN), SB_CTL, &info)) return;
    to = info.nPos;
    view = max((int)info.nPage - line, line); /* A line of the last view stays in sight. */
    switch (code) {
    case SB_LINEUP: to -= line; break;
    case SB_LINEDOWN: to += line; break;
    case SB_PAGEUP: to -= view; break;
    case SB_PAGEDOWN: to += view; break;
    case SB_THUMBTRACK:
    case SB_THUMBPOSITION: to = info.nTrackPos; break;
    case SB_TOP: to = 0; break;
    case SB_BOTTOM: to = info.nMax; break;
    default: return;
    }
    if (bar == SB_HORZ) zoom_move(to / zoom_scale(), ui.zoom.top);
    else zoom_move(ui.zoom.left, to / zoom_scale());
}

/* Either bar moves the page both ways, so the keyboard needs only one of them. */
static LRESULT CALLBACK zoom_bar_proc(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    static const struct {
        WPARAM key;
        int bar, code;
    } keys[] = {
        {VK_LEFT, SB_HORZ, SB_LINEUP}, {VK_RIGHT, SB_HORZ, SB_LINEDOWN},
        {VK_UP, SB_VERT, SB_LINEUP}, {VK_DOWN, SB_VERT, SB_LINEDOWN},
        {VK_PRIOR, SB_VERT, SB_PAGEUP}, {VK_NEXT, SB_VERT, SB_PAGEDOWN},
        {VK_HOME, SB_VERT, SB_TOP}, {VK_END, SB_VERT, SB_BOTTOM},
    };
    size_t i;
    if (m == WM_GETDLGCODE) return DLGC_WANTARROWS;
    if (m == WM_SETFOCUS || m == WM_KILLFOCUS) zoom_redraw(); /* The panel shows the focus. */
    for (i = 0; m == WM_KEYDOWN && i < sizeof keys / sizeof keys[0]; i++) {
        if (keys[i].key != wp) continue;
        zoom_scroll(keys[i].bar, keys[i].code);
        return 0;
    }
    return CallWindowProcW(zoom_bar_base, w, m, wp, lp);
}

static void zoom_attach(void) {
    zoom_bar_base = (WNDPROC)SetWindowLongPtrW(ui_item(ID_ACROSS), GWLP_WNDPROC,
        (LONG_PTR)zoom_bar_proc);
    SetWindowLongPtrW(ui_item(ID_DOWN), GWLP_WNDPROC, (LONG_PTR)zoom_bar_proc);
}

/* Ctrl zooms and Shift moves sideways. Returns 0 when the preview has no use for it. */
static int zoom_wheel(UINT m, WPARAM wp, LPARAM lp) {
    UiZoom *z = &ui.zoom;
    POINT at = {(short)LOWORD(lp), (short)HIWORD(lp)};
    int delta = (short)HIWORD(wp);
    double by;
    ScreenToClient(ui.window, &at);
    if (!zoom_ready() || !PtInRect(&z->area, at)) return 0;
    if (ui.batch) return 1;
    if (m == WM_MOUSEWHEEL && (wp & MK_CONTROL)) {
        /* Small movements, such as a pinch on a touchpad, add up to a full step. */
        for (z->wheel += delta; abs(z->wheel) >= WHEEL_DELTA; z->wheel -= delta) {
            delta = z->wheel > 0 ? WHEEL_DELTA : -WHEEL_DELTA;
            zoom_step(delta > 0 ? 1 : -1, &at);
        }
        z->last = at; /* A drag goes on from here. */
        return 1;
    }
    if (!z->bars) return 0;
    by = (double)delta / WHEEL_DELTA * ui_px(ZOOM_LINE) / zoom_scale();
    if (m == WM_MOUSEHWHEEL) zoom_move(z->left + by, z->top);
    else if (wp & MK_SHIFT) zoom_move(z->left - by, z->top);
    else zoom_move(z->left, z->top - by);
    return 1;
}

/* Windows loses the release when the screen locks during a drag. A release that still waits
   in the queue is not lost. */
static int zoom_release_lost(WPARAM wp) {
    int button = GetSystemMetrics(SM_SWAPBUTTON) ? VK_RBUTTON : VK_LBUTTON;
    MSG m;
    return !(wp & MK_LBUTTON) && GetAsyncKeyState(button) >= 0 &&
        !PeekMessageW(&m, NULL, WM_LBUTTONUP, WM_LBUTTONUP, PM_NOREMOVE);
}

/* The After pane passes its mouse input on to the window, so dragging works in both panes.
   It also starts on a page that fits, because the wheel can enlarge that page while the
   button is down. */
static int zoom_drag(UINT m, WPARAM wp, POINT at) {
    UiZoom *z = &ui.zoom;
    if (m == WM_LBUTTONDOWN && !ui.batch && zoom_ready() && PtInRect(&z->area, at)) {
        z->dragging = 1;
        z->last = at;
        SetCapture(ui.window);
        return 1;
    }
    if (!z->dragging) return 0;
    if (m == WM_MOUSEMOVE && zoom_release_lost(wp)) m = WM_CAPTURECHANGED;
    if (m != WM_CAPTURECHANGED && !ui.batch && z->bars)
        zoom_move(z->left - (at.x - z->last.x) / zoom_scale(), z->top - (at.y - z->last.y) / zoom_scale());
    z->last = at;
    if (m == WM_MOUSEMOVE) return 1;
    z->dragging = 0; /* Cleared first, because ReleaseCapture calls this again. */
    if (GetCapture() == ui.window) ReleaseCapture();
    return 1;
}

/* Returns 1 for a message that needs no other handling. */
static int zoom_message(UINT m, WPARAM wp, LPARAM lp) {
    POINT at = {(short)LOWORD(lp), (short)HIWORD(lp)};
    switch (m) {
    case WM_MOUSEWHEEL:
    case WM_MOUSEHWHEEL: return zoom_wheel(m, wp, lp);
    case WM_LBUTTONDOWN:
    case WM_LBUTTONUP:
    case WM_MOUSEMOVE:
    case WM_CAPTURECHANGED: return zoom_drag(m, wp, at);
    case WM_HSCROLL:
    case WM_VSCROLL: zoom_scroll(m == WM_HSCROLL ? SB_HORZ : SB_VERT, LOWORD(wp)); return 1;
    case WM_TIMER:
        if (wp != ZOOM_TIMER) return 0;
        zoom_render();
        return 1;
    case WM_SETCURSOR:
        GetCursorPos(&at);
        ScreenToClient(ui.window, &at);
        if ((HWND)wp != ui.window || LOWORD(lp) != HTCLIENT || !ui.zoom.bars ||
                !PtInRect(&ui.zoom.area, at)) return 0;
        SetCursor(LoadCursorW(NULL, (LPCWSTR)IDC_SIZEALL));
        return 1;
    }
    return 0;
}

#endif
