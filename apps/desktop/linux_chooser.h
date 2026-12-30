/* Key guard for dialogs, and the fit of GTK's own file chooser to small work areas.
 * Included once, by linux_actions.h after it defines ui. */
#ifndef BP_LINUX_CHOOSER_H
#define BP_LINUX_CHOOSER_H

#include "linux_style.h"

enum {
    CHOOSER_ENTRY_CHARS = 40,
    CHOOSER_FRAME_WIDTH = 8, CHOOSER_FRAME_HEIGHT = 26, /* Room left for the window frame. */
    CHOOSER_SIDEBAR_SHARE = 3 /* The sidebar gets at most one part in this many of the width. */
};

/* GTK's hidden search field sets the chooser's minimum width. Only the requested width shrinks, so the
 * field still accepts text of any length. Also a "set-focus" handler, where entry may be NULL. */
static void fit_entry(GtkWindow *window, GtkWidget *entry, gpointer data) {
    (void)window, (void)data;
    if (GTK_IS_ENTRY(entry) && gtk_entry_get_width_chars(GTK_ENTRY(entry)) > CHOOSER_ENTRY_CHARS)
        gtk_entry_set_width_chars(GTK_ENTRY(entry), CHOOSER_ENTRY_CHARS);
}

/* GTK adds the current folder to the sidebar later, and a long name would widen the chooser again.
 * Fix the width now and let longer rows scroll. */
static void fit_sidebar(GtkWidget *sidebar, int max_width) {
    GtkScrolledWindow *scrolled = GTK_SCROLLED_WINDOW(sidebar);
    int width, height;
    gtk_widget_get_preferred_width(sidebar, &width, NULL);
    gtk_widget_get_size_request(sidebar, NULL, &height);
    gtk_scrolled_window_set_policy(scrolled, GTK_POLICY_AUTOMATIC, GTK_POLICY_AUTOMATIC);
    gtk_scrolled_window_set_overlay_scrolling(scrolled, FALSE);
    gtk_widget_set_size_request(sidebar, MIN(width, max_width), height);
}

/* The data is the largest sidebar width. */
static void fit_chooser_child(GtkWidget *widget, gpointer data) {
    fit_entry(NULL, widget, NULL);
    if (GTK_IS_PLACES_SIDEBAR(widget)) fit_sidebar(widget, GPOINTER_TO_INT(data));
    if (GTK_IS_CONTAINER(widget)) gtk_container_forall(GTK_CONTAINER(widget), fit_chooser_child, data);
}

/* GTK fills the folder path after opening. A single long component can push the action
 * buttons off screen. Shorten only its display label and keep the underlying name intact. */
static void fit_folder_label(GtkWidget *widget, gpointer data) {
    fit_entry(NULL, widget, NULL);
    /* A later Places entry can widen a chooser that fitted when it opened. */
    if (GTK_IS_PLACES_SIDEBAR(widget)) fit_sidebar(widget, GPOINTER_TO_INT(data));
    if (GTK_IS_LABEL(widget) && gtk_widget_get_ancestor(widget, GTK_TYPE_TOGGLE_BUTTON)) {
        int width;
        gtk_widget_get_preferred_width(widget, &width, NULL);
        if (width > GPOINTER_TO_INT(data)) {
            gtk_label_set_ellipsize(GTK_LABEL(widget), PANGO_ELLIPSIZE_MIDDLE);
            gtk_widget_set_size_request(widget, GPOINTER_TO_INT(data), -1);
        }
    }
    if (GTK_IS_CONTAINER(widget)) gtk_container_forall(GTK_CONTAINER(widget), fit_folder_label, data);
}

static void fit_loaded_path(GtkContainer *dialog, gpointer data) {
    int minimum, room = GPOINTER_TO_INT(data);
    gtk_widget_get_preferred_width(GTK_WIDGET(dialog), &minimum, NULL);
    if (minimum > room)
        fit_folder_label(GTK_WIDGET(dialog), GINT_TO_POINTER(room / CHOOSER_SIDEBAR_SHARE));
}

/* Large text can make the chooser wider than the screen, which cuts off its buttons. A chooser that
 * already fits is left alone. */
static void fit_chooser(GtkWidget *dialog) {
    static const int responses[] = {GTK_RESPONSE_ACCEPT, GTK_RESPONSE_CANCEL};
    GdkRectangle area = style_work_area(dialog);
    int room = area.width - CHOOSER_FRAME_WIDTH, max_height = area.height - CHOOSER_FRAME_HEIGHT;
    int minimum, width, height;
    gtk_widget_get_preferred_width(dialog, &minimum, NULL);
    if (room <= 0 || max_height <= 0) return;
    g_signal_connect(dialog, "check-resize", G_CALLBACK(fit_loaded_path), GINT_TO_POINTER(room));
    /* Ctrl+L creates the location field on demand and then focuses it. */
    g_signal_connect(dialog, "set-focus", G_CALLBACK(fit_entry), NULL);
    gtk_window_get_size(GTK_WINDOW(dialog), &width, &height);
    if (minimum <= room && width <= room && height <= max_height) return;
    if (minimum > room) {
        fit_chooser_child(dialog, GINT_TO_POINTER(room / CHOOSER_SIDEBAR_SHARE));
        for (guint i = 0; i < G_N_ELEMENTS(responses); i++) {
            GtkWidget *button = gtk_dialog_get_widget_for_response(GTK_DIALOG(dialog), responses[i]);
            if (button) gtk_widget_set_size_request(button, -1, BP_HIT);
        }
        width = room;
    }
    width = MIN(width, room);
    height = MIN(height, max_height);
    gtk_window_resize(GTK_WINDOW(dialog), width, height);
    /* Metacity can keep the off-screen origin of the original oversized dialog after a resize. */
    gtk_window_move(GTK_WINDOW(dialog), area.x + (room - width) / 2, area.y + (max_height - height) / 2);
}

/* The key that opened a dialog must be released before the dialog reacts to it. */
static gboolean opener_press(GtkWidget *dialog, GdkEventKey *event, gpointer data) {
    (void)dialog, (void)data;
    return ui.opener != 0 && event->hardware_keycode == ui.opener;
}

static gboolean release_button(gpointer button) {
    GdkEventKey release = {.type = GDK_KEY_RELEASE};
    /* Called directly, so that track_key does not see a key released. */
    GTK_WIDGET_GET_CLASS(button)->key_release_event(button, &release);
    return G_SOURCE_REMOVE;
}

/* GTK holds a button activated by Return in the location field for 250 ms before clicking it, and does so
 * twice for a typed file. Release it early, but only after GTK has finished using the chooser. */
static void shorten_hold(GtkWidget *button, gpointer dialog) {
    if (GTK_IS_ENTRY(gtk_window_get_focus(dialog)))
        g_idle_add_full(G_PRIORITY_HIGH, release_button, g_object_ref(button), g_object_unref);
}

/* With a portal, GTK's chooser exists but stays unmapped. */
static gboolean is_shown_chooser(GtkWidget *window) {
    return GTK_IS_FILE_CHOOSER_DIALOG(window) && gtk_widget_get_mapped(window) &&
           gtk_window_get_transient_for(GTK_WINDOW(window)) == GTK_WINDOW(ui.window);
}

/* Call right after showing a dialog, before the main loop runs. GTK's own file chooser is a window of this
 * program. A desktop portal shows its chooser in another process, which these handlers never see. */
static void guard_dialog(void) {
    GdkEvent *event = gtk_get_current_event(); /* NULL when a held button key fires from its timer. */
    gboolean keyboard = !event || event->type == GDK_KEY_PRESS || event->type == GDK_KEY_RELEASE;
    if (event) gdk_event_free(event);
    ui.opener = keyboard ? ui.down : 0;
    GList *windows = gtk_window_list_toplevels();
    for (GList *item = windows; item; item = item->next) {
        GtkWidget *window = item->data;
        if (is_shown_chooser(window)) {
            fit_chooser(window); /* Also when opened with the mouse. */
            if (gtk_file_chooser_get_action(GTK_FILE_CHOOSER(window)) == GTK_FILE_CHOOSER_ACTION_OPEN)
                g_signal_connect(gtk_dialog_get_widget_for_response(GTK_DIALOG(window), GTK_RESPONSE_ACCEPT),
                                 "activate", G_CALLBACK(shorten_hold), window);
        }
        if (ui.opener && (window == ui.photo || GTK_IS_FILE_CHOOSER_DIALOG(window)))
            g_signal_connect(window, "key-press-event", G_CALLBACK(opener_press), NULL);
    }
    g_list_free(windows);
}

#endif
