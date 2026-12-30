/* Photo dialog scrolling and wheel input. Included only by windows_photo.h. */
#ifndef BP_WINDOWS_PHOTO_SCROLL_H
#define BP_WINDOWS_PHOTO_SCROLL_H

#include "windows_photo_layout.h"

/* Moves at once, without animation. */
static void photo_scroll_to(int x, int y) {
    x = max(min(x, photo_px(PHOTO_W) - photo.fields.right), 0);
    y = max(min(y, photo_px(PHOTO_FIELDS_H) - photo.fields.bottom), 0);
    if (x == photo.scroll.x && y == photo.scroll.y) return;
    photo.scroll.x = x;
    photo.scroll.y = y;
    photo_arrange();
}

static void photo_scroll(int bar, int code) {
    SCROLLINFO info = {.cbSize = sizeof info, .fMask = SIF_ALL};
    int to;
    if (!GetScrollInfo(photo.window, bar, &info)) return;
    to = info.nPos;
    switch (code) {
    case SB_LINEUP: to -= photo_px(PHOTO_ROW); break;
    case SB_LINEDOWN: to += photo_px(PHOTO_ROW); break;
    case SB_PAGEUP: to -= (int)info.nPage; break;
    case SB_PAGEDOWN: to += (int)info.nPage; break;
    case SB_THUMBTRACK:
    case SB_THUMBPOSITION: to = info.nTrackPos; break;
    case SB_TOP: to = 0; break;
    case SB_BOTTOM: to = info.nMax; break;
    default: return;
    }
    if (bar == SB_VERT) photo_scroll_to(photo.scroll.x, to);
    else photo_scroll_to(to, photo.scroll.y);
}

/* Small wheel movements add up until they make a full step. */
static void photo_wheel(int delta) {
    int steps;
    photo.wheel += delta;
    steps = photo.wheel / WHEEL_DELTA;
    photo.wheel -= steps * WHEEL_DELTA;
    photo_scroll_to(photo.scroll.x, photo.scroll.y - steps * photo_px(PHOTO_ROW));
}

/* The nearest position that shows the whole range, or its start when it is too long. */
static int photo_seen(int position, int low, int high, int page) {
    return min(max(position, high - page), low);
}

/* Shows a row with its label, and the quality warning below the last row. */
static void photo_reveal(int row, int column) {
    int left = photo_px(column * PHOTO_COLUMN), top = photo_px(row * PHOTO_ROW);
    int right = left + photo_px(PHOTO_W - PHOTO_COLUMN);
    int bottom = photo_px(row == PHOTO_ROWS - 1 ? PHOTO_FIELDS_H
        : BP_MARGIN + (row + 1) * PHOTO_ROW);
    photo_scroll_to(photo_seen(photo.scroll.x, left, right, photo.fields.right),
        photo_seen(photo.scroll.y, top, bottom, photo.fields.bottom));
}

/* Windows draws the arrow of a disabled combo box in a pale grey that is hard to see. */
static void photo_draw_arrow(HWND w) {
    COMBOBOXINFO info = {.cbSize = sizeof info};
    const RECT *r = &info.rcButton;
    HDC dc;
    HBRUSH brush;
    int half = photo_px(4), x, y, i;
    if (!GetComboBoxInfo(w, &info) || !(dc = GetDC(w))) return;
    x = (r->left + r->right) / 2;
    y = (r->top + r->bottom - half) / 2;
    InflateRect(&info.rcButton, -3, -3);
    FillRect(dc, r, GetSysColorBrush(COLOR_BTNFACE));
    brush = CreateSolidBrush(ui.theme.disabled);
    for (i = 0; i < half; i++) {
        RECT line = {x - half + i + 1, y + i, x + half - i, y + i + 1};
        FillRect(dc, &line, brush);
    }
    DeleteObject(brush);
    ReleaseDC(w, dc);
}

/* The wheel over a closed combo box scrolls the dialog and never changes the value.
   An open list keeps its own scrolling. */
static LRESULT CALLBACK photo_combo_proc(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    LRESULT result;
    if (m == WM_MOUSEWHEEL && !SendMessageW(w, CB_GETDROPPEDSTATE, 0, 0))
        return SendMessageW(photo.window, m, wp, lp);
    result = CallWindowProcW(photo.combo_base, w, m, wp, lp);
    if (m == WM_PAINT && !IsWindowEnabled(w)) photo_draw_arrow(w);
    return result;
}

#endif
