/* Before and after comparison. Included only by windows_view.h. */
#ifndef BP_WINDOWS_COMPARE_H
#define BP_WINDOWS_COMPARE_H

#include "windows_render.h"
#include <stdlib.h>
#include <string.h>

enum { COMPARE_OFF, COMPARE_SAME, COMPARE_PDF, COMPARE_LABEL_H = 24 };

/* COMPARE_SAME shows the original twice, so only COMPARE_PDF holds a document and
   an image. The page, box, scale and part are those of the original at the last render. */
typedef struct {
    uint8_t *pdf;
    size_t len;
    HBITMAP image;
    int mode, page, w, h, stale;
    double scale;
    RECT part;
} UiCompare;

static UiCompare compare;
static WNDPROC compare_base;

static void preview_draw(HDC dc, const RECT *area); /* Defined in windows_actions.h. */

static void compare_discard(void) {
    if (compare.image) DeleteObject(compare.image);
    bp_render_forget(compare.pdf);
    free(compare.pdf);
    ZeroMemory(&compare, sizeof compare);
}

/* The After pane owns the comparison, so closing the window releases it. */
static LRESULT CALLBACK compare_proc(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    if (m == WM_ERASEBKGND) return 1;
    if (m == WM_NCDESTROY) compare_discard();
    return CallWindowProcW(compare_base, w, m, wp, lp);
}

static void compare_attach(void) {
    compare_base = (WNDPROC)SetWindowLongPtrW(ui_item(ID_AFTER), GWLP_WNDPROC,
        (LONG_PTR)compare_proc);
}

/* The Before pane when the preview area is split into two equal panes, else the whole area. */
static RECT compare_pane(RECT all) {
    if (!compare.mode) return all;
    all.right = all.left + (all.right - all.left - ui_px(GAP)) / 2;
    all.top += ui_px(COMPARE_LABEL_H);
    return all;
}

/* Places both panes. ui.preview becomes the Before pane. */
static void compare_layout(void) {
    RECT all = ui.preview;
    int show = compare.mode ? SW_SHOWNA : SW_HIDE, label = ui_px(COMPARE_LABEL_H), w;
    ui.preview = compare_pane(all);
    w = ui.preview.right - ui.preview.left;
    if (compare.mode) {
        ui_place(ID_BEFORE_LABEL, all.left, all.top, w, label);
        ui_place(ID_AFTER_LABEL, all.right - w, all.top, w, label);
        ui_place(ID_AFTER, all.right - w, ui.preview.top, w, all.bottom - ui.preview.top);
    }
    ShowWindow(ui_item(ID_BEFORE_LABEL), show);
    ShowWindow(ui_item(ID_AFTER_LABEL), show);
    ShowWindow(ui_item(ID_AFTER), show);
    if (!compare.mode) return;
    /* Moving a window copies its old pixels, so centered content must be drawn again. */
    InvalidateRect(ui_item(ID_BEFORE_LABEL), NULL, TRUE);
    InvalidateRect(ui_item(ID_AFTER_LABEL), NULL, TRUE);
    InvalidateRect(ui_item(ID_AFTER), NULL, FALSE);
}

/* Follows the image of the original, so both panes have the same zoom and position. */
static void compare_render(void) {
    const UiPreview *v = &ui.view;
    if (!compare.mode) return;
    if (!ui.pages) {
        compare_discard();
        ui_layout();
        return;
    }
    if (!compare.stale && compare.page == v->page && compare.w == v->w && compare.h == v->h &&
            compare.scale == v->scale && EqualRect(&compare.part, &v->part)) return;
    if (compare.image) DeleteObject(compare.image);
    compare.image = NULL;
    if (compare.pdf && v->page >= 0 && v->w > 0 && v->h > 0)
        compare.image = bp_render_page(compare.pdf, compare.len, (uint64_t)v->page, v->w, v->h);
    else if (compare.pdf && v->image)
        compare.image = zoom_image(compare.pdf, compare.len);
    compare.page = v->page;
    compare.w = v->w;
    compare.h = v->h;
    compare.scale = v->scale;
    compare.part = v->part;
    compare.stale = 0;
    InvalidateRect(ui_item(ID_AFTER), NULL, FALSE);
}

/* Returns 0 when the item is not the After pane. The image goes through
   preview_draw so that both panes share one scaling and centering rule. */
static int compare_draw(const DRAWITEMSTRUCT *d) {
    HBITMAP before = ui.view.image;
    HBITMAP after = compare.mode == COMPARE_SAME ? before : compare.image;
    RECT panel = ui.preview;
    if (d->CtlID != ID_AFTER) return 0;
    ui.view.image = after;
    ui.preview = d->rcItem;
    preview_draw(d->hDC, &d->rcItem);
    ui.view.image = before;
    ui.preview = panel;
    if (!after && compare.mode && !compare.stale)
        ui_caption(d->hDC, L"The After preview could not be shown.", d->rcItem, ui.theme.text);
    return 1;
}

/* Call after bp_ui_preview and before bp_ui_update, which renders the After pane.
   Mode 0 ends the comparison, mode 1 shows the original on both sides and mode 2
   shows a copy of the given PDF as After. Every call discards the previous one. */
void bp_ui_compare(uint64_t mode, const uint8_t *pdf, size_t n) {
    int was_on = compare.mode != COMPARE_OFF;
    if (!ui.window) return;
    compare_discard();
    if (mode == COMPARE_SAME || mode == COMPARE_PDF) compare.mode = (int)mode;
    compare.stale = 1;
    if (mode == COMPARE_PDF && pdf && n) compare.pdf = malloc(n);
    if (compare.pdf) {
        memcpy(compare.pdf, pdf, n);
        compare.len = n;
    }
    if (was_on != (compare.mode != COMPARE_OFF)) ui_layout();
}

#endif
