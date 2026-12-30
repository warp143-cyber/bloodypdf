/* Checks the title bar that GTK draws itself, as on a GNOME Wayland desktop: the product buttons and colors stay
 * out of it, and it can be read in light and dark mode. On Wayland it also checks that the workspace, restored
 * from its maximized state, fits the area that the desktop leaves free.
 *
 * Build as linux_shortcut.c, described in shortcuts.md. Run on a private X display, in both modes:
 *   GTK_CSD=1 GTK_THEME=Adwaita GDK_BACKEND=x11 xvfb-run -a -s "-screen 0 1440x960x24" "$out/linux_titlebar"
 *   GTK_CSD=1 GTK_THEME=Adwaita:dark GDK_BACKEND=x11 xvfb-run -a -s "-screen 0 1440x960x24" "$out/linux_titlebar"
 * Run in a test user's Wayland session with the free width and height, without panels and dock:
 *   "$out/linux_titlebar" 1213 768 */
#include <gdk/gdkx.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

#include "../../apps/desktop/linux.c"

enum { SETTLE_MS = 700, LARGEST_BAR = 50, LARGEST_BUTTON = 40, LIMIT_SECONDS = 30 };

static int checks, failures;
static const char *stage = "open";

/* Continues after a failure, so that one run reports every wrong part. */
static gboolean check(gboolean passed, const char *what) {
    checks++;
    if (passed) return TRUE;
    failures++;
    fprintf(stderr, "linux_titlebar: %s: failed: %s\n", stage, what);
    return FALSE;
}

static gboolean expired(gpointer data) {
    (void)data;
    fprintf(stderr, "linux_titlebar: %s: timed out\n", stage);
    exit(1);
    return G_SOURCE_REMOVE;
}

static void settle(void) {
    gint64 end = g_get_monotonic_time() + SETTLE_MS * G_TIME_SPAN_MILLISECOND;
    while (g_get_monotonic_time() < end)
        if (!gtk_main_iteration_do(FALSE)) g_usleep(1000);
}

static void keep_bar(GtkWidget *widget, gpointer data) {
    if (GTK_IS_HEADER_BAR(widget)) *(GtkWidget **)data = widget;
}

static GtkWidget *title_bar(GtkWidget *window) {
    GtkWidget *bar = NULL;
    gtk_container_forall(GTK_CONTAINER(window), keep_bar, &bar);
    return bar;
}

static double luminance(double red, double green, double blue) {
    const double part[] = {red, green, blue}, weight[] = {0.2126, 0.7152, 0.0722};
    double sum = 0;
    for (int i = 0; i < 3; i++)
        sum += weight[i] * (part[i] <= 0.04045 ? part[i] / 12.92 : pow((part[i] + 0.055) / 1.055, 2.4));
    return sum;
}

/* Reads the drawn background, because a theme may use a gradient instead of a color. */
static double background(GtkWidget *bar) {
    cairo_surface_t *surface = cairo_image_surface_create(CAIRO_FORMAT_RGB24, 100, 40);
    cairo_t *cr = cairo_create(surface);
    gtk_render_background(gtk_widget_get_style_context(bar), cr, 0, 0, 100, 40);
    cairo_destroy(cr);
    cairo_surface_flush(surface);
    const unsigned char *row = cairo_image_surface_get_data(surface) + 20 * cairo_image_surface_get_stride(surface);
    uint32_t ink = ((const uint32_t *)(const void *)row)[50];
    cairo_surface_destroy(surface);
    return luminance((ink >> 16 & 255) / 255.0, (ink >> 8 & 255) / 255.0, (ink & 255) / 255.0);
}

static void check_contrast(GtkWidget *widget, GtkWidget *bar, const char *what) {
    GtkStyleContext *context = gtk_widget_get_style_context(widget);
    GdkRGBA color;
    gtk_style_context_get_color(context, gtk_style_context_get_state(context), &color);
    double ink = luminance(color.red, color.green, color.blue), paper = background(bar);
    double contrast = (MAX(ink, paper) + 0.05) / (MIN(ink, paper) + 0.05);
    if (!check(contrast >= 4.5, what)) fprintf(stderr, "  the contrast is %.1f, at least 4.5 needed\n", contrast);
}

static void check_part(GtkWidget *widget, gpointer bar) {
    if (!gtk_widget_get_mapped(widget)) return;
    if (GTK_IS_LABEL(widget)) check_contrast(widget, bar, "the title can be read");
    if (GTK_IS_BUTTON(widget)) {
        int width = gtk_widget_get_allocated_width(widget), height = gtk_widget_get_allocated_height(widget);
        if (!check(width <= LARGEST_BUTTON && height <= LARGEST_BUTTON, "a title bar button is small"))
            fprintf(stderr, "  it is %dx%d\n", width, height);
        check_contrast(widget, bar, "a title bar button can be seen");
    }
    if (GTK_IS_CONTAINER(widget)) gtk_container_forall(GTK_CONTAINER(widget), check_part, bar);
}

static void check_bar(GtkWidget *window, const char *active, const char *inactive) {
    stage = active;
    settle();
    if (!check(window && gtk_widget_get_mapped(window), "the window opens")) return;
    GtkWidget *bar = title_bar(window);
    if (!check(bar && gtk_widget_get_mapped(bar), "GTK draws the title bar, set GTK_CSD=1")) return;
    int height = gtk_widget_get_allocated_height(bar);
    if (!check(height <= LARGEST_BAR, "the title bar is low")) fprintf(stderr, "  it is %d high\n", height);
    /* Set directly, so that no window manager or second window is needed. */
    gtk_widget_unset_state_flags(window, GTK_STATE_FLAG_BACKDROP);
    gtk_container_forall(GTK_CONTAINER(bar), check_part, bar);
    stage = inactive;
    gtk_widget_set_state_flags(window, GTK_STATE_FLAG_BACKDROP, FALSE);
    gtk_container_forall(GTK_CONTAINER(bar), check_part, bar);
}

/* GNOME maximizes a new window that covers most of the free area. */
static void check_restored(int free_width, int free_height) {
    int width = 0, height = 0;
    stage = "restored window";
    gboolean maximized = gtk_window_is_maximized(GTK_WINDOW(ui.window));
    gtk_window_unmaximize(GTK_WINDOW(ui.window));
    settle();
    check(!gtk_window_is_maximized(GTK_WINDOW(ui.window)), "the window can be restored");
    gtk_window_get_size(GTK_WINDOW(ui.window), &width, &height); /* Without the title bar. */
    height += gtk_widget_get_allocated_height(title_bar(ui.window));
    printf("linux_titlebar: opened %s, restored to %dx%d, %dx%d is free\n", maximized ? "maximized" : "normal",
           width, height, free_width, free_height);
    check(width <= free_width && height <= free_height, "the window and its title bar fit the free area");
    if (free_width >= 1800 && free_height >= 1000) check(width == 1000, "a large display keeps the normal width");
}

static void announce(GdkWindow *window, const char *name, const char *type, gconstpointer value) {
    gdk_property_change(window, gdk_atom_intern(name, FALSE), gdk_atom_intern(type, FALSE), 32, GDK_PROP_MODE_REPLACE,
                        value, 1);
}

/* On X11 GTK draws its own title bar only when a compositor and a window manager with frame support are announced.
 * The private display has neither. */
static void announce_desktop(void) {
    GtkWidget *owner = gtk_invisible_new();
    gtk_widget_realize(owner);
    GdkWindow *window = gtk_widget_get_window(owner), *root = gdk_get_default_root_window();
    gulong id = gdk_x11_window_get_xid(window);
    GdkAtom frames = gdk_atom_intern("_GTK_FRAME_EXTENTS", FALSE);
    gdk_selection_owner_set(window, gdk_atom_intern("_NET_WM_CM_S0", FALSE), 0, FALSE);
    announce(window, "_NET_SUPPORTING_WM_CHECK", "WINDOW", &id);
    announce(root, "_NET_SUPPORTING_WM_CHECK", "WINDOW", &id);
    announce(root, "_NET_SUPPORTED", "ATOM", &frames);
    settle();
}

int main(int argc, char **argv) {
    if (!check(gtk_init_check(NULL, NULL), "a display is available")) return 1;
    if (argc != 3) announce_desktop();
    if (!check(bp_ui_open() == 1, "the workspace opens")) return 1;
    guint limit = g_timeout_add_seconds(LIMIT_SECONDS, expired, NULL);
    int width = 0, height = 0;
    gtk_window_get_default_size(GTK_WINDOW(ui.window), &width, &height);
    if (argc != 3) check(width == 1000 && height == 760, "an X11 display keeps the normal size");
    check_bar(ui.window, "active workspace", "inactive workspace");
    if (argc == 3 && title_bar(ui.window)) check_restored(atoi(argv[1]), atoi(argv[2]));
    bp_ui_update(1, 0, CAN_SAVE, NULL, 0);
    open_page_crop();
    check_bar(ui.photo, "active crop dialog", "inactive crop dialog");
    close_dialog();
    open_photo_settings();
    check_bar(ui.photo, "active photo settings", "inactive photo settings");
    close_dialog();
    g_source_remove(limit);
    bp_ui_close();
    printf("linux_titlebar: %d checks, %d failed\n", checks, failures);
    return failures ? 1 : 0;
}
