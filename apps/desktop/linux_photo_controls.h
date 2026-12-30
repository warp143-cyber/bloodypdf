/* Photo settings controls, validation and option text. Included once, through linux_photo.h. */
#ifndef BP_LINUX_PHOTO_CONTROLS_H
#define BP_LINUX_PHOTO_CONTROLS_H

#include <string.h>

#include "linux_actions.h"
#include "linux_style.h"

#define PHOTO_LOSSY_NOTICE "Detail may be lost"
#define PHOTO_LOSSY_SUFFIX "    " PHOTO_LOSSY_NOTICE /* As the caller appends it to the status. */

typedef enum {
    PICK_PAPER, PICK_ORIENTATION, PICK_FIT, PICK_ALIGN, PICK_SHEET, PICK_PRESET, PICK_ROTATE, PHOTO_PICKS
} PhotoPick;
typedef enum {
    FIELD_WIDTH, FIELD_HEIGHT, FIELD_MARGIN, FIELD_DPI, FIELD_SOURCE, FIELD_CROP, PHOTO_FIELDS
} PhotoField;
enum { PAPER_ORIGINAL, PAPER_A4, PAPER_A3, PAPER_LETTER, PAPER_CUSTOM };
enum { PRESET_LOSSY = 2, PHOTO_TEXT = 48, PHOTO_OPTIONS = 10 }; /* The longest crop needs 44 bytes. */

/* All zero means every default, which is also what Reset loads. */
typedef struct {
    int pick[PHOTO_PICKS];
    gboolean grayscale;
    char text[PHOTO_FIELDS][PHOTO_TEXT]; /* Canonical numbers, or empty for the default. */
} PhotoChoice;

static struct {
    GtkWidget *picks[PHOTO_PICKS], *pick_labels[PHOTO_PICKS];
    GtkWidget *fields[PHOTO_FIELDS], *field_labels[PHOTO_FIELDS];
    GtkWidget *grayscale, *notice, *message;
    PhotoChoice applied; /* Last choice sent to the caller. */
} photo;

/* The first option is the default. An option without a value is not sent. */
static const struct {
    const char *label, *flag;
    gboolean layout; /* Only meaningful when a paper is chosen. */
    struct { const char *label, *value; } options[PHOTO_OPTIONS];
} photo_picks[PHOTO_PICKS] = {
    [PICK_PAPER] = {"Paper", "--paper", FALSE, {
        {"Original (no paper)", NULL}, {"A4", "A4"}, {"A3", "A3"}, {"Letter", "Letter"}, {"Custom", NULL}}},
    [PICK_ORIENTATION] = {"Orientation", "--orientation", TRUE, {
        {"Automatic", NULL}, {"Portrait", "portrait"}, {"Landscape", "landscape"}, {"As specified", "declared"}}},
    [PICK_FIT] = {"Photo fit", "--fit", TRUE, {
        {"Fit inside margins", NULL}, {"Fill and crop", "fill"}, {"Original size", "original"},
        {"Stretch", "stretch"}}},
    [PICK_ALIGN] = {"Alignment", "--align", TRUE, {
        {"Center", NULL}, {"Top left", "top-left"}, {"Top", "top"}, {"Top right", "top-right"}, {"Left", "left"},
        {"Right", "right"}, {"Bottom left", "bottom-left"}, {"Bottom", "bottom"},
        {"Bottom right", "bottom-right"}}},
    [PICK_SHEET] = {"Photos per sheet", "--per-sheet", TRUE, {{"1", NULL}, {"2", "2"}}},
    [PICK_PRESET] = {"Quality", "--preset", FALSE, {
        {"Automatic", NULL}, {"Lossless", "lossless"}, {"Lossy", "lossy"}}},
    [PICK_ROTATE] = {"Rotation", "--rotate", FALSE, {
        {"None", NULL}, {"90° clockwise", "90"}, {"180°", "180"}, {"270° clockwise", "270"}}},
};

/* Limits are in hundredths of the shown unit. The crop has its own reader and ignores them. */
static const struct {
    const char *label, *flag, *hint, *tip, *error;
    int low, high;
    gboolean whole, required, layout;
} photo_fields[PHOTO_FIELDS] = {
    [FIELD_WIDTH] = {"Width (mm)", NULL, "Required", "Custom paper width in millimeters",
                     "Enter a paper width from 0.01 to 5080 mm, with at most two decimal places.",
                     1, 508000, FALSE, TRUE, TRUE},
    [FIELD_HEIGHT] = {"Height (mm)", NULL, "Required", "Custom paper height in millimeters",
                      "Enter a paper height from 0.01 to 5080 mm, with at most two decimal places.",
                      1, 508000, FALSE, TRUE, TRUE},
    [FIELD_MARGIN] = {"Margin (mm)", "--margin-mm", "Default", "Space on every side of the sheet in millimeters",
                      "Enter a margin from 0 to 2540 mm, with at most two decimal places.",
                      0, 254000, FALSE, FALSE, TRUE},
    [FIELD_DPI] = {"Resolution (DPI)", "--dpi", "No limit",
                   "Reduces photos above this resolution. Photos are never enlarged.",
                   "Enter a whole resolution from 1 to 9600 DPI, or leave it empty for no limit.",
                   100, 960000, TRUE, FALSE, FALSE},
    [FIELD_SOURCE] = {"Original size DPI", "--source-dpi", "72",
                      "Pixels per inch used to work out a photo's original size",
                      "Enter a whole number from 1 to 9600 for the original size DPI, or leave it empty for 72.",
                      100, 960000, TRUE, FALSE, FALSE},
    [FIELD_CROP] = {"Crop (pixels)", "--crop", "No crop",
                    "Part of the rotated photo to keep, as x,y,width,height from its top left. "
                    "Leave empty for no crop.",
                    "Enter the crop as x,y,width,height in whole pixels, for example 0,0,300,600. "
                    "Width and height must be at least 1. Leave it empty for no crop.",
                    0, 0, TRUE, FALSE, FALSE},
};

/* Returns hundredths, or -1 unless the text is plain digits with at most two decimal places. */
static int photo_number(const char *text, gboolean whole) {
    static const char digits[] = "0123456789";
    size_t length = strspn(text, digits);
    if (length < 1 || length > 4) return -1;
    int value = (int)g_ascii_strtoll(text, NULL, 10) * 100;
    text += length;
    if (!*text) return value;
    if (whole || *text != '.') return -1;
    text++;
    size_t places = strspn(text, digits);
    if (places < 1 || places > 2 || text[places]) return -1;
    return value + (text[0] - '0') * 10 + (places == 2 ? text[1] - '0' : 0);
}

static void photo_format(char out[PHOTO_TEXT], int value) {
    int fraction = value % 100;
    if (!fraction) g_snprintf(out, PHOTO_TEXT, "%d", value / 100);
    else if (fraction % 10 == 0) g_snprintf(out, PHOTO_TEXT, "%d.%d", value / 100, fraction / 10);
    else g_snprintf(out, PHOTO_TEXT, "%d.%02d", value / 100, fraction);
}

/* Accepts x,y,width,height, with optional spaces around each number. Writes nothing when not usable. */
static gboolean photo_parse_crop(char out[PHOTO_TEXT], const char *text) {
    guint64 part[4];
    for (int i = 0; i < 4; i++) {
        text += strspn(text, " ");
        size_t length = strspn(text, "0123456789");
        if (length < 1 || length > 10) return FALSE;
        part[i] = g_ascii_strtoull(text, NULL, 10);
        if (part[i] > G_MAXUINT32 || (i >= 2 && part[i] == 0)) return FALSE;
        text += length;
        text += strspn(text, " ");
        if (*text != (i < 3 ? ',' : '\0')) return FALSE;
        if (i < 3) text++;
    }
    g_snprintf(out, PHOTO_TEXT, "%u,%u,%u,%u", (guint)part[0], (guint)part[1], (guint)part[2], (guint)part[3]);
    return TRUE;
}

/* Stores one value in canonical form. Returns FALSE and stores nothing when it is not usable. */
static gboolean photo_parse_field(PhotoChoice *choice, int field, const char *text) {
    if (field == FIELD_CROP) return photo_parse_crop(choice->text[field], text);
    int value = photo_number(text, photo_fields[field].whole);
    if (value < photo_fields[field].low || value > photo_fields[field].high) return FALSE;
    photo_format(choice->text[field], value);
    return TRUE;
}

static void photo_append(GString *out, const char *flag, const char *value) {
    if (out->len) g_string_append_c(out, '\t');
    g_string_append(out, flag);
    if (value) g_string_append_printf(out, "\t%s", value);
}

/* Complete replacement list of tab-separated options. Empty when everything is at its default. */
static char *photo_text(const PhotoChoice *choice) {
    GString *out = g_string_new(NULL);
    int paper = choice->pick[PICK_PAPER];
    if (paper == PAPER_CUSTOM) {
        char *size = g_strdup_printf("%sx%smm", choice->text[FIELD_WIDTH], choice->text[FIELD_HEIGHT]);
        photo_append(out, photo_picks[PICK_PAPER].flag, size);
        g_free(size);
    }
    for (int i = 0; i < PHOTO_PICKS; i++) {
        const char *value = photo_picks[i].options[choice->pick[i]].value;
        if (value && (paper != PAPER_ORIGINAL || !photo_picks[i].layout))
            photo_append(out, photo_picks[i].flag, value);
    }
    for (int i = 0; i < PHOTO_FIELDS; i++) {
        if (photo_fields[i].flag && *choice->text[i] && (paper != PAPER_ORIGINAL || !photo_fields[i].layout))
            photo_append(out, photo_fields[i].flag, choice->text[i]);
    }
    if (choice->grayscale) photo_append(out, "--grayscale", NULL);
    return g_string_free(out, FALSE);
}

static gboolean photo_margin_fits(const PhotoChoice *choice) {
    static const int short_sides[] = {
        [PAPER_ORIGINAL] = 0, [PAPER_A4] = 21000, [PAPER_A3] = 29700, [PAPER_LETTER] = 21590, [PAPER_CUSTOM] = 0};
    int paper = choice->pick[PICK_PAPER], side = short_sides[paper];
    if (paper == PAPER_ORIGINAL || !*choice->text[FIELD_MARGIN]) return TRUE;
    if (paper == PAPER_CUSTOM)
        side = MIN(photo_number(choice->text[FIELD_WIDTH], FALSE), photo_number(choice->text[FIELD_HEIGHT], FALSE));
    return 2 * photo_number(choice->text[FIELD_MARGIN], FALSE) < side;
}

/* Reads one entry. An empty entry is usable unless the field is required. */
static gboolean photo_read_field(PhotoChoice *choice, int field) {
    char *text = g_strstrip(g_strdup(gtk_entry_get_text(GTK_ENTRY(photo.fields[field]))));
    gboolean usable = *text ? photo_parse_field(choice, field, text) : !photo_fields[field].required;
    g_free(text);
    return usable;
}

/* Remembers the settings in effect, for the next dialog and for photo_take_notice. */
static void photo_keep(const PhotoChoice *choice) {
    photo.applied = *choice;
}

/* The caller ends the status with the quality warning while it applies to photos in the document.
 * Shows that warning in ui.notice instead, and cuts it from the status so that it appears once. */
static void photo_take_notice(char *status) {
    gboolean warned = photo.applied.pick[PICK_PRESET] == PRESET_LOSSY && g_str_has_suffix(status, PHOTO_LOSSY_SUFFIX);
    if (warned) status[strlen(status) - strlen(PHOTO_LOSSY_SUFFIX)] = '\0';
    gtk_widget_set_visible(ui.notice, warned);
}

/* Returns NULL when usable. Otherwise returns the reason and the field to correct. */
static const char *photo_read(PhotoChoice *choice, PhotoField *wrong) {
    const char *error = NULL;
    memset(choice, 0, sizeof *choice);
    for (int i = 0; i < PHOTO_PICKS; i++)
        choice->pick[i] = MAX(0, gtk_combo_box_get_active(GTK_COMBO_BOX(photo.picks[i])));
    choice->grayscale = gtk_toggle_button_get_active(GTK_TOGGLE_BUTTON(photo.grayscale));
    for (int i = 0; i < PHOTO_FIELDS; i++) {
        /* A disabled field is not sent, so its text must not block Apply. */
        if (photo_read_field(choice, i) || error || !gtk_widget_get_sensitive(photo.fields[i])) continue;
        error = photo_fields[i].error;
        *wrong = (PhotoField)i;
    }
    if (error || photo_margin_fits(choice)) return error;
    *wrong = FIELD_MARGIN;
    return "The margin leaves no room for a photo on this paper. Enter a smaller margin.";
}

/* Matches enabled controls and the quality notice to the current picks. */
static void photo_refresh(void) {
    if (!ui.photo) return; /* Controls can still report changes while the dialog is destroyed. */
    int paper = gtk_combo_box_get_active(GTK_COMBO_BOX(photo.picks[PICK_PAPER]));
    gboolean lossy = gtk_combo_box_get_active(GTK_COMBO_BOX(photo.picks[PICK_PRESET])) == PRESET_LOSSY;
    for (int i = 0; i < PHOTO_PICKS; i++) {
        gboolean enabled = paper > PAPER_ORIGINAL || !photo_picks[i].layout;
        gtk_widget_set_sensitive(photo.picks[i], enabled);
        gtk_widget_set_sensitive(photo.pick_labels[i], enabled);
    }
    for (int i = 0; i < PHOTO_FIELDS; i++) {
        gboolean size = i == FIELD_WIDTH || i == FIELD_HEIGHT;
        gboolean enabled = size ? paper == PAPER_CUSTOM : paper > PAPER_ORIGINAL || !photo_fields[i].layout;
        gtk_widget_set_sensitive(photo.fields[i], enabled);
        gtk_widget_set_sensitive(photo.field_labels[i], enabled);
    }
    gtk_label_set_text(GTK_LABEL(photo.notice), lossy ? PHOTO_LOSSY_NOTICE : "");
    gtk_label_set_text(GTK_LABEL(photo.message), "");
}

static void photo_load(const PhotoChoice *choice) {
    for (int i = 0; i < PHOTO_PICKS; i++)
        gtk_combo_box_set_active(GTK_COMBO_BOX(photo.picks[i]), choice->pick[i]);
    for (int i = 0; i < PHOTO_FIELDS; i++) gtk_entry_set_text(GTK_ENTRY(photo.fields[i]), choice->text[i]);
    gtk_toggle_button_set_active(GTK_TOGGLE_BUTTON(photo.grayscale), choice->grayscale);
    photo_refresh();
}

static GtkWidget *photo_attach(GtkWidget *grid, int row, const char *text, GtkWidget *control) {
    GtkWidget *label = gtk_label_new(text);
    gtk_label_set_xalign(GTK_LABEL(label), 0);
    gtk_label_set_mnemonic_widget(GTK_LABEL(label), control); /* Also names the control for screen readers. */
    gtk_widget_set_hexpand(control, TRUE);
    gtk_grid_attach(GTK_GRID(grid), label, 0, row, 1, 1);
    gtk_grid_attach(GTK_GRID(grid), control, 1, row, 1, 1);
    return label;
}

static void photo_add_pick(GtkWidget *grid, int row, PhotoPick pick) {
    GtkWidget *combo = gtk_combo_box_text_new();
    for (int i = 0; i < PHOTO_OPTIONS && photo_picks[pick].options[i].label; i++)
        gtk_combo_box_text_append_text(GTK_COMBO_BOX_TEXT(combo), photo_picks[pick].options[i].label);
    style_combo_menu(combo);
    photo.picks[pick] = combo;
    photo.pick_labels[pick] = photo_attach(grid, row, photo_picks[pick].label, combo);
}

static void photo_add_field(GtkWidget *grid, int row, PhotoField field) {
    GtkWidget *entry = gtk_entry_new();
    /* No maximum length: GTK would cut off pasted text silently instead of letting Apply refuse it. */
    g_object_set(entry, "width-chars", field == FIELD_CROP ? 18 : 10, "activates-default", TRUE, "placeholder-text",
                 photo_fields[field].hint, "tooltip-text", photo_fields[field].tip, NULL);
    photo.fields[field] = entry;
    photo.field_labels[field] = photo_attach(grid, row, photo_fields[field].label, entry);
}

static GtkWidget *photo_add_grid(GtkWidget *row) {
    GtkWidget *grid = gtk_grid_new();
    g_object_set(grid, "row-spacing", BP_GAP, "column-spacing", 12, "valign", GTK_ALIGN_START, NULL);
    gtk_box_pack_start(GTK_BOX(row), grid, TRUE, TRUE, 0);
    return grid;
}

static GtkWidget *photo_notice_label(void) {
    GtkWidget *label = gtk_label_new("");
    gtk_label_set_xalign(GTK_LABEL(label), 0);
    style_class(label, "notice");
    atk_object_set_role(gtk_widget_get_accessible(label), ATK_ROLE_STATUSBAR);
    return label;
}

/* Page layout on the left, image options on the right, so Tab finishes one group before the next. */
static void photo_build(GtkWidget *content) {
    GtkWidget *row = gtk_box_new(GTK_ORIENTATION_HORIZONTAL, 24);
    GtkWidget *layout = photo_add_grid(row), *image = photo_add_grid(row);
    photo_add_pick(layout, 0, PICK_PAPER);
    photo_add_field(layout, 1, FIELD_WIDTH);
    photo_add_field(layout, 2, FIELD_HEIGHT);
    photo_add_pick(layout, 3, PICK_ORIENTATION);
    photo_add_field(layout, 4, FIELD_MARGIN);
    photo_add_pick(layout, 5, PICK_FIT);
    photo_add_pick(layout, 6, PICK_ALIGN);
    photo_add_pick(layout, 7, PICK_SHEET);
    photo_add_pick(image, 0, PICK_PRESET);
    photo.notice = photo_notice_label();
    gtk_grid_attach(GTK_GRID(image), photo.notice, 1, 1, 1, 1);
    photo_add_field(image, 2, FIELD_DPI);
    photo_add_field(image, 3, FIELD_SOURCE);
    photo_add_pick(image, 4, PICK_ROTATE);
    photo_add_field(image, 5, FIELD_CROP);
    /* Stays visible while typing, unlike placeholder text. */
    GtkWidget *format = gtk_label_new("x,y,width,height after rotation");
    gtk_label_set_xalign(GTK_LABEL(format), 0);
    gtk_grid_attach(GTK_GRID(image), format, 1, 6, 1, 1);
    photo.grayscale = gtk_check_button_new_with_label("Grayscale");
    gtk_grid_attach(GTK_GRID(image), photo.grayscale, 1, 7, 1, 1);
    photo.message = photo_notice_label();
    g_object_set(photo.message, "wrap", TRUE, "max-width-chars", 70, NULL);
    /* The border keeps focus rings clear of the scroll edge. The message and buttons stay outside the
     * scrolled part, and the reserved height covers them, the introduction and the title bar. */
    GdkRectangle area = style_work_area(ui.window);
    gtk_container_set_border_width(GTK_CONTAINER(row), BP_GAP);
    gtk_box_pack_start(GTK_BOX(content), style_scroller(row, area.width - 64, area.height - 256), TRUE, TRUE, 0);
    gtk_box_pack_start(GTK_BOX(content), photo.message, FALSE, FALSE, 0);
    /* Connect last because a refresh touches every control. */
    for (int i = 0; i < PHOTO_PICKS; i++) g_signal_connect(photo.picks[i], "changed", G_CALLBACK(photo_refresh), NULL);
    for (int i = 0; i < PHOTO_FIELDS; i++) g_signal_connect(photo.fields[i], "changed", G_CALLBACK(photo_refresh), NULL);
}

#endif
