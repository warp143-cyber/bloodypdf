/* Event queue, file windows, commands and page preview. Included only by windows.c. */
#ifndef BP_WINDOWS_ACTIONS_H
#define BP_WINDOWS_ACTIONS_H

#include "windows_view.h"
#include "windows_photo.h"
#include "windows_render.h"
#include <commdlg.h>
#include <cderr.h>
#include <stdlib.h>
#include <string.h>

enum {
    EVENT_ADD = 1, EVENT_SAVE, EVENT_MOVE, EVENT_DELETE, EVENT_DUPLICATE,
    EVENT_UNDO, EVENT_REDO, EVENT_SELECT, EVENT_TARGET, EVENT_JPEG, EVENT_PNG,
    EVENT_PHOTO, EVENT_ROTATE, EVENT_CROP
};
enum { PATH_CHARS = 1 << 18, ID_PHOTO = 140, ID_TOOLS = ID_DOWN + 1 };

#include "windows_menu.h"
#include "windows_page_crop.h"

static WCHAR path_buffer[PATH_CHARS];

/* Returns 1 when the event was queued. */
static int push_event(int32_t kind, int a, int b, const char *text, size_t len) {
    UiEvent *e;
    if (ui.batch || ui.quit) return 0;
    e = malloc(sizeof *e + len);
    if (!e) {
        ui_set_status(L"Not enough memory for this action. Close other apps and try again.");
        return 0;
    }
    *e = (UiEvent){.kind = kind, .a = (uint64_t)a, .b = (uint64_t)b, .len = len};
    if (len) memcpy(e->text, text, len);
    if (ui.tail) ui.tail->next = e;
    else ui.head = e;
    ui.tail = e;
    return 1;
}

static void push_page_event(int32_t kind, int a, int b) { push_event(kind, a, b, NULL, 0); }

/* Broken characters in a size or crop become U+FFFD so that the core still refuses it. */
static int push_page_text(int32_t kind, int page, const WCHAR *wide) {
    DWORD flags = kind == EVENT_TARGET || kind == EVENT_CROP ? 0 : WC_ERR_INVALID_CHARS;
    int n = WideCharToMultiByte(CP_UTF8, flags, wide, -1, NULL, 0, NULL, NULL);
    char *text = n > 0 ? malloc((size_t)n) : NULL;
    int queued;
    if (!text) {
        ui_set_status(L"This file name cannot be read. Rename the file and try again.");
        return 0;
    }
    WideCharToMultiByte(CP_UTF8, flags, wide, -1, text, n, NULL, NULL);
    queued = push_event(kind, page, 0, text, (size_t)n - 1);
    free(text);
    return queued;
}

static int push_text_event(int32_t kind, const WCHAR *wide) { return push_page_text(kind, 0, wide); }

/* A multiple selection is a folder followed by names, each ending in NUL. */
static void push_selection(const WCHAR *list) {
    size_t folder = wcslen(list);
    const WCHAR *name = list + folder + 1;
    int slash = folder && list[folder - 1] != L'\\';
    if (!*name) push_text_event(EVENT_ADD, list);
    for (; *name; name += wcslen(name) + 1) {
        WCHAR *path = malloc((folder + wcslen(name) + 2) * sizeof *path);
        if (!path) {
            ui_set_status(L"Not enough memory to add every file. Add fewer files at a time.");
            return;
        }
        wcscpy(path, list);
        if (slash) wcscat(path, L"\\");
        wcscat(path, name);
        push_text_event(EVENT_ADD, path);
        free(path);
    }
}

/* Sends the trimmed target field as typed. The core parses it and explains errors.
   Without always, a value the core already has is skipped. Returns 0 on failure. */
static int send_target(int always) {
    HWND field = ui_item(ID_TARGET);
    int chars = GetWindowTextLengthW(field) + 1, sent = 1;
    WCHAR *text = calloc((size_t)chars, sizeof *text), *start = text;
    size_t n;
    if (!text) {
        ui_set_status(L"Not enough memory for this action. Close other apps and try again.");
        return 0;
    }
    GetWindowTextW(field, text, chars);
    while (*start == L' ' || *start == L'\t') start++;
    n = wcslen(start);
    while (n && (start[n - 1] == L' ' || start[n - 1] == L'\t')) start[--n] = 0;
    if (always || wcscmp(start, ui.applied) != 0) {
        sent = push_text_event(EVENT_TARGET, start);
        /* A lone space never equals trimmed text, so an oversized value is sent again. */
        if (sent) wcscpy(ui.applied, n < sizeof ui.applied / sizeof *ui.applied ? start : L" ");
    }
    free(text);
    return sent;
}

static void report_dialog_error(void) {
    DWORD error = CommDlgExtendedError();
    if (error) ui_set_status(error == FNERR_BUFFERTOOSMALL
        ? L"Too many files were chosen at once. Choose fewer files and try again."
        : L"The file window could not open. Try again.");
}

static OPENFILENAMEW file_window(const WCHAR *title, const WCHAR *filter, DWORD flags) {
    OPENFILENAMEW o = {.lStructSize = sizeof o, .hwndOwner = ui.window, .lpstrFile = path_buffer,
        .nMaxFile = PATH_CHARS, .lpstrTitle = title, .lpstrFilter = filter};
    ZeroMemory(path_buffer, sizeof path_buffer);
    o.Flags = OFN_EXPLORER | OFN_HIDEREADONLY | OFN_NOCHANGEDIR | OFN_PATHMUSTEXIST | flags;
    return o;
}

static void pick_files(void) {
    OPENFILENAMEW o = file_window(L"Add files",
        L"PDF files and photos\0*.pdf;*.jpg;*.jpeg;*.png;*.heic;*.heif;*.webp\0All files\0*.*\0",
        OFN_ALLOWMULTISELECT | OFN_FILEMUSTEXIST);
    if (GetOpenFileNameW(&o)) push_selection(path_buffer);
    else report_dialog_error();
}

/* A target that was typed but not applied is sent before the save. */
static void pick_copy(void) {
    OPENFILENAMEW o = file_window(L"Save a copy", L"PDF document\0*.pdf\0All files\0*.*\0",
        OFN_NOREADONLYRETURN);
    o.lpstrDefExt = L"pdf";
    wcscpy(path_buffer, L"Document copy.pdf");
    if (!GetSaveFileNameW(&o)) report_dialog_error();
    else if (send_target(0)) push_text_event(EVENT_SAVE, path_buffer);
}

static void pick_image(int32_t kind) {
    int jpeg = kind == EVENT_JPEG;
    OPENFILENAMEW o;
    if (!ui.pages || !ui.view.pdf) return;
    o = file_window(jpeg ? L"Export page as JPEG" : L"Export page as PNG",
        jpeg ? L"JPEG image\0*.jpg;*.jpeg\0" : L"PNG image\0*.png\0",
        OFN_NOREADONLYRETURN);
    o.lpstrDefExt = jpeg ? L"jpg" : L"png";
    wsprintfW(path_buffer, L"Page %d.%s", ui.selected + 1, o.lpstrDefExt);
    if (GetSaveFileNameW(&o)) push_text_event(kind, path_buffer);
    else report_dialog_error();
}

/* Sends the complete list of photo options, which replaces the previous list. */
static void pick_photo(void) {
    WCHAR text[PHOTO_TEXT_CHARS];
    PhotoForm form = photo_applied;
    int result = photo_dialog(&form);
    if (result < 0) ui_set_status(L"The photo settings could not open. Try again.");
    if (result <= 0) return;
    photo_text(&form, text);
    if (push_text_event(EVENT_PHOTO, text)) photo_applied = form;
}

/* The crop belongs to the page that was selected when the dialog opened. */
static void pick_crop(void) {
    WCHAR text[CROP_TEXT_CHARS];
    int page = ui.selected, result = crop_dialog(text);
    if (result < 0) ui_set_status(L"The Crop page window could not open. Try again.");
    if (result > 0) push_page_text(EVENT_CROP, page, text);
}

/* Commands that need a new key press each time. */
static int runs_once(int id) {
    return id == ID_ADD || id == ID_SAVE || id == ID_PHOTO || id == ID_FILE || id == ID_DELETE ||
        id == ID_CROP;
}

/* Also cancels an open file window, then wakes the message loop. */
static void request_quit(void) {
    HWND popup = GetLastActivePopup(ui.window);
    ui.quit = 1;
    if (ui_popup) EndMenu();
    if (popup && popup != ui.window) PostMessageW(popup, WM_COMMAND, IDCANCEL, 0);
    PostMessageW(ui.window, WM_NULL, 0, 0);
}

#include "windows_zoom.h" /* Needs EVENT_MOVE. */
#include "windows_tools.h"

/* A choice from the File popup passes the same checks again, because the state can change
   while the popup is open. */
static void run_command(int id) {
    HWND control = ui_item(id);
    if (id == ID_QUIT) request_quit();
    if (id == IDCANCEL) drag_cancel();
    if (ui.batch || ui.quit || (control && !IsWindowEnabled(control))) return;
    switch (id) {
    case ID_FILE:
        id = ui_file_popup();
        if (id) run_command(id);
        break;
    case ID_ADD: pick_files(); break;
    case ID_SAVE: pick_copy(); break;
    case ID_JPEG: pick_image(EVENT_JPEG); break;
    case ID_PNG: pick_image(EVENT_PNG); break;
    case ID_PHOTO: pick_photo(); break;
    case ID_TOOLS: tools_open(); break;
    case ID_UNDO: push_page_event(EVENT_UNDO, 0, 0); break;
    case ID_REDO: push_page_event(EVENT_REDO, 0, 0); break;
    case ID_LEFT: push_page_event(EVENT_MOVE, ui.selected, ui.selected - 1); break;
    case ID_RIGHT: push_page_event(EVENT_MOVE, ui.selected, ui.selected + 1); break;
    case ID_DUPLICATE: push_page_event(EVENT_DUPLICATE, ui.selected, 0); break;
    case ID_DELETE: push_page_event(EVENT_DELETE, ui.selected, 0); break;
    /* Clockwise quarter turns. */
    case ID_ROTATE_LEFT: push_page_event(EVENT_ROTATE, ui.selected, 3); break;
    case ID_ROTATE_RIGHT: push_page_event(EVENT_ROTATE, ui.selected, 1); break;
    case ID_CROP: pick_crop(); break;
    case ID_APPLY: send_target(1); break;
    case ID_ZOOM_OUT: zoom_step(-1, NULL); break;
    case ID_ZOOM_IN: zoom_step(1, NULL); break;
    case ID_FIT: zoom_set(0, NULL); break;
    default: break;
    }
}

static RECT preview_box(void) {
    RECT box = ui.preview;
    InflateRect(&box, -ui_px(12), -ui_px(12));
    return box;
}

static void preview_drop_image(void) {
    if (ui.view.image) DeleteObject(ui.view.image);
    ui.view.image = NULL;
}

/* Keeps a private copy of the document. The page is drawn by preview_render. */
static void preview_load(const uint8_t *pdf, size_t n) {
    thumbnails_reset();
    ui.view.stale = 1; /* Set first, because ending the comparison lays out the window. */
    if (compare.mode && ui.window) bp_ui_compare(0, NULL, 0);
    bp_render_forget(ui.view.pdf);
    free(ui.view.pdf);
    ui.view.pdf = pdf && n ? malloc(n) : NULL;
    ui.view.len = ui.view.pdf ? n : 0;
    if (ui.view.pdf) memcpy(ui.view.pdf, pdf, n);
    else preview_drop_image();
}

/* Renders only when the document, page or box changed. While the window edge is
   dragged the old image is scaled instead. */
static void preview_render(void) {
    UiPreview *v = &ui.view;
    RECT box;
    SIZE size;
    int w, h, page = ui.pages ? ui.selected : -1;
    if (ui.sizing) return;
    if (v->stale || v->page != page) zoom_measure(page);
    if (ui.zoom.percent) {
        zoom_render();
        return;
    }
    box = preview_box();
    w = box.right - box.left;
    h = box.bottom - box.top;
    if (!v->stale && v->page == page && v->w == w && v->h == h) return;
    preview_drop_image();
    if (v->pdf && page >= 0 && w > 0 && h > 0)
        v->image = bp_render_page(v->pdf, v->len, (uint64_t)page, w, h);
    v->page = page;
    v->w = w;
    v->h = h;
    v->scale = zoom_scale();
    size = zoom_size();
    SetRect(&v->part, 0, 0, size.cx, size.cy);
    v->stale = 0;
    ui_sync_text();
    InvalidateRect(ui.window, &ui.preview, FALSE);
}

/* Draws the visible part of the page and returns its place, or an empty one without an image.
   Where the image does not reach, the page stays white until zoom_render has run. */
static RECT preview_draw_page(HDC dc) {
    RECT box = preview_box(), r, image, empty = {0};
    int box_w = box.right - box.left, box_h = box.bottom - box.top, w, h, saved;
    double grown = 1;
    BITMAP b;
    HDC memory;
    HGDIOBJ old;
    HBRUSH edge;
    if (!ui.view.image || box_w <= 0 || box_h <= 0) return empty;
    if (!GetObjectW(ui.view.image, sizeof b, &b) || b.bmWidth <= 0 || b.bmHeight <= 0) return empty;
    w = b.bmWidth;
    h = b.bmHeight;
    if (box_w != ui.view.w || box_h != ui.view.h) {
        w = box_w;
        h = max(MulDiv(w, b.bmHeight, b.bmWidth), 1);
        if (h > box_h) {
            h = box_h;
            w = max(MulDiv(h, b.bmWidth, b.bmHeight), 1);
        }
    }
    memory = CreateCompatibleDC(dc);
    if (!memory) return empty;
    r.left = box.left + (box_w - w) / 2;
    r.top = box.top + (box_h - h) / 2;
    r.right = r.left + w;
    r.bottom = r.top + h;
    image = r;
    if (ui.zoom.percent) {
        r = zoom_page_rect();
        grown = zoom_scale() / ui.view.scale;
        image.left = r.left + (int)(ui.view.part.left * grown + 0.5);
        image.top = r.top + (int)(ui.view.part.top * grown + 0.5);
        image.right = image.left + max((int)(b.bmWidth * grown + 0.5), 1);
        image.bottom = image.top + max((int)(b.bmHeight * grown + 0.5), 1);
    }
    saved = SaveDC(dc);
    InflateRect(&box, 1, 1); /* Room for the page edge. */
    IntersectClipRect(dc, box.left, box.top, box.right, box.bottom);
    old = SelectObject(memory, ui.view.image);
    SetStretchBltMode(dc, HALFTONE);
    SetBrushOrgEx(dc, 0, 0, NULL);
    StretchBlt(dc, image.left, image.top, image.right - image.left, image.bottom - image.top,
        memory, 0, 0, b.bmWidth, b.bmHeight, SRCCOPY);
    SelectObject(memory, old);
    DeleteDC(memory);
    ExcludeClipRect(dc, image.left, image.top, image.right, image.bottom);
    FillRect(dc, &r, (HBRUSH)GetStockObject(WHITE_BRUSH));
    InflateRect(&r, 1, 1);
    edge = CreateSolidBrush(ui.theme.border);
    FrameRect(dc, &r, edge);
    DeleteObject(edge);
    RestoreDC(dc, saved);
    IntersectRect(&empty, &r, &box);
    return empty;
}

/* Draws one pane into its area. The page comes first and is then left out, so that it does
   not flicker while it moves. The scroll bars show their focus on the panel. */
static void preview_draw(HDC dc, const RECT *area) {
    const UiTheme *t = &ui.theme;
    HWND focus = GetFocus();
    int on = focus && (focus == ui_item(ID_ACROSS) || focus == ui_item(ID_DOWN));
    int saved = SaveDC(dc);
    RECT page = preview_draw_page(dc);
    ExcludeClipRect(dc, page.left, page.top, page.right, page.bottom);
    FillRect(dc, area, t->bg_brush);
    ui_round(dc, &ui.preview, t->surface, on ? t->focus : t->border, on ? ui_px(2) : 1);
    RestoreDC(dc, saved);
}

static void ui_paint(HDC dc, const RECT *area) {
    const UiTheme *t = &ui.theme;
    int in_target = GetFocus() == ui_item(ID_TARGET), in_strip = GetFocus() == ui_item(ID_STRIP);
    preview_draw(dc, area);
    ui_round(dc, &ui.target, t->surface, in_target ? t->focus : t->border, in_target ? ui_px(2) : 1);
    ui_round(dc, &ui.strip, t->surface, in_strip ? t->focus : t->border, in_strip ? ui_px(2) : 1);
}

#endif
