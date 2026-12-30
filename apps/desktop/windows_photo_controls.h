/* Photo settings: the fields, their checks and the option text. Included only by windows_photo.h. */
#ifndef BP_WINDOWS_PHOTO_CONTROLS_H
#define BP_WINDOWS_PHOTO_CONTROLS_H

#include <windows.h>
#include <wchar.h>

/* In tab order. The grayscale check box sits between resolution and rotation. */
enum {
    PHOTO_PAPER, PHOTO_WIDTH, PHOTO_HEIGHT, PHOTO_ORIENTATION, PHOTO_MARGIN, PHOTO_SHEET,
    PHOTO_PRESET, PHOTO_FIT, PHOTO_ALIGN, PHOTO_SOURCE_DPI, PHOTO_DPI, PHOTO_ROTATE, PHOTO_CROP,
    PHOTO_FIELDS
};

enum { PAPER_ORIGINAL, PAPER_A4, PAPER_A3, PAPER_LETTER, PAPER_CUSTOM };
enum { PRESET_LOSSY = 2, PHOTO_VALUE_CHARS = 64, PHOTO_TEXT_CHARS = 512 };

/* All zero means every option is at its default. */
typedef struct {
    int choice[PHOTO_FIELDS];
    WCHAR value[PHOTO_FIELDS][PHOTO_VALUE_CHARS];
    int grayscale;
} PhotoForm;

/* A choice without a value is a default and sends nothing. */
typedef struct {
    const WCHAR *label, *value;
} PhotoChoice;

/* Fields without choices are numbers, with limits in hundredths, except the crop.
   The standard is the option value that means the first choice. */
typedef struct {
    const WCHAR *label, *flag, *standard;
    const PhotoChoice *choices;
    int count, column, row;
    int low, high, places;
    const WCHAR *error;
} PhotoField;

static const PhotoChoice paper_choices[] = {
    {L"Original (no paper)", NULL}, {L"A4", L"A4"}, {L"A3", L"A3"}, {L"Letter", L"Letter"},
    {L"Custom", NULL},
};
static const PhotoChoice orientation_choices[] = {
    {L"Automatic", NULL}, {L"Portrait", L"portrait"}, {L"Landscape", L"landscape"},
    {L"As paper size", L"declared"},
};
static const PhotoChoice sheet_choices[] = {{L"1", NULL}, {L"2", L"2"}};
static const PhotoChoice fit_choices[] = {
    {L"Fit inside", NULL}, {L"Fill and crop", L"fill"}, {L"Original size", L"original"},
    {L"Stretch", L"stretch"},
};
static const PhotoChoice align_choices[] = {
    {L"Center", NULL}, {L"Top left", L"top-left"}, {L"Top", L"top"},
    {L"Top right", L"top-right"}, {L"Left", L"left"}, {L"Right", L"right"},
    {L"Bottom left", L"bottom-left"}, {L"Bottom", L"bottom"}, {L"Bottom right", L"bottom-right"},
};
static const PhotoChoice rotate_choices[] = {
    {L"None", NULL}, {L"90\x00B0 clockwise", L"90"}, {L"180\x00B0", L"180"},
    {L"270\x00B0 clockwise", L"270"},
};
static const PhotoChoice preset_choices[] = {
    {L"Automatic", NULL}, {L"Lossless", L"lossless"}, {L"Lossy", L"lossy"},
};

#define PHOTO_LIST(list) .choices = list, .count = (int)(sizeof list / sizeof list[0])

static const PhotoField photo_fields[PHOTO_FIELDS] = {
    [PHOTO_PAPER] = {.label = L"&Paper", .flag = L"--paper",
        PHOTO_LIST(paper_choices), .column = 0, .row = 0},
    [PHOTO_WIDTH] = {.label = L"&Width (mm)", .column = 0, .row = 1,
        .low = 1, .high = 508000, .places = 2,
        .error = L"Enter a width from 0.01 to 5080 mm with at most two decimals."},
    [PHOTO_HEIGHT] = {.label = L"&Height (mm)", .column = 0, .row = 2,
        .low = 1, .high = 508000, .places = 2,
        .error = L"Enter a height from 0.01 to 5080 mm with at most two decimals."},
    [PHOTO_ORIENTATION] = {.label = L"&Orientation", .flag = L"--orientation",
        .standard = L"auto", PHOTO_LIST(orientation_choices), .column = 0, .row = 3},
    [PHOTO_MARGIN] = {.label = L"&Margin (mm)", .flag = L"--margin-mm", .column = 0, .row = 4,
        .low = 0, .high = 254000, .places = 2,
        .error = L"Enter a margin from 0 to 2540 mm with at most two decimals, or leave it empty."},
    [PHOTO_SHEET] = {.label = L"Photos per &sheet", .flag = L"--per-sheet",
        .standard = L"1", PHOTO_LIST(sheet_choices), .column = 0, .row = 5},
    [PHOTO_PRESET] = {.label = L"&Quality", .flag = L"--preset",
        PHOTO_LIST(preset_choices), .column = 0, .row = 6},
    [PHOTO_FIT] = {.label = L"&Fit", .flag = L"--fit",
        .standard = L"fit", PHOTO_LIST(fit_choices), .column = 1, .row = 0},
    [PHOTO_ALIGN] = {.label = L"&Alignment", .flag = L"--align",
        .standard = L"center", PHOTO_LIST(align_choices), .column = 1, .row = 1},
    [PHOTO_SOURCE_DPI] = {.label = L"So&urce DPI", .flag = L"--source-dpi", .column = 1, .row = 2,
        .low = 100, .high = 960000, .places = 0,
        .error = L"Enter a whole number from 1 to 9600, or leave the source DPI empty."},
    [PHOTO_DPI] = {.label = L"Resolution (&DPI)", .flag = L"--dpi", .column = 1, .row = 3,
        .low = 100, .high = 960000, .places = 0,
        .error = L"Enter a whole number from 1 to 9600, or leave the resolution empty."},
    [PHOTO_ROTATE] = {.label = L"Ro&tation", .flag = L"--rotate",
        .standard = L"0", PHOTO_LIST(rotate_choices), .column = 1, .row = 5},
    /* The limits match the result of photo_crop. */
    [PHOTO_CROP] = {.label = L"&Crop (pixels)\nx,y,width,height", .flag = L"--crop",
        .column = 1, .row = 6, .low = 1, .high = 1,
        .error = L"Enter x,y,width,height in whole pixels, with width and height above 0."},
};

/* Placement options would switch the core to A4, so they need a chosen paper. */
static int photo_active(const PhotoForm *form, int field) {
    int paper = form->choice[PHOTO_PAPER];
    switch (field) {
    case PHOTO_WIDTH:
    case PHOTO_HEIGHT: return paper == PAPER_CUSTOM;
    case PHOTO_ORIENTATION:
    case PHOTO_MARGIN:
    case PHOTO_SHEET:
    case PHOTO_FIT:
    case PHOTO_ALIGN: return paper != PAPER_ORIGINAL;
    default: return 1;
    }
}

/* Reads a plain decimal number in hundredths. Returns -1 for anything else. */
static int photo_hundredths(const WCHAR *p, int places) {
    int value = 0, digits = 0, fraction = -1;
    while (*p == L' ') p++;
    for (; *p && *p != L' '; p++) {
        if (*p == L'.' || *p == L',') {
            if (!places || fraction >= 0) return -1;
            fraction = 0;
            continue;
        }
        if (*p < L'0' || *p > L'9' || (fraction >= 0 && ++fraction > places)) return -1;
        value = value * 10 + (*p - L'0');
        digits++;
        if (value > 1000000) return -1;
    }
    while (*p == L' ') p++;
    if (*p || !digits) return -1;
    for (fraction = max(fraction, 0); fraction < 2; fraction++) value *= 10;
    return value;
}

/* Rewrites a usable crop without spaces or leading zeros and returns 1. Returns 0 and
   leaves the text alone unless it holds four 32-bit numbers with a positive size. */
static int photo_crop(WCHAR *text) {
    const WCHAR *p = text;
    DWORD part[4];
    int i;
    for (i = 0; i < 4; i++) {
        ULONGLONG number = 0;
        int digits = 0;
        while (*p == L' ') p++;
        for (; *p >= L'0' && *p <= L'9'; p++, digits++) {
            number = number * 10 + (ULONGLONG)(*p - L'0');
            if (number > 0xFFFFFFFFu) return 0;
        }
        while (*p == L' ') p++;
        if (!digits || *p != (i < 3 ? L',' : L'\0')) return 0;
        if (*p) p++;
        part[i] = (DWORD)number;
    }
    if (!part[2] || !part[3]) return 0;
    wsprintfW(text, L"%u,%u,%u,%u", part[0], part[1], part[2], part[3]);
    return 1;
}

/* Writes the shortest spelling, such as 50.8 for 50.80. */
static void photo_spell(int hundredths, WCHAR *out) {
    int rest = hundredths % 100;
    if (!rest) wsprintfW(out, L"%d", hundredths / 100);
    else if (rest % 10) wsprintfW(out, L"%d.%02d", hundredths / 100, rest);
    else wsprintfW(out, L"%d.%d", hundredths / 100, rest / 10);
}

static int photo_short_side(const PhotoForm *form) {
    static const int sides[] = {0, 21000, 29700, 21590};
    int paper = form->choice[PHOTO_PAPER];
    if (paper != PAPER_CUSTOM) return sides[paper];
    return min(photo_hundredths(form->value[PHOTO_WIDTH], 2),
        photo_hundredths(form->value[PHOTO_HEIGHT], 2));
}

/* Rewrites the usable numbers in their shortest spelling. Returns the first field
   that needs a correction and explains it, or -1 when the form can be applied. */
static int photo_check(PhotoForm *form, const WCHAR **error) {
    int i, number, margin = 0;
    for (i = 0; i < PHOTO_FIELDS; i++) {
        const PhotoField *f = &photo_fields[i];
        WCHAR *value = form->value[i];
        if (f->choices || !photo_active(form, i)) continue;
        if (!value[wcsspn(value, L" ")]) value[0] = 0;
        if (!value[0] && f->flag) continue;
        number = i == PHOTO_CROP ? photo_crop(value) : photo_hundredths(value, f->places);
        if (number < f->low || number > f->high) {
            *error = f->error;
            return i;
        }
        if (i != PHOTO_CROP) photo_spell(number, value);
        if (i == PHOTO_MARGIN) margin = number;
    }
    if (margin && margin * 2 >= photo_short_side(form)) {
        *error = L"This margin leaves no room for a photo. Enter a smaller margin.";
        return PHOTO_MARGIN;
    }
    return -1;
}

static void photo_append(WCHAR *out, const WCHAR *token) {
    if (*out) wcscat(out, L"\t");
    wcscat(out, token);
}

/* Lists the options of a checked form, separated by tabs. Empty resets them all.
   The longest possible list is well below PHOTO_TEXT_CHARS. */
static void photo_text(const PhotoForm *form, WCHAR *out) {
    WCHAR custom[2 * PHOTO_VALUE_CHARS + 4];
    int i;
    out[0] = 0;
    for (i = 0; i < PHOTO_FIELDS; i++) {
        const PhotoField *f = &photo_fields[i];
        const WCHAR *value = f->choices ? f->choices[form->choice[i]].value : form->value[i];
        if (!f->flag || !photo_active(form, i)) continue;
        if (i == PHOTO_PAPER && form->choice[i] == PAPER_CUSTOM) {
            wsprintfW(custom, L"%sx%smm", form->value[PHOTO_WIDTH], form->value[PHOTO_HEIGHT]);
            value = custom;
        }
        if (!value || !*value) continue;
        photo_append(out, f->flag);
        photo_append(out, value);
    }
    if (form->grayscale) photo_append(out, L"--grayscale");
}

#endif
