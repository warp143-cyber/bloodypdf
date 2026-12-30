/* Page thumbnails for the strip. Included only by windows_view.h, after ui_caption. */
#ifndef BP_WINDOWS_THUMBNAILS_H
#define BP_WINDOWS_THUMBNAILS_H

#include "windows_render.h"
#include <stdlib.h>
#include <string.h>

/* The inset, caption height and gap are logical units at 96 DPI. */
enum { THUMB_MAX = 64, THUMB_INSET = 6, THUMB_CAPTION = 20, THUMB_GAP = 4 };

/* A slot is empty while image is NULL. w and h are the box it was rendered for. */
typedef struct {
    HBITMAP image;
    int page, w, h;
} Thumbnail;

/* failed holds one bit per page that could not be rendered. halted stops rendering
   when a failure could not be recorded. Both last until the next reset. */
static struct {
    Thumbnail slots[THUMB_MAX];
    uint8_t *failed;
    size_t failed_len;
    int halted;
} thumbs;

/* Call whenever the document or DPI changes, and on close. Safe to repeat and safe
   after the window is gone. The strip repaints later, from the new document. */
static void thumbnails_reset(void) {
    HWND strip = ui.window ? ui_item(ID_STRIP) : NULL;
    int i;
    for (i = 0; i < THUMB_MAX; i++)
        if (thumbs.slots[i].image) DeleteObject(thumbs.slots[i].image);
    free(thumbs.failed);
    ZeroMemory(&thumbs, sizeof thumbs);
    /* A NULL window would repaint the whole desktop. */
    if (strip) InvalidateRect(strip, NULL, FALSE);
}

static int thumbnail_failed(int page) {
    size_t byte = (size_t)page / 8;
    return thumbs.halted ||
        (byte < thumbs.failed_len && (thumbs.failed[byte] >> (page % 8) & 1));
}

static void thumbnail_fail(int page) {
    size_t need = (size_t)page / 8 + 1;
    if (need > thumbs.failed_len) {
        uint8_t *grown = realloc(thumbs.failed, need);
        if (!grown) {
            thumbs.halted = 1;
            return;
        }
        memset(grown + thumbs.failed_len, 0, need - thumbs.failed_len);
        thumbs.failed = grown;
        thumbs.failed_len = need;
    }
    thumbs.failed[page / 8] |= (uint8_t)(1u << (page % 8));
}

/* Finds the page, else an empty slot, else the slot farthest from the page.
   Distance keeps neighbors cached even when more than THUMB_MAX cards are visible. */
static Thumbnail *thumbnail_slot(int page) {
    Thumbnail *best = &thumbs.slots[0];
    int i;
    for (i = 0; i < THUMB_MAX; i++) {
        Thumbnail *s = &thumbs.slots[i];
        if (s->image && s->page == page) return s;
        if (!best->image) continue;
        if (!s->image || abs(s->page - page) > abs(best->page - page)) best = s;
    }
    return best;
}

/* The cache owns the returned bitmap. NULL means there is no image to show. */
static HBITMAP thumbnail_get(int page, int w, int h) {
    Thumbnail *s;
    HBITMAP image;
    if (page < 0 || page >= ui.pages || w <= 0 || h <= 0) return NULL;
    s = thumbnail_slot(page);
    if (s->image && s->page == page && s->w == w && s->h == h) return s->image;
    if (ui.quit || !ui.view.pdf || thumbnail_failed(page)) return NULL;
    image = bp_render_page(ui.view.pdf, ui.view.len, (uint64_t)page, w, h);
    if (!image) {
        thumbnail_fail(page);
        return NULL;
    }
    if (s->image) DeleteObject(s->image);
    *s = (Thumbnail){.image = image, .page = page, .w = w, .h = h};
    return image;
}

/* Draws the bitmap unscaled in the middle of the box, with a thin page edge. */
static void thumbnail_blit(HDC dc, const RECT *box, HBITMAP image) {
    BITMAP b;
    RECT r;
    HDC memory;
    HGDIOBJ old;
    HBRUSH edge;
    int w, h;
    if (!GetObjectW(image, sizeof b, &b) || b.bmWidth <= 0 || b.bmHeight <= 0) return;
    memory = CreateCompatibleDC(dc);
    if (!memory) return;
    w = min((int)b.bmWidth, (int)(box->right - box->left));
    h = min((int)b.bmHeight, (int)(box->bottom - box->top));
    r.left = box->left + (box->right - box->left - w) / 2;
    r.top = box->top + (box->bottom - box->top - h) / 2;
    r.right = r.left + w;
    r.bottom = r.top + h;
    old = SelectObject(memory, image);
    BitBlt(dc, r.left, r.top, w, h, memory, 0, 0, SRCCOPY);
    SelectObject(memory, old);
    DeleteDC(memory);
    InflateRect(&r, 1, 1);
    edge = CreateSolidBrush(ui.theme.border);
    FrameRect(dc, &r, edge);
    DeleteObject(edge);
}

/* r is the inside of a card whose background and selection edge are already drawn.
   Without an image only the caption appears. */
static void thumbnail_draw(const DRAWITEMSTRUCT *d, RECT r, const WCHAR *text) {
    RECT box, caption;
    HBITMAP image;
    if (!RectVisible(d->hDC, &r)) return;
    InflateRect(&r, -ui_px(THUMB_INSET), -ui_px(THUMB_INSET));
    box = caption = r;
    caption.top = max(r.top, r.bottom - ui_px(THUMB_CAPTION));
    box.bottom = caption.top - ui_px(THUMB_GAP);
    image = thumbnail_get((int)d->itemID, box.right - box.left, box.bottom - box.top);
    if (image) thumbnail_blit(d->hDC, &box, image);
    ui_caption(d->hDC, text, caption, ui.theme.text);
}

#endif
