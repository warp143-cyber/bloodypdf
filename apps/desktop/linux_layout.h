/* Fits the workspace rows to narrow work areas and large system fonts. Included once, by linux.c. */
#ifndef BP_LINUX_LAYOUT_H
#define BP_LINUX_LAYOUT_H

#include "linux_actions.h"
#include "linux_style.h"

enum { SHORT_SPACE = BP_GAP / 2, ROW_PADDING = 4, FRAME_SIDES = 2, NARROW_ENTRY_CHARS = 7 };

/* On Wayland GDK reports the whole monitor as free, and GTK adds its own title bar to the size. Leave room for
 * that bar, the panels and a dock. GNOME also needs the window below 80% of the free area, or it maximizes it. */
static void layout_default_size(GdkRectangle area) {
    enum { DOCK_ROOM = 72, PANEL_ROOM = 64, TITLE_ROOM = 48 };
    if (strcmp(G_OBJECT_TYPE_NAME(gtk_widget_get_display(ui.window)), "GdkWaylandDisplay") == 0) {
        area.width -= DOCK_ROOM;
        area.height -= PANEL_ROOM + TITLE_ROOM;
    }
    gtk_window_set_default_size(GTK_WINDOW(ui.window), MIN(1000, area.width), MIN(760, area.height));
}

/* On a short display, reserve three lines for the saved sizes or a refusal.
 * The compact layout fits 96px thumbnails and three 17px lines in 450 logical pixels.
 * Give extra line height priority over thumbnail detail, leaving the main preview intact. */
static int layout_thumb_height(int height) {
    int lines = 0;
    PangoLayout *sample = gtk_widget_create_pango_layout(ui.window, "Ag\nAg\nAg");
    pango_layout_get_pixel_size(sample, NULL, &lines);
    g_object_unref(sample);
    return CLAMP(96 + (height - 450) - (lines - 3 * 17), 64, 128);
}

/* GTK reports 0 for hidden widgets, and the product font only applies inside the window.
 * Measure widgets once they are attached and visible. */
static int layout_width(GtkWidget *widget) {
    int width = 0;
    gtk_widget_get_preferred_width(widget, &width, NULL);
    return width;
}

/* Width left for a row after the outer margins and the side borders of the window frame. */
static int layout_room(GtkWidget *column) {
    int margins = 2 * (int)gtk_container_get_border_width(GTK_CONTAINER(column));
    int width = 0;
    gtk_window_get_default_size(GTK_WINDOW(ui.window), &width, NULL);
    return width - margins - FRAME_SIDES;
}

/* The window title already says the same as the heading, so the heading is the first to go.
 * With a wide font the size label then takes two lines. */
static void layout_fit_top(GtkWidget *top, GtkWidget *title, GtkWidget *label, int room) {
    gtk_widget_show_all(top);
    if (layout_width(top) <= room) return;
    gtk_widget_set_no_show_all(title, TRUE);
    gtk_widget_hide(title);
    if (layout_width(top) > room) gtk_entry_set_width_chars(GTK_ENTRY(ui.entry), NARROW_ENTRY_CHARS);
    if (layout_width(top) > room) gtk_label_set_line_wrap(GTK_LABEL(label), TRUE);
}

/* Shown only while the lossy preset is applied. */
static void layout_add_notice(GtkWidget *box, const char *text, guint padding) {
    ui.notice = gtk_label_new(text);
    style_class(ui.notice, "notice");
    gtk_widget_set_no_show_all(ui.notice, TRUE);
    gtk_box_pack_start(GTK_BOX(box), ui.notice, FALSE, FALSE, padding);
}

static void layout_wrap_labels(GtkWidget *widget, gpointer data) {
    if (GTK_IS_LABEL(widget)) g_object_set(widget, "wrap", TRUE, "justify", GTK_JUSTIFY_CENTER, NULL);
    else if (GTK_IS_CONTAINER(widget)) gtk_container_forall(GTK_CONTAINER(widget), layout_wrap_labels, data);
}

/* Puts the notice in the edit row when showing it there cannot widen the window. Otherwise leaves
 * ui.notice NULL, and layout_add_position places it in the status row.
 * Labels then take two lines whenever the window is too narrow for one. Large text also needs closer edges. */
static void layout_fit_edit(GtkWidget *edit, const char *notice, int room) {
    layout_add_notice(edit, notice, ROW_PADDING);
    gtk_widget_show_all(edit);
    gtk_widget_show(ui.notice);
    if (layout_width(edit) > room) style_class(edit, "compact");
    int required = layout_width(edit);
    gtk_widget_hide(ui.notice);
    if (required > room) {
        g_clear_pointer(&ui.notice, gtk_widget_destroy);
        layout_wrap_labels(edit, NULL);
        if (layout_width(edit) > room) style_class(edit, "tight");
    } else {
        /* Keep enough width for a later toggle if the user narrows the window. */
        gtk_widget_set_size_request(edit, required, -1);
    }
}

/* Adds the page position to the status row, below the notice if the edit row had no space for it.
 * The notice keeps its width reserved, so showing it does not rewrap the status. */
static void layout_add_position(GtkWidget *row, const char *notice) {
    if (ui.notice) {
        gtk_box_pack_end(GTK_BOX(row), ui.position, FALSE, FALSE, ROW_PADDING);
        return;
    }
    GtkWidget *slot = gtk_box_new(GTK_ORIENTATION_VERTICAL, SHORT_SPACE);
    gtk_box_pack_start(GTK_BOX(row), slot, FALSE, FALSE, ROW_PADDING);
    layout_add_notice(slot, notice, 0);
    gtk_box_pack_end(GTK_BOX(slot), ui.position, TRUE, FALSE, 0);
    gtk_widget_show(ui.notice);
    gtk_widget_set_size_request(slot, layout_width(ui.notice), -1);
    gtk_widget_hide(ui.notice);
}

#endif
