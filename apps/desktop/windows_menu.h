/* The File popup with full-height rows. Included only by windows_actions.h. */
#ifndef BP_WINDOWS_MENU_H
#define BP_WINDOWS_MENU_H

/* Same layout as MSAAMENUINFO in oleacc.h. Screen readers look for it at the start of the
   item data of an owner-drawn row. */
typedef struct {
    DWORD signature, chars;
    const WCHAR *text;
} UiMenuAccess;

/* A row without an ID is a separator. */
typedef struct {
    UiMenuAccess access;
    UINT id;
} UiMenuRow;

#define UI_MENU_ROW(id, text) {{0xAA0DF00D, sizeof(text) / sizeof(WCHAR) - 1, text}, id}
#define UI_MENU_LINE {{0, 0, NULL}, 0}

/* The index of a row is also its position in the popup. */
static const UiMenuRow ui_menu_rows[] = {
    UI_MENU_ROW(ID_ADD, L"&Add files\tCtrl+O"),
    UI_MENU_ROW(ID_SAVE, L"&Save a copy\tCtrl+S"),
    UI_MENU_LINE,
    UI_MENU_ROW(ID_PHOTO, L"P&hoto settings\x2026\tCtrl+Shift+P"),
    UI_MENU_ROW(ID_TOOLS, L"Document &Tools\x2026"),
    UI_MENU_LINE,
    UI_MENU_ROW(ID_JPEG, L"Export page as &JPEG"),
    UI_MENU_ROW(ID_PNG, L"Export page as &PNG"),
    UI_MENU_LINE,
    UI_MENU_ROW(ID_QUIT, L"&Quit\tCtrl+Q"),
};

#define UI_MENU_COUNT (sizeof ui_menu_rows / sizeof ui_menu_rows[0])

static HMENU ui_popup; /* Set only while the popup is open. */

static const UiMenuRow *ui_menu_find(UINT id) {
    size_t i;
    for (i = 0; id && i < UI_MENU_COUNT; i++)
        if (ui_menu_rows[i].id == id) return &ui_menu_rows[i];
    return NULL;
}

/* Returns the length of the caption, and the shortcut after the tab or an empty string. */
static int ui_menu_split(const UiMenuRow *row, const WCHAR **shortcut) {
    const WCHAR *tab = wcschr(row->access.text, L'\t');
    *shortcut = tab ? tab + 1 : L"";
    return tab ? (int)(tab - row->access.text) : (int)row->access.chars;
}

static int ui_menu_enabled(UINT id) {
    if (id == ID_SAVE) return IsWindowEnabled(ui_item(ID_SAVE)) != 0;
    if (id == ID_JPEG || id == ID_PNG) return ui.pages > 0 && ui.view.pdf != NULL;
    return 1;
}

/* Returns 1 when the row belongs to the File popup. */
static int ui_measure_menu(MEASUREITEMSTRUCT *m) {
    const UiMenuRow *row = m->CtlType == ODT_MENU ? ui_menu_find(m->itemID) : NULL;
    const WCHAR *shortcut;
    RECT label = {0}, keys = {0};
    int chars;
    HDC dc;
    if (!row) return 0;
    m->itemHeight = (UINT)ui_px(CONTROL_H);
    m->itemWidth = (UINT)ui_px(280); /* Used when the text cannot be measured. */
    dc = GetDC(ui.window);
    if (dc) {
        HGDIOBJ old = SelectObject(dc, ui.theme.font);
        chars = ui_menu_split(row, &shortcut);
        DrawTextW(dc, row->access.text, chars, &label, DT_CALCRECT | DT_SINGLELINE);
        if (*shortcut)
            DrawTextW(dc, shortcut, -1, &keys, DT_CALCRECT | DT_SINGLELINE | DT_NOPREFIX);
        if (old) SelectObject(dc, old);
        ReleaseDC(ui.window, dc);
        if (label.right > 0)
            m->itemWidth = (UINT)(label.right + keys.right + ui_px(4 * BP_MARGIN));
    }
    return 1;
}

/* The stock brush needs no allocation, so a row is always painted. */
static void ui_menu_fill(HDC dc, const RECT *r, COLORREF color) {
    SetDCBrushColor(dc, color);
    FillRect(dc, r, (HBRUSH)GetStockObject(DC_BRUSH));
}

/* Returns 1 when the row belongs to the File popup. A selected row that is unavailable
   gets a focus frame instead of the accent fill. */
static int ui_draw_menu(const DRAWITEMSTRUCT *d) {
    const UiTheme *t = &ui.theme;
    const UiMenuRow *row = d->CtlType == ODT_MENU ? ui_menu_find(d->itemID) : NULL;
    int off = (d->itemState & (ODS_GRAYED | ODS_DISABLED)) != 0;
    int chosen = (d->itemState & ODS_SELECTED) != 0, chars, saved;
    COLORREF fill = off ? t->bg : t->surface, ink = off ? t->disabled : t->text;
    UINT style = DT_VCENTER | DT_SINGLELINE;
    const WCHAR *shortcut;
    RECT r = d->rcItem;
    if (!row) return 0;
    if (chosen && !off) {
        fill = t->accent;
        ink = t->on_accent;
    }
    saved = SaveDC(d->hDC);
    ui_menu_fill(d->hDC, &r, chosen && off ? t->focus : fill);
    if (chosen && off) {
        InflateRect(&r, -ui_px(2), -ui_px(2));
        ui_menu_fill(d->hDC, &r, fill);
    }
    r = d->rcItem;
    InflateRect(&r, -ui_px(BP_MARGIN), 0);
    SelectObject(d->hDC, ui.theme.font);
    SetBkMode(d->hDC, TRANSPARENT);
    SetTextColor(d->hDC, ink);
    chars = ui_menu_split(row, &shortcut);
    DrawTextW(d->hDC, row->access.text, chars, &r,
        style | DT_LEFT | (d->itemState & ODS_NOACCEL ? DT_HIDEPREFIX : 0));
    if (*shortcut) DrawTextW(d->hDC, shortcut, -1, &r, style | DT_RIGHT | DT_NOPREFIX);
    if (saved) RestoreDC(d->hDC, saved);
    return 1;
}

static WCHAR ui_menu_upper(WCHAR c) {
    return (WCHAR)(ULONG_PTR)CharUpperW((LPWSTR)(ULONG_PTR)c);
}

/* Answers WM_MENUCHAR. An unavailable row is selected but not run. Other menus, such as the
   system menu, keep the default handling. */
static LRESULT ui_menu_key(WPARAM wp, LPARAM lp) {
    WCHAR key = ui_menu_upper(LOWORD(wp));
    size_t i;
    if (!ui_popup || (HMENU)lp != ui_popup || (HIWORD(wp) & MF_SYSMENU))
        return DefWindowProcW(ui.window, WM_MENUCHAR, wp, lp);
    for (i = 0; i < UI_MENU_COUNT; i++) {
        const UiMenuRow *row = &ui_menu_rows[i];
        const WCHAR *mark = row->id ? wcschr(row->access.text, L'&') : NULL;
        if (mark && ui_menu_upper(mark[1]) == key)
            return MAKELRESULT(i, ui_menu_enabled(row->id) ? MNC_EXECUTE : MNC_SELECT);
    }
    return MAKELRESULT(0, MNC_IGNORE);
}

/* The text is stored beside the owner-draw type, so Windows still knows each label. */
static int ui_menu_insert(HMENU menu, UINT at, const UiMenuRow *row) {
    MENUITEMINFOW info = {.cbSize = sizeof info, .fMask = MIIM_FTYPE, .fType = MFT_SEPARATOR};
    if (row->id) {
        info.fMask = MIIM_FTYPE | MIIM_ID | MIIM_STATE | MIIM_STRING | MIIM_DATA;
        info.fType = MFT_OWNERDRAW;
        info.fState = ui_menu_enabled(row->id) ? MFS_ENABLED : MFS_GRAYED;
        info.wID = row->id;
        info.dwItemData = (ULONG_PTR)&row->access;
        info.dwTypeData = (LPWSTR)row->access.text;
        info.cch = row->access.chars;
    }
    return InsertMenuItemW(menu, at, TRUE, &info) != 0;
}

static HMENU ui_menu_build(void) {
    HMENU menu = CreatePopupMenu();
    UINT i;
    for (i = 0; menu && i < UI_MENU_COUNT; i++) {
        if (ui_menu_insert(menu, i, &ui_menu_rows[i])) continue;
        DestroyMenu(menu);
        menu = NULL;
    }
    return menu;
}

/* Opens the popup at the File button, above it when there is no room below. */
static int ui_menu_track(HWND button) {
    TPMPARAMS place = {.cbSize = sizeof place};
    MSG m;
    int id;
    if (!GetWindowRect(button, &place.rcExclude)) return 0;
    id = (int)TrackPopupMenuEx(ui_popup, TPM_RETURNCMD | TPM_NONOTIFY | TPM_LEFTALIGN |
        TPM_TOPALIGN | TPM_VERTICAL | TPM_LEFTBUTTON, place.rcExclude.left,
        place.rcExclude.bottom, ui.window, &place);
    /* The click that closes the popup stays queued. On the button it would open it again. */
    while (!id && PeekMessageW(&m, button, WM_LBUTTONDOWN, WM_LBUTTONDBLCLK, PM_REMOVE)) {
        /* A quit request passes every message filter. */
        if (m.message == WM_QUIT) ui.quit = 1;
    }
    return id;
}

/* Returns the chosen command, or 0 when the popup was dismissed or could not open. */
static int ui_file_popup(void) {
    HWND button = ui_item(ID_FILE);
    MENUINFO look = {.cbSize = sizeof look, .fMask = MIM_BACKGROUND};
    int id;
    if (ui_popup || !button) return 0;
    ui_popup = ui_menu_build();
    if (!ui_popup) {
        ui_set_status(L"The File menu could not open. Close other apps and try again.");
        return 0;
    }
    /* A separate brush, because a theme change can free the shared one while this is open. */
    look.hbrBack = CreateSolidBrush(ui.theme.surface);
    if (look.hbrBack) SetMenuInfo(ui_popup, &look);
    id = ui_menu_track(button);
    DestroyMenu(ui_popup);
    ui_popup = NULL;
    if (look.hbrBack) DeleteObject(look.hbrBack);
    return id;
}

#endif
