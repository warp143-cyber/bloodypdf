/* Modal photo settings dialog for the GTK workspace. Included once, by linux.c. */
#ifndef BP_LINUX_PHOTO_H
#define BP_LINUX_PHOTO_H

#include "linux_actions.h"
#include "linux_photo_controls.h"

enum { PHOTO_RESET = 1 };

/* Keeps the dialog open with its values when something needs correcting. */
static void apply_photo_settings(void) {
    PhotoChoice choice;
    PhotoField wrong = FIELD_WIDTH;
    const char *error = photo_read(&choice, &wrong);
    if (error) {
        gtk_label_set_text(GTK_LABEL(photo.message), error);
        gtk_widget_grab_focus(photo.fields[wrong]);
        return;
    }
    char *text = photo_text(&choice);
    photo_keep(&choice);
    close_dialog();
    enqueue(EV_PHOTO, 0, 0, text);
    g_free(text);
}

/* Escape and the window close button arrive here as GTK_RESPONSE_DELETE_EVENT. */
static void photo_response(GtkDialog *dialog, int response, gpointer data) {
    static const PhotoChoice defaults = {{0}, FALSE, {{0}}};
    (void)dialog, (void)data;
    if (response == GTK_RESPONSE_ACCEPT) {
        apply_photo_settings();
    } else if (response == PHOTO_RESET) {
        photo_load(&defaults);
        gtk_widget_grab_focus(photo.picks[PICK_PAPER]);
    } else {
        close_dialog();
    }
}

/* GtkDialog resets this spacing from the theme on every style update, so raise it again each time. */
static void keep_action_gap(GtkBox *actions, GParamSpec *spec, gpointer data) {
    (void)spec, (void)data;
    if (gtk_box_get_spacing(actions) < BP_GAP) gtk_box_set_spacing(actions, BP_GAP);
}

static void open_photo_settings(void) {
    if (ui.dialog || ui.photo || ui.saving) return;
    if (ui.painting || !g_queue_is_empty(&ui.queue)) {
        set_status("Wait for the current work to finish, then open Photo settings.");
        return;
    }
    ui.photo = gtk_dialog_new_with_buttons(
        "Photo settings", GTK_WINDOW(ui.window), GTK_DIALOG_MODAL | GTK_DIALOG_DESTROY_WITH_PARENT,
        "Reset", PHOTO_RESET, "Cancel", GTK_RESPONSE_CANCEL, "Apply", GTK_RESPONSE_ACCEPT, NULL);
    GtkDialog *dialog = GTK_DIALOG(ui.photo);
    GtkWidget *content = gtk_dialog_get_content_area(dialog);
    GtkWidget *apply = gtk_dialog_get_widget_for_response(dialog, GTK_RESPONSE_ACCEPT);
    GtkWidget *intro = gtk_label_new("These settings apply to every photo. PDF pages are not changed.");
    style_class(ui.photo, "bp");
    style_class(apply, "primary");
    GtkWidget *actions = gtk_widget_get_parent(apply);
    if (GTK_IS_BOX(actions)) {
        g_signal_connect(actions, "notify::spacing", G_CALLBACK(keep_action_gap), NULL);
        gtk_box_set_spacing(GTK_BOX(actions), BP_GAP);
    }
    gtk_container_set_border_width(GTK_CONTAINER(ui.photo), BP_MARGIN);
    gtk_box_set_spacing(GTK_BOX(content), 12);
    g_object_set(intro, "xalign", 0.0, "wrap", TRUE, NULL);
    gtk_box_pack_start(GTK_BOX(content), intro, FALSE, FALSE, 0);
    photo_build(content);
    photo_load(&photo.applied);
    gtk_dialog_set_default_response(dialog, GTK_RESPONSE_ACCEPT);
    g_signal_connect(ui.photo, "response", G_CALLBACK(photo_response), NULL);
    gtk_widget_show_all(ui.photo);
    guard_dialog();
    gtk_widget_grab_focus(photo.picks[PICK_PAPER]);
}

#include "linux_photo_sync.h"

#endif
