/* Test pages, input and measurement for windows_zoom.c. Included only there, after windows.c.
   Every page is a grid. The red and green of a cell are its column and row, and the blue is
   the mark of the page. One picture therefore shows which page a pane holds, how large it is
   and which part of it is visible, without asking the program. */
#ifndef BP_WINDOWS_ZOOM_VIEW_H
#define BP_WINDOWS_ZOOM_VIEW_H

enum { FIRST_COLOR = 60, PDF_ROOM = 4 << 20, MAX_PAGES = 4, QUIET_MS = 25 };

typedef struct {
    int w, h, cell, mark; /* Points, and the blue of every cell. */
} TestPage;

typedef struct {
    uint8_t *bytes;
    size_t len;
} TestPdf;

/* What one pane shows. The page position across, down (in points) was seen at the window
   pixel x, y. seen is the visible part of the page and box the room for it. */
typedef struct {
    RECT seen, box;
    double scale, scale_y, x, y, across, down;
    int first_column, last_column; /* The cells at the left and right end of seen. */
} Shown;

static int checks, failures, test_dpi = 96;

__attribute__((format(printf, 3, 4)))
static int check(int ok, const char *name, const char *what, ...) {
    va_list values;
    checks++;
    if (ok) return 1;
    failures++;
    fprintf(stderr, "FAIL %s at %d DPI: ", name, test_dpi);
    va_start(values, what);
    vfprintf(stderr, what, values);
    va_end(values);
    fputc('\n', stderr);
    return 0;
}

static size_t add_page(char *out, const TestPage *p) {
    size_t n = 0;
    int col, row;
    /* Each cell also covers its right and lower neighbours, which are drawn later. This
       leaves no light seams between cells. */
    for (row = 0; row * p->cell < p->h; row++)
        for (col = 0; col * p->cell < p->w; col++)
            n += (size_t)sprintf(out + n, "%.4f %.4f %.4f rg %d %d %d %d re f\n",
                (FIRST_COLOR + col) / 255.0, (FIRST_COLOR + row) / 255.0, p->mark / 255.0,
                col * p->cell, p->h - (row + 2) * p->cell, 2 * p->cell, 2 * p->cell);
    return n;
}

/* The caller frees bytes. */
static TestPdf make_pdf(const TestPage *pages, int count) {
    size_t at[3 + 2 * MAX_PAGES], n = 0, start, length;
    char *out = malloc(PDF_ROOM), *content = malloc(PDF_ROOM);
    int i, objects = 3 + 2 * count;
    if (!out || !content) exit(3);
    n += (size_t)sprintf(out, "%%PDF-1.4\n");
    at[1] = n;
    n += (size_t)sprintf(out + n, "1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n");
    at[2] = n;
    n += (size_t)sprintf(out + n, "2 0 obj<</Type/Pages/Count %d/Kids[", count);
    for (i = 0; i < count; i++) n += (size_t)sprintf(out + n, "%d 0 R ", 3 + 2 * i);
    n += (size_t)sprintf(out + n, "]>>endobj\n");
    for (i = 0; i < count; i++) {
        at[3 + 2 * i] = n;
        n += (size_t)sprintf(out + n, "%d 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 %d %d]"
            "/Resources<<>>/Contents %d 0 R>>endobj\n", 3 + 2 * i, pages[i].w, pages[i].h, 4 + 2 * i);
        length = add_page(content, &pages[i]);
        at[4 + 2 * i] = n;
        n += (size_t)sprintf(out + n, "%d 0 obj<</Length %llu>>stream\n", 4 + 2 * i,
            (unsigned long long)length);
        memcpy(out + n, content, length);
        n += length;
        n += (size_t)sprintf(out + n, "\nendstream endobj\n");
    }
    start = n;
    n += (size_t)sprintf(out + n, "xref\n0 %d\n0000000000 65535 f \n", objects);
    for (i = 1; i < objects; i++)
        n += (size_t)sprintf(out + n, "%010llu 00000 n \n", (unsigned long long)at[i]);
    n += (size_t)sprintf(out + n, "trailer<</Size %d/Root 1 0 R>>\nstartxref\n%llu\n%%%%EOF\n",
        objects, (unsigned long long)start);
    free(content);
    return (TestPdf){(uint8_t *)out, n};
}

/* Handles messages until a timer of its own has run and nothing is left. A shorter timer that
   the program started before has then run too, however slow the computer is. */
static void settle(void) {
    UINT_PTR timer = SetTimer(NULL, 0, QUIET_MS, NULL);
    int done = 0;
    MSG m;
    while (!done || PeekMessageW(&m, NULL, 0, 0, PM_NOREMOVE)) {
        if (GetMessageW(&m, NULL, 0, 0) <= 0) break;
        if (m.message == WM_TIMER && !m.hwnd && m.wParam == timer) {
            done = 1;
            KillTimer(NULL, timer);
        } else {
            ui_dispatch(&m);
        }
    }
}

static int has_style(HWND w, LONG_PTR style) { return (GetWindowLongPtrW(w, GWL_STYLE) & style) != 0; }

static RECT place_of(HWND w) {
    RECT r;
    GetWindowRect(w, &r);
    MapWindowPoints(NULL, ui.window, (POINT *)&r, 2);
    return r;
}

static HWND button(const WCHAR *name) { return FindWindowExW(ui.window, NULL, L"BUTTON", name); }

/* The label that shows the zoom, such as 75%. */
static HWND zoom_label(void) {
    WCHAR text[64];
    HWND w = NULL;
    while ((w = FindWindowExW(ui.window, w, L"STATIC", NULL)) != NULL) {
        int n = GetWindowTextW(w, text, 64);
        if (n > 1 && text[0] >= L'0' && text[0] <= L'9' && text[n - 1] == L'%') return w;
    }
    return NULL;
}

static int zoom_text(void) {
    WCHAR text[64] = L"";
    HWND w = zoom_label();
    if (w) GetWindowTextW(w, text, 64);
    return w ? _wtoi(text) : -1;
}

/* A scroll bar that is shown in the window, or NULL. */
static HWND scroll_bar(int vertical) {
    HWND w = NULL;
    while ((w = FindWindowExW(ui.window, w, L"SCROLLBAR", NULL)) != NULL)
        if (has_style(w, WS_VISIBLE) && has_style(w, SBS_VERT) == vertical) return w;
    return NULL;
}

/* Sets the modifier keys as this thread sees them. */
static void hold(int control, int shift) {
    BYTE keys[256] = {0};
    if (control) keys[VK_CONTROL] = keys[VK_LCONTROL] = 0x80;
    if (shift) keys[VK_SHIFT] = keys[VK_LSHIFT] = 0x80;
    SetKeyboardState(keys);
}

static void press(WPARAM key, int control, int shift) {
    MSG m = {.hwnd = GetFocus(), .message = WM_KEYDOWN, .wParam = key};
    m.lParam = (LPARAM)((MapVirtualKeyW((UINT)key, MAPVK_VK_TO_VSC) << 16) | 1);
    if (key >= VK_PRIOR && key <= VK_DOWN) m.lParam |= (LPARAM)KF_EXTENDED << 16;
    hold(control, shift);
    ui_dispatch(&m);
    settle();
    hold(0, 0);
}

/* A disabled button ignores the mouse. */
static void click(const WCHAR *name) {
    HWND w = button(name);
    if (w && IsWindowEnabled(w))
        SendMessageW(ui.window, WM_COMMAND, MAKEWPARAM(GetDlgCtrlID(w), BN_CLICKED), (LPARAM)w);
    settle();
}

/* The window that gets the mouse at this place, chosen as Windows does. */
static HWND window_at(POINT at) {
    POINT screen = at;
    HWND w;
    ClientToScreen(ui.window, &screen);
    for (w = GetWindow(ui.window, GW_CHILD); w; w = GetWindow(w, GW_HWNDNEXT)) {
        RECT r = place_of(w);
        if (has_style(w, WS_VISIBLE) && PtInRect(&r, at) && SendMessageW(w, WM_NCHITTEST, 0,
                MAKELPARAM(screen.x, screen.y)) != HTTRANSPARENT) return w;
    }
    return ui.window;
}

/* Turns the wheel over this place. keys is MK_CONTROL, MK_SHIFT or 0. */
static void wheel_to(HWND to, POINT at, int delta, int keys) {
    MSG m = {.hwnd = to, .message = WM_MOUSEWHEEL, .wParam = MAKEWPARAM(keys, delta)};
    ClientToScreen(ui.window, &at);
    m.lParam = MAKELPARAM(at.x, at.y);
    hold(keys & MK_CONTROL, keys & MK_SHIFT);
    ui_dispatch(&m);
    hold(0, 0);
}

static void wheel(POINT at, int delta, int keys) {
    wheel_to(window_at(at), at, delta, keys);
    settle();
}

static void mouse(UINT message, POINT at, int down) {
    HWND to = GetCapture() ? GetCapture() : window_at(at);
    MapWindowPoints(ui.window, to, &at, 1);
    SendMessageW(to, message, down ? MK_LBUTTON : 0, MAKELPARAM(at.x, at.y));
}

static void drag(POINT from, POINT to) {
    mouse(WM_LBUTTONDOWN, from, 1);
    mouse(WM_MOUSEMOVE, (POINT){(from.x + to.x) / 2, (from.y + to.y) / 2}, 1);
    mouse(WM_MOUSEMOVE, to, 1);
    mouse(WM_LBUTTONUP, to, 0);
    settle();
}

typedef struct {
    HDC dc;
    HBITMAP image;
    HGDIOBJ old;
    uint32_t *pixels;
    int w, h;
} Picture;

static Picture new_picture(int w, int h) {
    BITMAPINFO info = {.bmiHeader = {.biSize = sizeof(BITMAPINFOHEADER), .biWidth = w,
        .biHeight = -h, .biPlanes = 1, .biBitCount = 32}};
    Picture p = {.w = w, .h = h};
    void *pixels = NULL;
    p.dc = CreateCompatibleDC(NULL);
    p.image = CreateDIBSection(NULL, &info, DIB_RGB_COLORS, &pixels, NULL, 0);
    if (!p.dc || !p.image) exit(3);
    p.pixels = pixels;
    p.old = SelectObject(p.dc, p.image);
    return p;
}

static void free_picture(Picture *p) {
    SelectObject(p->dc, p->old);
    DeleteObject(p->image);
    DeleteDC(p->dc);
}

/* Asks for an owner-drawn control as Windows does. */
static void draw_item(HWND w, HDC dc, UINT state) {
    DRAWITEMSTRUCT d = {.CtlType = ODT_BUTTON, .CtlID = (UINT)GetDlgCtrlID(w), .itemState = state,
        .itemAction = ODA_DRAWENTIRE, .hwndItem = w, .hDC = dc};
    if (d.CtlID == ID_AFTER) d.CtlType = ODT_STATIC;
    GetClientRect(w, &d.rcItem);
    SendMessageW(ui.window, WM_DRAWITEM, d.CtlID, (LPARAM)&d);
}

/* Reads the cell numbers along one line. Gives the scale and the page position point at the
   pixel at. */
static int read_line(const uint32_t *first, int step, int count, int shift, int cell,
        double *scale, double *at, double *point) {
    int i, from = 0, to = 0, low = 0, high = 0, last = -1;
    for (i = 0; i < count; i++) {
        int now = (int)(first[i * step] >> shift & 255) - FIRST_COLOR;
        if (last >= 0 && now > last) {
            if (!high) from = i, low = now;
            to = i;
            high = now;
        }
        last = max(last, now);
    }
    if (high <= low) return 0;
    *scale = (double)(to - from) / ((high - low) * cell);
    *at = from;
    *point = (double)low * cell;
    return 1;
}

static int in_cell(uint32_t color, const TestPage *page) {
    int red = (int)(color >> 16 & 255) - FIRST_COLOR, green = (int)(color >> 8 & 255) - FIRST_COLOR;
    return (int)(color & 255) == page->mark && red >= 0 && green >= 0
        && red <= page->w / page->cell && green <= page->h / page->cell;
}

/* Looks at the Before pane, which is the whole preview without a comparison, or at After. */
static int look(int after, const TestPage *page, Shown *s) {
    HWND pane = ui_item(ID_AFTER);
    RECT client, r = after ? place_of(pane) : ui.preview, *seen = &s->seen;
    Picture p;
    int x, y, ok;
    ZeroMemory(s, sizeof *s);
    s->box = r;
    InflateRect(&s->box, -ui_px(12), -ui_px(12));
    *seen = (RECT){INT_MAX, INT_MAX, 0, 0};
    GetClientRect(ui.window, &client);
    p = new_picture(client.right, client.bottom);
    if (after) {
        SetViewportOrgEx(p.dc, r.left, r.top, NULL);
        draw_item(pane, p.dc, 0);
    } else {
        SendMessageW(ui.window, WM_PRINTCLIENT, (WPARAM)p.dc, PRF_CLIENT);
    }
    GdiFlush();
    for (y = max(r.top, 0); y < min(r.bottom, client.bottom); y++)
        for (x = max(r.left, 0); x < min(r.right, client.right); x++)
            if (in_cell(p.pixels[y * p.w + x], page))
                *seen = (RECT){min(seen->left, x), min(seen->top, y),
                    max(seen->right, x + 1), max(seen->bottom, y + 1)};
    ok = seen->right > 0;
    if (ok) {
        x = (seen->left + seen->right) / 2;
        y = (seen->top + seen->bottom) / 2;
        s->first_column = (int)(p.pixels[y * p.w + seen->left] >> 16 & 255) - FIRST_COLOR;
        s->last_column = (int)(p.pixels[y * p.w + seen->right - 1] >> 16 & 255) - FIRST_COLOR;
        ok =read_line(p.pixels + y * p.w + seen->left, 1, seen->right - seen->left, 16,
                page->cell, &s->scale, &s->x, &s->across)
            && read_line(p.pixels + seen->top * p.w + x, p.w, seen->bottom - seen->top, 8,
                page->cell, &s->scale_y, &s->y, &s->down);
    }
    s->x += seen->left;
    s->y += seen->top;
    free_picture(&p);
    return ok;
}

/* The page position, in points, that is shown at a window pixel. */
static double across_at(const Shown *s, int x) { return s->across + (x - s->x) / s->scale; }
static double down_at(const Shown *s, int y) { return s->down + (y - s->y) / s->scale_y; }

static double channel(uint32_t color, int shift) {
    double part = (color >> shift & 255) / 255.0;
    return part <= 0.04045 ? part / 12.92 : pow((part + 0.055) / 1.055, 2.4);
}

static double luminance(uint32_t c) {
    return 0.2126 * channel(c, 16) + 0.7152 * channel(c, 8) + 0.0722 * channel(c, 0);
}

/* The contrast between the text of a button or label and what is behind it. */
static double text_contrast(HWND w, UINT state) {
    WCHAR kind[16] = L"";
    int x, y, side = 1, top = ui_px(8);
    double base, now, best = 1;
    RECT r;
    Picture p;
    GetClassNameW(w, kind, 16);
    GetClientRect(w, &r);
    p = new_picture(r.right, r.bottom);
    if (lstrcmpiW(kind, L"Button") == 0) {
        side = top;
        draw_item(w, p.dc, state);
    } else {
        SendMessageW(w, WM_PRINTCLIENT, (WPARAM)p.dc, PRF_CLIENT | PRF_ERASEBKGND);
    }
    GdiFlush();
    base = luminance(p.pixels[p.h / 2 * p.w + side]);
    for (y = top; y < p.h - top; y++)
        for (x = side; x < p.w - side; x++) {
            now = luminance(p.pixels[y * p.w + x]);
            best = max(best, (max(now, base) + 0.05) / (min(now, base) + 0.05));
        }
    free_picture(&p);
    return best;
}

/* All memory in use by this process, without its program files. */
static size_t committed(void) {
    MEMORY_BASIC_INFORMATION m;
    SYSTEM_INFO system;
    uintptr_t at = 0;
    size_t total = 0;
    GetSystemInfo(&system);
    while (at <= (uintptr_t)system.lpMaximumApplicationAddress) {
        /* An incomplete walk cannot establish a memory bound. */
        if (VirtualQuery((void *)at, &m, sizeof m) != sizeof m) return 0;
        if (m.State == MEM_COMMIT && m.Type != MEM_IMAGE) total += m.RegionSize;
        at = (uintptr_t)m.BaseAddress + m.RegionSize;
    }
    return total;
}

#endif
