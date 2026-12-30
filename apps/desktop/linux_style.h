/* Product stylesheet for the GTK workspace, built from the shared tokens. Included once, by linux.c. */
#ifndef BP_LINUX_STYLE_H
#define BP_LINUX_STYLE_H

#include <gtk/gtk.h>

#include "ui_tokens.h"

#define BP_PX(token) G_STRINGIFY(token) "px"
/* Content size, so padding and borders only ever add to the hit area. */
#define BP_HIT_CSS "min-height: " BP_PX(BP_HIT) "; min-width: " BP_PX(BP_HIT) ";"

static const char stylesheet[] =
    "@define-color bp_focus " BP_FOCUS_HEX ";"
    "@define-color bp_accent " BP_ACCENT_HEX ";"
    "@define-color bp_text " BP_TEXT_HEX ";"
    "@define-color bp_border " BP_BORDER_HEX ";"
    "@define-color bp_base " BP_BASE_HEX ";"
    "@define-color bp_surface " BP_SURFACE_HEX ";"
    "@define-color bp_action " BP_ACTION_HEX ";"
    "@define-color bp_disabled " BP_DISABLED_HEX ";"
    /* GTK looks this name up for entry placeholders. Its own default is too faint. */
    "@define-color placeholder_text_color " BP_MUTED_HEX ";"
    ".bp { background: @bp_base; color: @bp_text; }"
    ".bp * { transition: none; animation: none; }"
    ".bp .title { font-size: 18px; font-weight: bold; }"
    ".bp .notice { color: #8a3b00; font-weight: bold; }"

    ".bp button, .bp entry { border: 1px solid @bp_border; border-radius: " BP_PX(BP_RADIUS) ";"
    " background: @bp_action; color: @bp_text; box-shadow: none; text-shadow: none; padding: 0 12px; "
    BP_HIT_CSS " }"
    ".bp .compact button, .bp .compact entry { padding: 0 8px; }"
    ".bp .tight button { padding: 0 2px; }"
    /* As high as the scroll bar in the same row, with the borders. */
    ".bp .zoom button { min-height: 46px; padding: 0 8px; }"
    ".bp button:hover, .bp button:active, .bp button:checked { background: #dde1e6; }"
    ".bp button.primary { background: @bp_accent; border-color: @bp_accent; color: #ffffff; }"
    ".bp button.primary:hover, .bp button.primary:active { background: #164a8b; }"
    ".bp button:disabled, .bp entry:disabled { background: @bp_base; border-color: @bp_border;"
    " color: @bp_disabled; }"
    ".bp label:disabled, .bp cellview:disabled, .bp arrow:disabled { color: @bp_disabled; }"
    ".bp entry selection { background: @bp_accent; color: #ffffff; }"
    ".bp button:focus, .bp entry:focus { outline-style: none;"
    " box-shadow: 0 0 0 2px #ffffff, 0 0 0 4px @bp_focus; }"

    /* The title bar that GTK draws on Wayland. It is light in both modes, and its buttons stay small. */
    ".bp .titlebar { background: @bp_base; color: @bp_text; }"
    ".bp .titlebar button { min-width: 24px; min-height: 24px; padding: 4px; border-color: transparent;"
    " background: transparent; }"
    ".bp .titlebar button:hover, .bp .titlebar button:active { background: #dde1e6; }"
    ".bp .titlebar button:focus { box-shadow: inset 0 0 0 2px @bp_focus; }"

    ".bp checkbutton { " BP_HIT_CSS " }"
    ".bp checkbutton:focus { outline: 2px solid @bp_focus; outline-offset: -2px; }"
    ".bp check { min-width: 20px; min-height: 20px; border: 1px solid @bp_border;"
    " background: @bp_action; color: @bp_text; box-shadow: none; }"
    ".bp check:checked { background: @bp_accent; border-color: @bp_accent; color: #ffffff; }"

    /* The clear border widens the grab area to 48 pixels around a 16 pixel bar. */
    ".bp scrollbar { background: @bp_base; border: none; }"
    ".bp scrollbar slider { min-width: 16px; min-height: 16px; margin: 0; border: 16px solid transparent;"
    " border-radius: 24px; background: @bp_border; background-clip: padding-box; }"
    /* The bars of a zoomed page fill the 24 pixel margin of the preview. */
    ".bp overlay scrollbar { background: transparent; }"
    ".bp overlay scrollbar slider { min-width: 8px; min-height: 8px; border-width: 8px; }"
    ".bp overlay scrollbar.horizontal slider { min-width: 24px; }"
    ".bp overlay scrollbar.vertical slider { min-height: 24px; }"

    /* Menus and combo box lists open in their own windows, outside .bp. */
    "menu.bp-menu { background: @bp_surface; color: @bp_text; border: 1px solid @bp_border; }"
    "menu.bp-menu menuitem { padding: 0 12px; color: @bp_text; transition: none; " BP_HIT_CSS " }"
    "menu.bp-menu menuitem:hover { background: @bp_accent; color: #ffffff; }";

static void style_class(GtkWidget *widget, const char *name) {
    gtk_style_context_add_class(gtk_widget_get_style_context(widget), name);
}

/* A combo box only exposes its list through the accessible object. */
static void style_combo_menu(GtkWidget *combo) {
    AtkObject *popup = gtk_combo_box_get_popup_accessible(GTK_COMBO_BOX(combo));
    GtkWidget *menu = GTK_IS_ACCESSIBLE(popup) ? gtk_accessible_get_widget(GTK_ACCESSIBLE(popup)) : NULL;
    if (menu && GTK_IS_MENU(menu)) style_class(menu, "bp-menu");
}

/* Usable screen area around a window, or around the first monitor before the window is realized. */
static GdkRectangle style_work_area(GtkWidget *widget) {
    GdkRectangle area = {0, 0, 1024, 768};
    GdkDisplay *display = gtk_widget_get_display(widget);
    GdkWindow *window = gtk_widget_get_window(widget);
    GdkMonitor *monitor = window ? gdk_display_get_monitor_at_window(display, window)
                                 : gdk_display_get_primary_monitor(display);
    if (!monitor) monitor = gdk_display_get_monitor(display, 0);
    if (monitor) gdk_monitor_get_workarea(monitor, &area);
    return area;
}

/* Scrolls the child once it outgrows the given size, and keeps the focused control in view. */
static GtkWidget *style_scroller(GtkWidget *child, int max_width, int max_height) {
    GtkWidget *scroller = gtk_scrolled_window_new(NULL, NULL), *viewport = gtk_viewport_new(NULL, NULL);
    GtkScrolledWindow *scrolled = GTK_SCROLLED_WINDOW(scroller);
    gtk_viewport_set_shadow_type(GTK_VIEWPORT(viewport), GTK_SHADOW_NONE);
    gtk_container_add(GTK_CONTAINER(viewport), child);
    gtk_container_add(GTK_CONTAINER(scroller), viewport);
    gtk_container_set_focus_hadjustment(GTK_CONTAINER(viewport), gtk_scrolled_window_get_hadjustment(scrolled));
    gtk_container_set_focus_vadjustment(GTK_CONTAINER(viewport), gtk_scrolled_window_get_vadjustment(scrolled));
    /* Overlay scrollbars would cover the controls next to them. */
    g_object_set(scroller, "overlay-scrolling", FALSE, "propagate-natural-width", TRUE, "propagate-natural-height",
                 TRUE, "max-content-width", MAX(max_width, 240), "max-content-height", MAX(max_height, 120), NULL);
    return scroller;
}

#endif
