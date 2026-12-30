/* Theme colours, fonts and shared drawing. Included only by windows_view.h. */
#ifndef BP_WINDOWS_THEME_H
#define BP_WINDOWS_THEME_H

static void ui_theme_free(void) {
    UiTheme *t = &ui.theme;
    if (t->bg_brush) DeleteObject(t->bg_brush);
    if (t->surface_brush) DeleteObject(t->surface_brush);
    if (t->font) DeleteObject(t->font);
    if (t->title_font) DeleteObject(t->title_font);
    ZeroMemory(t, sizeof *t);
}

static HFONT ui_font(int size, int weight) {
    return CreateFontW(-ui_px(size), 0, 0, 0, weight, FALSE, FALSE, FALSE, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
}

/* High contrast keeps the colours chosen in Windows. */
static void ui_theme_load(void) {
    HIGHCONTRASTW hc = {0};
    UiTheme *t = &ui.theme;
    ui_theme_free();
    hc.cbSize = sizeof hc;
    SystemParametersInfoW(SPI_GETHIGHCONTRAST, sizeof hc, &hc, 0);
    t->contrast = (hc.dwFlags & HCF_HIGHCONTRASTON) != 0;
    if (t->contrast) {
        t->bg = t->surface = t->tint = GetSysColor(COLOR_WINDOW);
        t->border = t->text = GetSysColor(COLOR_WINDOWTEXT);
        t->disabled = GetSysColor(COLOR_GRAYTEXT);
        t->accent = t->accent_down = t->focus = GetSysColor(COLOR_HIGHLIGHT);
        t->on_accent = GetSysColor(COLOR_HIGHLIGHTTEXT);
    } else {
        t->bg = BP_BASE_RGB;
        t->surface = BP_SURFACE_RGB;
        t->border = BP_BORDER_RGB;
        t->text = BP_TEXT_RGB;
        t->disabled = BP_DISABLED_RGB;
        t->accent = BP_ACCENT_RGB;
        t->focus = BP_FOCUS_RGB;
        t->on_accent = BP_ACTION_RGB;
        /* Pressed and selected shades have no shared token. */
        t->accent_down = RGB(16, 68, 128);
        t->tint = RGB(227, 236, 251);
    }
    t->bg_brush = CreateSolidBrush(t->bg);
    t->surface_brush = CreateSolidBrush(t->surface);
    t->font = ui_font(14, FW_NORMAL);
    t->title_font = ui_font(20, FW_SEMIBOLD);
}

typedef struct {
    COLORREF fill, edge, ink;
} UiButtonColors;

/* Colours of an enabled button. High contrast has no pressed shades, so a pressed button
   uses the highlight pair instead, and a primary button, which already does, swaps it. */
static UiButtonColors ui_button_colors(int primary, int down) {
    const UiTheme *t = &ui.theme;
    UiButtonColors c = {t->surface, t->border, t->text};
    if (primary) c = (UiButtonColors){t->accent, t->accent, t->on_accent};
    if (!down) return c;
    if (t->contrast) {
        c.fill = primary ? t->on_accent : t->accent;
        c.ink = primary ? t->accent : t->on_accent;
    } else if (primary) {
        c.fill = c.edge = t->accent_down;
    } else {
        c.fill = t->tint;
    }
    return c;
}

static void ui_round(HDC dc, const RECT *r, COLORREF fill, COLORREF edge, int thickness) {
    HPEN pen = CreatePen(PS_INSIDEFRAME, thickness, edge);
    HBRUSH brush = CreateSolidBrush(fill);
    HGDIOBJ old_pen = SelectObject(dc, pen), old_brush = SelectObject(dc, brush);
    int corner = ui_px(2 * BP_RADIUS); /* RoundRect takes the diameter. */
    RoundRect(dc, r->left, r->top, r->right, r->bottom, corner, corner);
    SelectObject(dc, old_pen);
    SelectObject(dc, old_brush);
    DeleteObject(pen);
    DeleteObject(brush);
}

static void ui_caption(HDC dc, const WCHAR *text, RECT r, COLORREF color) {
    HGDIOBJ old = SelectObject(dc, ui.theme.font);
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, color);
    DrawTextW(dc, text, -1, &r, DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX);
    SelectObject(dc, old);
}

#endif
