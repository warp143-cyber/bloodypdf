/* Modal Crop page dialog for the GTK workspace. Included once, by linux.c. */
#ifndef BP_LINUX_PAGE_CROP_H
#define BP_LINUX_PAGE_CROP_H

#include "linux_actions.h"
#include "linux_photo.h"

enum { CROP_WHOLE = 1, CROP_EDGES = 4 };

static struct {
    GtkWidget *edges[CROP_EDGES];
    uint64_t page; /* Selected when the dialog opened. */
} crop;

/* The amounts as typed, separated by commas. A blank edge counts as 0. The caller checks the rest. */
static char *crop_text(void) {
    GString *out = g_string_new(NULL);
    for (int i = 0; i < CROP_EDGES; i++) {
        const char *text = gtk_entry_get_text(GTK_ENTRY(crop.edges[i]));
        if (i) g_string_append_c(out, ',');
        g_string_append(out, text[strspn(text, " \t")] ? text : "0");
    }
    return g_string_free(out, FALSE);
}

/* Escape and the window close button arrive here as GTK_RESPONSE_DELETE_EVENT. */
static void crop_response(GtkDialog *dialog, int response, gpointer data) {
    (void)dialog, (void)data;
    char *text = response == GTK_RESPONSE_ACCEPT ? crop_text() : NULL;
    close_dialog();
    /* Empty text shows the whole page again. */
    if (text || response == CROP_WHOLE) enqueue(EV_CROP, crop.page, 0, text);
    g_free(text);
}

/* Two rows of two, so Tab follows the order of the names. */
static GtkWidget *crop_fields(void) {
    static const char *const names[CROP_EDGES] = {"Left", "Top", "Right", "Bottom"};
    GtkWidget *grid = gtk_grid_new();
    g_object_set(grid, "row-spacing", BP_GAP, "column-spacing", 12, NULL);
    for (int i = 0; i < CROP_EDGES; i++) {
        GtkWidget *label = gtk_label_new(names[i]), *entry = gtk_entry_new();
        gtk_label_set_xalign(GTK_LABEL(label), 0);
        gtk_label_set_mnemonic_widget(GTK_LABEL(label), entry); /* Also names the field for screen readers. */
        g_object_set(entry, "text", "0", "width-chars", 8, "activates-default", TRUE, "hexpand", TRUE, NULL);
        gtk_grid_attach(GTK_GRID(grid), label, i % 2 * 2, i / 2, 1, 1);
        gtk_grid_attach(GTK_GRID(grid), entry, i % 2 * 2 + 1, i / 2, 1, 1);
        crop.edges[i] = entry;
    }
    return grid;
}

/* The dialog takes the place of Photo settings in ui.photo, so only one can be open, the key that opened
 * it is ignored until released, and close_dialog closes it. */
static void open_page_crop(void) {
    if (ui.dialog || ui.photo || ui.saving) return;
    if (!g_queue_is_empty(&ui.queue)) {
        set_status("Wait for the current work to finish, then select the page to crop.");
        return;
    }
    crop.page = (uint64_t)view.selected;
    ui.photo = gtk_dialog_new_with_buttons(
        "Crop page", GTK_WINDOW(ui.window), GTK_DIALOG_MODAL | GTK_DIALOG_DESTROY_WITH_PARENT,
        "Show whole page", CROP_WHOLE, "Cancel", GTK_RESPONSE_CANCEL, "Crop", GTK_RESPONSE_ACCEPT, NULL);
    GtkDialog *dialog = GTK_DIALOG(ui.photo);
    GtkWidget *content = gtk_dialog_get_content_area(dialog);
    GtkWidget *accept = gtk_dialog_get_widget_for_response(dialog, GTK_RESPONSE_ACCEPT);
    GtkWidget *actions = gtk_widget_get_parent(accept);
    GtkWidget *intro = gtk_label_new("Hide this much from each edge, in points (72 points = 1 inch). "
                                     "The hidden part stays in the file.");
    style_class(ui.photo, "bp");
    style_class(accept, "primary");
    if (GTK_IS_BOX(actions)) {
        g_signal_connect(actions, "notify::spacing", G_CALLBACK(keep_action_gap), NULL);
        gtk_box_set_spacing(GTK_BOX(actions), BP_GAP);
    }
    gtk_container_set_border_width(GTK_CONTAINER(ui.photo), BP_MARGIN);
    gtk_box_set_spacing(GTK_BOX(content), 12);
    g_object_set(intro, "xalign", 0.0, "wrap", TRUE, "max-width-chars", 50, NULL);
    gtk_box_pack_start(GTK_BOX(content), intro, FALSE, FALSE, 0);
    gtk_box_pack_start(GTK_BOX(content), crop_fields(), FALSE, FALSE, 0);
    gtk_dialog_set_default_response(dialog, GTK_RESPONSE_ACCEPT);
    g_signal_connect(ui.photo, "response", G_CALLBACK(crop_response), NULL);
    gtk_widget_show_all(ui.photo);
    guard_dialog();
    gtk_widget_grab_focus(crop.edges[0]);
}

#endif
