/* Restores the photo settings the caller has in effect, such as after undo. Included once, by linux_photo.h. */
#ifndef BP_LINUX_PHOTO_SYNC_H
#define BP_LINUX_PHOTO_SYNC_H

#include <stdint.h>
#include <string.h>

#include "linux_photo_controls.h"

/* Every option has one slot: the picks, then the fields, then grayscale. */
enum { SLOT_GRAYSCALE = PHOTO_PICKS + PHOTO_FIELDS, PHOTO_SYNC_LIMIT = 1024 };

/* Names of the first options, which the form itself leaves out. */
static const char *const photo_default_names[PHOTO_PICKS] = {
    [PICK_ORIENTATION] = "auto", [PICK_FIT] = "fit", [PICK_ALIGN] = "center", [PICK_SHEET] = "1", [PICK_ROTATE] = "0"};

static int photo_sync_slot(const char *flag) {
    for (int i = 0; i < PHOTO_PICKS; i++)
        if (strcmp(flag, photo_picks[i].flag) == 0) return i;
    for (int i = 0; i < PHOTO_FIELDS; i++)
        if (g_strcmp0(flag, photo_fields[i].flag) == 0) return PHOTO_PICKS + i;
    return strcmp(flag, "--grayscale") == 0 ? SLOT_GRAYSCALE : -1;
}

static gboolean photo_sync_custom(PhotoChoice *choice, const char *value) {
    if (!g_str_has_suffix(value, "mm")) return FALSE;
    char *size = g_strndup(value, strlen(value) - 2);
    char **sides = g_strsplit(size, "x", 3);
    gboolean usable = g_strv_length(sides) == 2 && photo_parse_field(choice, FIELD_WIDTH, sides[0]) &&
                      photo_parse_field(choice, FIELD_HEIGHT, sides[1]);
    if (usable) choice->pick[PICK_PAPER] = PAPER_CUSTOM;
    g_strfreev(sides);
    g_free(size);
    return usable;
}

static gboolean photo_sync_value(PhotoChoice *choice, int slot, const char *value) {
    if (slot >= PHOTO_PICKS) return photo_parse_field(choice, slot - PHOTO_PICKS, value);
    if (g_strcmp0(value, photo_default_names[slot]) == 0) return TRUE; /* The choice starts at the defaults. */
    for (int i = 0; i < PHOTO_OPTIONS; i++) {
        if (g_strcmp0(value, photo_picks[slot].options[i].value) != 0) continue;
        choice->pick[slot] = i;
        return TRUE;
    }
    return slot == PICK_PAPER && photo_sync_custom(choice, value);
}

/* Fills a zeroed choice. Returns FALSE for an unknown, repeated, incomplete or malformed option. */
static gboolean photo_sync_parse(PhotoChoice *choice, const char *text) {
    char **parts = g_strsplit(text, "\t", -1);
    gboolean usable = TRUE, layout = FALSE;
    guint seen = 0;
    for (int i = 0; usable && parts[i]; i++) {
        int slot = photo_sync_slot(parts[i]);
        usable = slot >= 0 && !(seen & (1u << slot));
        if (!usable) break;
        seen |= 1u << slot;
        if (slot == SLOT_GRAYSCALE) {
            choice->grayscale = TRUE;
            continue;
        }
        layout = layout || (slot < PHOTO_PICKS ? photo_picks[slot].layout : photo_fields[slot - PHOTO_PICKS].layout);
        usable = parts[i + 1] && photo_sync_value(choice, slot, parts[i + 1]);
        i++;
    }
    /* A layout option without a paper means A4, as on the command line. */
    if (layout && choice->pick[PICK_PAPER] == PAPER_ORIGINAL) choice->pick[PICK_PAPER] = PAPER_A4;
    g_strfreev(parts);
    return usable;
}

/* Call with the complete options for each new page state. Takes n bytes of the same tab-separated text that
 * EV_PHOTO sends, without a terminator. Empty text restores the defaults. Unusable text changes nothing.
 * Queues no event and leaves an open dialog alone. */
void bp_ui_photo_options(const uint8_t *text, size_t n) {
    PhotoChoice choice;
    if (!ui.window) return;
    memset(&choice, 0, sizeof choice);
    if (!text || !n) {
        photo_keep(&choice);
        return;
    }
    gboolean usable = n <= PHOTO_SYNC_LIMIT && !memchr(text, 0, n);
    if (usable) {
        char *options = g_strndup((const char *)text, n), *current = photo_text(&photo.applied);
        /* Unchanged options keep values typed in fields that are disabled and therefore not sent. */
        if (strcmp(options, current) == 0) choice = photo.applied;
        else usable = photo_sync_parse(&choice, options);
        g_free(current);
        g_free(options);
    }
    if (usable) photo_keep(&choice);
    else g_warning("Photo settings from the caller were not understood, so the previous ones are still shown.");
}

#endif
