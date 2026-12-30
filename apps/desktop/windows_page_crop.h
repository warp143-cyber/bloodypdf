/* Modal Crop page dialog. Included only by windows_actions.h, after windows_photo.h. */
#ifndef BP_WINDOWS_PAGE_CROP_H
#define BP_WINDOWS_PAGE_CROP_H

/* Only one dialog can be open at a time, so this one shares the state, control styles and
   drawing of the photo dialog. Show whole page uses the ID and look of the Reset button. */
enum { CROP_SIDES = 4, CROP_VALUE_CHARS = 64, CROP_TEXT_CHARS = CROP_SIDES * CROP_VALUE_CHARS };
enum { CROP_ID = 250, CROP_LABEL_ID = 260, CROP_NOTE_ID = 270 };

/* Logical units at 96 DPI. Two columns keep the dialog low enough for small screens. */
enum {
    CROP_W = 424, CROP_NOTE_H = 60, CROP_COLUMN = 204, CROP_LABEL_W = 64, CROP_INPUT_W = 124,
    CROP_FIELDS_Y = BP_MARGIN + CROP_NOTE_H + BP_GAP,
    CROP_H = CROP_FIELDS_Y + 2 * PHOTO_ROW + BP_HIT + BP_MARGIN
};

static struct {
    WCHAR *text;
    int held; /* The key that opened the dialog may still repeat. */
    WNDPROC edit_base;
} crop;

/* The first field has the focus, so without this a held Enter would crop at once. */
static LRESULT CALLBACK crop_edit_proc(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    const MSG *next = m == WM_GETDLGCODE ? (const MSG *)lp : NULL;
    if (next && next->message == WM_KEYDOWN) {
        if (!(HIWORD(next->lParam) & KF_REPEAT)) crop.held = 0;
        else if (crop.held) return DLGC_WANTALLKEYS;
    }
    if (crop.held && (m == WM_KEYDOWN || m == WM_CHAR) && (HIWORD(lp) & KF_REPEAT)) return 0;
    return CallWindowProcW(crop.edit_base, w, m, wp, lp);
}

/* Each label comes directly before its field, which gives the field its name. */
static int crop_make_all(void) {
    static const WCHAR *const labels[CROP_SIDES] = {L"&Left", L"&Top", L"&Right", L"&Bottom"};
    const DWORD button = WS_TABSTOP | BS_PUSHBUTTON;
    int i;
    if (!photo_make(L"STATIC", L"Hide this much from each edge, in points (72 points = 1 inch). "
            L"The hidden part stays in the file.", SS_NOPREFIX, CROP_NOTE_ID)) return 0;
    for (i = 0; i < CROP_SIDES; i++) {
        if (!photo_make(L"STATIC", labels[i], SS_CENTERIMAGE, CROP_LABEL_ID + i)
            || !photo_make_edit(CROP_ID + i)) return 0;
        photo_subclass(photo_item(CROP_ID + i), crop_edit_proc, &crop.edit_base);
        SetWindowTextW(photo_item(CROP_ID + i), L"0");
    }
    return photo_make(L"BUTTON", L"Show &whole page", button, PHOTO_RESET_ID)
        && photo_make(L"BUTTON", L"Cancel", button, IDCANCEL)
        && photo_make(L"BUTTON", L"&Crop", WS_TABSTOP | BS_DEFPUSHBUTTON, IDOK);
}

/* Joins the fields as typed. The core parses them and explains errors. A blank field is 0.
   Text that is too long is sent as "?", which the core refuses, never cut short. */
static void crop_read(WCHAR *out) {
    int i;
    out[0] = 0;
    for (i = 0; i < CROP_SIDES; i++) {
        WCHAR value[CROP_VALUE_CHARS] = L"?";
        HWND control = photo_item(CROP_ID + i);
        if (GetWindowTextLengthW(control) < CROP_VALUE_CHARS - 1)
            GetWindowTextW(control, value, CROP_VALUE_CHARS);
        if (!value[wcsspn(value, L" \t")]) wcscpy(value, L"0");
        if (i) wcscat(out, L",");
        wcscat(out, value);
    }
}

static void crop_put(int id, int x, int y, int w, int h) {
    MoveWindow(photo_item(id), photo_px(x), photo_px(y), photo_px(w), photo_px(h), TRUE);
}

/* Applies the font and places every control for the dialog's DPI. */
static void crop_style(void) {
    HFONT old = photo.font;
    LOGFONTW face;
    HWND child;
    int i, y = CROP_H - BP_MARGIN - BP_HIT, right = CROP_W - BP_MARGIN;
    if (GetObjectW(ui.theme.font, sizeof face, &face)) {
        face.lfHeight = -photo_px(14);
        photo.font = CreateFontIndirectW(&face);
    }
    for (child = GetWindow(photo.window, GW_CHILD); child; child = GetWindow(child, GW_HWNDNEXT))
        SendMessageW(child, WM_SETFONT, (WPARAM)photo.font, FALSE);
    if (old && old != photo.font) DeleteObject(old);
    crop_put(CROP_NOTE_ID, BP_MARGIN, BP_MARGIN, CROP_W - 2 * BP_MARGIN, CROP_NOTE_H);
    for (i = 0; i < CROP_SIDES; i++) {
        int x = BP_MARGIN + i % 2 * CROP_COLUMN, top = CROP_FIELDS_Y + i / 2 * PHOTO_ROW;
        crop_put(CROP_LABEL_ID + i, x, top, CROP_LABEL_W, BP_HIT);
        crop_put(CROP_ID + i, x + CROP_LABEL_W, top, CROP_INPUT_W, BP_HIT);
    }
    crop_put(PHOTO_RESET_ID, BP_MARGIN, y, PHOTO_RESET_W, BP_HIT);
    crop_put(IDCANCEL, right - 2 * PHOTO_BUTTON_W - BP_GAP, y, PHOTO_BUTTON_W, BP_HIT);
    crop_put(IDOK, right - PHOTO_BUTTON_W, y, PHOTO_BUTTON_W, BP_HIT);
    InvalidateRect(photo.window, NULL, TRUE);
}

/* Sizes the dialog and centers it over the workspace, inside the work area. */
static void crop_fit(void) {
    MONITORINFO monitor = {.cbSize = sizeof monitor};
    RECT at, outer, client, *work = &monitor.rcWork;
    int w, h, x, y;
    GetWindowRect(ui.window, &at);
    GetWindowRect(photo.window, &outer);
    GetClientRect(photo.window, &client);
    w = photo_px(CROP_W) + (outer.right - outer.left) - client.right;
    h = photo_px(CROP_H) + (outer.bottom - outer.top) - client.bottom;
    if (!GetMonitorInfoW(MonitorFromWindow(ui.window, MONITOR_DEFAULTTONEAREST), &monitor))
        *work = at;
    x = max(min((at.left + at.right - w) / 2, work->right - w), work->left);
    y = max(min((at.top + at.bottom - h) / 2, work->bottom - h), work->top);
    SetWindowPos(photo.window, NULL, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE);
}

static void crop_start(HWND w) {
    photo.window = w;
    photo.dpi = ui.dpi;
    photo_own_scaling();
    if (!crop_make_all()) {
        EndDialog(w, -1);
        return;
    }
    crop_fit();
    crop_style();
    SendMessageW(w, DM_SETDEFID, IDOK, 0);
    SendMessageW(w, WM_CHANGEUISTATE, MAKEWPARAM(UIS_CLEAR, UISF_HIDEFOCUS | UISF_HIDEACCEL), 0);
    SetFocus(photo_item(CROP_ID));
    SendMessageW(photo_item(CROP_ID), EM_SETSEL, 0, -1);
}

static void crop_command(int id, int code) {
    if (id == IDCANCEL) {
        EndDialog(photo.window, 0);
    } else if (id == IDOK) {
        crop_read(crop.text);
        EndDialog(photo.window, 1);
    } else if (id == PHOTO_RESET_ID && code == BN_CLICKED) {
        crop.text[0] = 0;
        EndDialog(photo.window, 1);
    }
}

static INT_PTR CALLBACK crop_proc(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    const RECT *place = (const RECT *)lp;
    if (m == WM_INITDIALOG) {
        crop_start(w);
        return FALSE;
    }
    if (!photo.window) return FALSE;
    switch (m) {
    case WM_COMMAND: crop_command(LOWORD(wp), HIWORD(wp)); return TRUE;
    case WM_NOTIFY: return photo_draw_button((const NMHDR *)lp);
    case WM_DPICHANGED:
        photo.dpi = HIWORD(wp);
        SetWindowPos(w, NULL, place->left, place->top, place->right - place->left,
            place->bottom - place->top, SWP_NOZORDER | SWP_NOACTIVATE);
        crop_style();
        return TRUE;
    case WM_DISPLAYCHANGE: crop_fit(); return TRUE;
    case WM_SYSCOLORCHANGE:
    case WM_SETTINGCHANGE:
        RedrawWindow(w, NULL, NULL, RDW_INVALIDATE | RDW_ERASE | RDW_FRAME | RDW_ALLCHILDREN);
        return FALSE;
    case WM_CTLCOLORDLG:
    case WM_CTLCOLORSTATIC:
    case WM_CTLCOLORBTN:
    case WM_CTLCOLOREDIT: return photo_color(m, (HDC)wp, (HWND)lp);
    default: return FALSE;
    }
}

/* Returns 1 with the text of a crop event, which is empty for the whole page, 0 after
   Cancel and -1 when the dialog could not open. The text holds CROP_TEXT_CHARS. */
static int crop_dialog(WCHAR *text) {
    /* The union gives the template the alignment that Windows requires. */
    static const union {
        struct {
            DLGTEMPLATE box;
            WORD menu, window_class;
            WCHAR title[10];
        } parts;
        DWORD align;
    } page = {.parts = {.box = {.style = WS_POPUP | WS_CAPTION | WS_SYSMENU | WS_CLIPCHILDREN |
        DS_MODALFRAME, .cx = 200, .cy = 100}, .title = L"Crop page"}};
    INT_PTR result;
    crop.text = text;
    crop.held = 1;
    result = DialogBoxIndirectParamW(GetModuleHandleW(NULL), &page.parts.box, ui.window,
        crop_proc, 0);
    if (photo.font) DeleteObject(photo.font);
    ZeroMemory(&photo, sizeof photo);
    ZeroMemory(&crop, sizeof crop);
    return result > 0 ? 1 : (int)result;
}

#endif
