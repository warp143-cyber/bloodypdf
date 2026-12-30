/* Reads the applied photo options back into the form. Included only by windows_photo.h. */
#ifndef BP_WINDOWS_PHOTO_SYNC_H
#define BP_WINDOWS_PHOTO_SYNC_H

#include <stddef.h>
#include <stdint.h>

/* Takes the next token of a tab-separated list. Returns NULL after the last one. */
static WCHAR *photo_cut(WCHAR **rest) {
    WCHAR *token = *rest, *tab = token ? wcschr(token, L'\t') : NULL;
    if (tab) *tab++ = 0;
    *rest = tab;
    return token;
}

static int photo_store(WCHAR *out, const WCHAR *value) {
    if (!*value || wcslen(value) >= PHOTO_VALUE_CHARS) return 0;
    wcscpy(out, value);
    return 1;
}

/* Returns the choice for an option value, or -1. */
static int photo_find_choice(const PhotoField *f, const WCHAR *value) {
    int i;
    if (f->standard && wcscmp(value, f->standard) == 0) return 0;
    for (i = 0; i < f->count; i++)
        if (f->choices[i].value && wcscmp(value, f->choices[i].value) == 0) return i;
    return -1;
}

/* Splits a custom sheet such as 120x50.8mm into its two number fields. */
static int photo_take_sheet(PhotoForm *form, WCHAR *value) {
    size_t n = wcslen(value);
    WCHAR *cross = wcschr(value, L'x');
    if (!cross || n < 2 || wcscmp(value + n - 2, L"mm") != 0) return 0;
    value[n - 2] = 0;
    *cross = 0;
    form->choice[PHOTO_PAPER] = PAPER_CUSTOM;
    return photo_store(form->value[PHOTO_WIDTH], value)
        && photo_store(form->value[PHOTO_HEIGHT], cross + 1);
}

/* Stores one option. Returns its field, or -1 when the flag or value is unknown. */
static int photo_take(PhotoForm *form, const WCHAR *flag, WCHAR *value) {
    const PhotoField *f;
    int i, choice;
    for (i = 0; i < PHOTO_FIELDS; i++)
        if (photo_fields[i].flag && wcscmp(flag, photo_fields[i].flag) == 0) break;
    if (i == PHOTO_FIELDS) return -1;
    f = &photo_fields[i];
    if (!f->choices) return photo_store(form->value[i], value) ? i : -1;
    choice = photo_find_choice(f, value);
    if (choice >= 0) form->choice[i] = choice;
    else if (i != PHOTO_PAPER || !photo_take_sheet(form, value)) return -1;
    return i;
}

/* The reverse of photo_text. Changes the text and returns 1 for a usable list. */
static int photo_parse(WCHAR *text, PhotoForm *form) {
    const WCHAR *error;
    WCHAR *flag, *value;
    unsigned seen = 0;
    int i;
    ZeroMemory(form, sizeof *form);
    while ((flag = photo_cut(&text)) != NULL) {
        if (wcscmp(flag, L"--grayscale") == 0) {
            if (form->grayscale) return 0;
            form->grayscale = 1;
            continue;
        }
        value = photo_cut(&text);
        i = value ? photo_take(form, flag, value) : -1;
        if (i < 0 || (seen & (1u << i))) return 0;
        seen |= 1u << i;
    }
    /* The core uses A4 when a placement option comes without a paper. */
    for (i = 0; i < PHOTO_FIELDS; i++)
        if ((seen & (1u << i)) && !photo_active(form, i)) form->choice[PHOTO_PAPER] = PAPER_A4;
    return photo_check(form, &error) < 0;
}

/* Keeps the last custom sheet at hand while another paper is applied. */
static void photo_keep_sheet(PhotoForm *form) {
    int i;
    if (form->choice[PHOTO_PAPER] == PAPER_CUSTOM) return;
    for (i = PHOTO_WIDTH; i <= PHOTO_HEIGHT; i++)
        if (photo_hundredths(photo_applied.value[i], 2) > 0)
            wcscpy(form->value[i], photo_applied.value[i]);
}

/* Call for every new page state, including undo and redo, with the options in effect as
   UTF-8 in the format of photo_text. The next dialog starts from them. Empty text resets
   the form. An unusable list changes nothing. Never queues an event. */
void bp_ui_photo_options(const uint8_t *text, size_t n) {
    WCHAR wide[PHOTO_TEXT_CHARS];
    PhotoForm form;
    size_t i;
    if (!text || !n) {
        ZeroMemory(&photo_applied, sizeof photo_applied);
        return;
    }
    if (n >= PHOTO_TEXT_CHARS) return;
    for (i = 0; i < n; i++) {
        if (!text[i] || text[i] > 0x7E) return; /* Every option is plain ASCII. */
        wide[i] = text[i];
    }
    wide[n] = 0;
    if (!photo_parse(wide, &form)) return;
    photo_keep_sheet(&form);
    photo_applied = form;
}

#endif
