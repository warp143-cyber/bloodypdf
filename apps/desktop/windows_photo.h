/* Modal photo settings dialog. Included only by windows_actions.h. */
#ifndef BP_WINDOWS_PHOTO_H
#define BP_WINDOWS_PHOTO_H

#include "windows_view.h"
#include "windows_photo_controls.h"
#include "windows_photo_layout.h"
#include "windows_photo_scroll.h"

static PhotoForm photo_applied; /* Settings last sent to the core. */

static HWND photo_make(const WCHAR *kind, const WCHAR *text, DWORD style, int id) {
    return CreateWindowExW(0, kind, text, style | WS_CHILD | WS_VISIBLE, 0, 0, 0, 0,
        photo.window, (HMENU)(INT_PTR)id, GetModuleHandleW(NULL), NULL);
}

static void photo_subclass(HWND control, WNDPROC proc, WNDPROC *base) {
    *base = (WNDPROC)GetWindowLongPtrW(control, GWLP_WNDPROC);
    SetWindowLongPtrW(control, GWLP_WNDPROC, (LONG_PTR)proc);
}

static int photo_make_edit(int id) {
    HWND control = photo_make(L"EDIT", L"", WS_TABSTOP | ES_AUTOHSCROLL, id);
    if (!control) return 0;
    photo_subclass(control, photo_edit_proc, &photo.edit_base);
    return 1;
}

/* The label comes directly before its control, which gives the control its name.
   A second line in the label is a format hint. Centered labels allow only one line. */
static int photo_make_field(int field) {
    const PhotoField *f = &photo_fields[field];
    DWORD style = wcschr(f->label, L'\n') ? SS_LEFT : SS_CENTERIMAGE;
    HWND control;
    int i;
    control = photo_make(L"STATIC", f->label, style, PHOTO_LABEL_ID + field);
    if (!control) return 0;
    photo_subclass(control, photo_label_proc, &photo.label_base);
    if (!f->choices) return photo_make_edit(PHOTO_ID + field);
    control = photo_make(L"COMBOBOX", L"", WS_TABSTOP | WS_VSCROLL | CBS_DROPDOWNLIST |
        CBS_OWNERDRAWFIXED | CBS_HASSTRINGS, PHOTO_ID + field);
    if (!control) return 0;
    photo_subclass(control, photo_combo_proc, &photo.combo_base);
    for (i = 0; i < f->count; i++)
        if (SendMessageW(control, CB_ADDSTRING, 0, (LPARAM)f->choices[i].label) < 0) return 0;
    return 1;
}

static int photo_make_all(void) {
    const DWORD button = WS_TABSTOP | BS_PUSHBUTTON;
    int i;
    for (i = 0; i < PHOTO_FIELDS; i++) {
        if (i == PHOTO_ROTATE && !photo_make(L"BUTTON", L"&Grayscale",
                WS_TABSTOP | BS_AUTOCHECKBOX | BS_NOTIFY, PHOTO_GRAY_ID)) return 0;
        if (!photo_make_field(i)) return 0;
    }
    return photo_make(L"STATIC", L"Detail may be lost", SS_NOPREFIX, PHOTO_WARNING_ID)
        && photo_make(L"STATIC", L"", SS_NOPREFIX, PHOTO_ERROR_ID)
        && photo_make(L"BUTTON", L"&Reset to defaults", button, PHOTO_RESET_ID)
        && photo_make(L"BUTTON", L"Cancel", button, IDCANCEL)
        && photo_make(L"BUTTON", L"Appl&y", WS_TABSTOP | BS_DEFPUSHBUTTON, IDOK);
}

/* Text that is too long is read as "?", which photo_check refuses, never cut short. */
static void photo_read(PhotoForm *form) {
    int i;
    ZeroMemory(form, sizeof *form);
    for (i = 0; i < PHOTO_FIELDS; i++) {
        HWND control = photo_item(PHOTO_ID + i);
        if (photo_fields[i].choices)
            form->choice[i] = max((int)SendMessageW(control, CB_GETCURSEL, 0, 0), 0);
        else if (GetWindowTextLengthW(control) < PHOTO_VALUE_CHARS)
            GetWindowTextW(control, form->value[i], PHOTO_VALUE_CHARS);
        else wcscpy(form->value[i], L"?");
    }
    form->grayscale = IsDlgButtonChecked(photo.window, PHOTO_GRAY_ID) == BST_CHECKED;
}

/* Enables the fields that apply, shows the quality warning and clears an old error. */
static void photo_sync(void) {
    PhotoForm form;
    int i;
    photo_read(&form);
    for (i = 0; i < PHOTO_FIELDS; i++) {
        HWND control = photo_item(PHOTO_ID + i);
        int on = photo_active(&form, i);
        if ((IsWindowEnabled(control) != 0) == on) continue;
        EnableWindow(control, on);
        EnableWindow(photo_item(PHOTO_LABEL_ID + i), on);
    }
    ShowWindow(photo_item(PHOTO_WARNING_ID),
        form.choice[PHOTO_PRESET] == PRESET_LOSSY ? SW_SHOWNA : SW_HIDE);
    SetWindowTextW(photo_item(PHOTO_ERROR_ID), L"");
}

static void photo_show(const PhotoForm *form) {
    int i;
    for (i = 0; i < PHOTO_FIELDS; i++) {
        HWND control = photo_item(PHOTO_ID + i);
        if (photo_fields[i].choices)
            SendMessageW(control, CB_SETCURSEL, (WPARAM)form->choice[i], 0);
        else SetWindowTextW(control, form->value[i]);
    }
    CheckDlgButton(photo.window, PHOTO_GRAY_ID, form->grayscale ? BST_CHECKED : BST_UNCHECKED);
    photo_sync();
}

/* An unusable value keeps the dialog open with the field in view and selected. */
static void photo_accept(void) {
    PhotoForm form;
    const WCHAR *error = L"";
    int field;
    photo_read(&form);
    field = photo_check(&form, &error);
    if (field < 0) {
        *photo.form = form;
        EndDialog(photo.window, 1);
        return;
    }
    SetWindowTextW(photo_item(PHOTO_ERROR_ID), error);
    photo_reveal(photo_fields[field].row, photo_fields[field].column);
    SendMessageW(photo.window, WM_NEXTDLGCTL, (WPARAM)photo_item(PHOTO_ID + field), TRUE);
}

static void photo_field_command(int field, int code) {
    const PhotoField *f = &photo_fields[field];
    if (code == (f->choices ? CBN_SETFOCUS : EN_SETFOCUS)) photo_reveal(f->row, f->column);
    else if (f->choices && code == CBN_SELCHANGE) photo_sync();
    else if (!f->choices && code == EN_CHANGE) SetWindowTextW(photo_item(PHOTO_ERROR_ID), L"");
}

static void photo_command(int id, int code) {
    static const PhotoForm defaults;
    int field = id - PHOTO_ID;
    if (id == IDCANCEL) EndDialog(photo.window, 0);
    else if (id == IDOK) photo_accept();
    else if (id == PHOTO_RESET_ID && code == BN_CLICKED) photo_show(&defaults);
    else if (id == PHOTO_GRAY_ID && code == BN_SETFOCUS) photo_reveal(PHOTO_GRAY_ROW, 1);
    else if (field >= 0 && field < PHOTO_FIELDS) photo_field_command(field, code);
}

/* Disabled fields report as static controls and take the background colour. */
static INT_PTR photo_color(UINT m, HDC dc, HWND control) {
    const UiTheme *t = &ui.theme;
    int raised = m == WM_CTLCOLOREDIT;
    SetTextColor(dc, IsWindowEnabled(control) ? t->text : t->disabled);
    SetBkColor(dc, raised ? t->surface : t->bg);
    return (INT_PTR)(raised ? t->surface_brush : t->bg_brush);
}

/* Windows would otherwise also rescale the controls that photo_layout places. */
static void photo_own_scaling(void) {
    typedef BOOL(WINAPI *Behavior)(HWND, int, int);
    Behavior behavior = (Behavior)(void *)GetProcAddress(GetModuleHandleW(L"user32.dll"),
        "SetDialogDpiChangeBehavior");
    if (behavior) behavior(photo.window, 1, 1); /* DDC_DISABLE_ALL */
}

static void photo_start(HWND w, PhotoForm *form) {
    photo.window = w;
    photo.form = form;
    photo.dpi = ui.dpi;
    photo_own_scaling();
    if (!photo_make_all()) {
        EndDialog(w, -1);
        return;
    }
    photo_fit(0);
    photo_style();
    photo_show(form);
    SendMessageW(w, DM_SETDEFID, IDOK, 0);
    SendMessageW(w, WM_CHANGEUISTATE, MAKEWPARAM(UIS_CLEAR, UISF_HIDEFOCUS | UISF_HIDEACCEL), 0);
    SetFocus(photo_item(PHOTO_ID + PHOTO_PAPER));
}

static INT_PTR CALLBACK photo_proc(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    if (m == WM_INITDIALOG) {
        photo_start(w, (PhotoForm *)lp);
        return FALSE;
    }
    if (!photo.window) return FALSE;
    switch (m) {
    case WM_COMMAND: photo_command(LOWORD(wp), HIWORD(wp)); return TRUE;
    case WM_NOTIFY: return photo_draw_button((const NMHDR *)lp);
    case WM_DRAWITEM: photo_draw_choice((const DRAWITEMSTRUCT *)lp); return TRUE;
    case WM_PAINT: photo_paint(); return TRUE;
    case WM_VSCROLL: photo_scroll(SB_VERT, LOWORD(wp)); return TRUE;
    case WM_HSCROLL: photo_scroll(SB_HORZ, LOWORD(wp)); return TRUE;
    case WM_MOUSEWHEEL: photo_wheel((short)HIWORD(wp)); return TRUE;
    case WM_ENTERSIZEMOVE: photo_drag(1); return TRUE;
    case WM_EXITSIZEMOVE: photo_drag(0); return TRUE;
    case WM_DPICHANGED: photo_rescale(HIWORD(wp), (const RECT *)lp); return TRUE;
    case WM_DISPLAYCHANGE:
        photo_fit(0);
        photo_style();
        return TRUE;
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

/* Returns 1 with the checked form after Apply, 0 after Cancel and -1 when the dialog
   could not open. The form is changed only by Apply. */
static int photo_dialog(PhotoForm *form) {
    /* The union gives the template the alignment that Windows requires. */
    static const union {
        struct {
            DLGTEMPLATE box;
            WORD menu, window_class;
            WCHAR title[15];
        } parts;
        DWORD align;
    } page = {.parts = {.box = {.style = WS_POPUP | WS_CAPTION | WS_SYSMENU | WS_CLIPCHILDREN |
        DS_MODALFRAME, .cx = 200, .cy = 100}, .title = L"Photo settings"}};
    INT_PTR result = DialogBoxIndirectParamW(GetModuleHandleW(NULL), &page.parts.box, ui.window,
        photo_proc, (LPARAM)form);
    if (photo.font) DeleteObject(photo.font);
    ZeroMemory(&photo, sizeof photo);
    return result > 0 ? 1 : (int)result;
}

#include "windows_photo_sync.h"

#endif
