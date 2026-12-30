/* Checks that the action buttons of GTK's own file chooser stay on narrow displays, and that Ctrl+L, a held
 * opening key and Escape still work there. Also checks that a typed path is accepted at once. The desktop
 * portal is switched off, because its chooser belongs to another process. The chooser sees a private home and
 * folder. The only file chosen is an empty one made for the typed path. Nothing is read or saved.
 *
 * Set BLOODYPDF_LINUX_PDFIUM to the application's libpdfium.so. Build from the repository root:
 *   out="$(mktemp -d)"
 *   cp "$BLOODYPDF_LINUX_PDFIUM" "$out/libpdfium.so"
 *   cc -Wall -Wextra tests/fixtures/linux_chooser.c -o "$out/linux_chooser" \
 *      apps/desktop/linux_pdfium.c $(pkg-config --cflags --libs gtk+-3.0) -lm -ldl
 * Run with Xfwm4 on a private X display. Apply the scale to GTK in the test client only.
 *   run='GDK_SCALE=1 GDK_DPI_SCALE=1 xfwm4 --compositor=off & wm=$!
 *        sleep 0.8; kill -0 "$wm" || exit 1; "$@"; code=$?; kill "$wm"; exit "$code"'
 *   GDK_BACKEND=x11 GDK_SCALE=2 GDK_DPI_SCALE=1.5 xvfb-run -a -s "-screen 0 1600x900x24" \
 *      dbus-run-session -- sh -c "$run" sh "$out/linux_chooser" 800 450 narrow
 *   GDK_BACKEND=x11 GDK_SCALE=1 xvfb-run -a -s "-screen 0 1440x960x24" \
 *      dbus-run-session -- sh -c "$run" sh "$out/linux_chooser" 1440 960 wide
 *   GDK_BACKEND=x11 GDK_SCALE=2 GDK_DPI_SCALE=1.75 xvfb-run -a -s "-screen 0 2000x1200x24" \
 *      dbus-run-session -- sh -c "$run" sh "$out/linux_chooser" 1000 600 wide
 * The numbers are the expected logical work area. "narrow" is for displays the stock chooser does not fit. It
 * also requires enlarged text and full input height on both buttons. */
#include <glib/gstdio.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#include "../../apps/desktop/linux.c"

enum { TARGET = 48, REPEATS = 3, ESCAPES = 2, NORMAL_DPI = 96 };
enum { GTK_HOLD_MS = 250 }; /* How long GTK holds a button activated by a key. */
enum { SETTLE_MS = 700, WAIT_MS = 3000, KEY_MS = 300, LIMIT_SECONDS = 60 };

/* Outside the home folder, so that GTK adds this long name to the sidebar. */
/* An unbroken word forces both the folder button and the late Places entry to fit. */
#define WIDE_WORD "WWWWWWWWWWWWWWWWWWWWWWWWWWWWWWWW"
#define LONG_FOLDER "Archive " WIDE_WORD WIDE_WORD WIDE_WORD WIDE_WORD WIDE_WORD

typedef struct {
    const char *name, *startup, *accept;
    Command command;
    gboolean location; /* Also open the location field with Ctrl+L. */
    gboolean held;     /* Return is still held from before the chooser opened. */
} Case;

typedef gboolean (*Condition)(void);

static int checks, failures;
static const char *stage = "open";
static gboolean narrow;

/* Continues after a failure, so that one run reports every button that does not fit. */
static gboolean check(gboolean passed, const char *what) {
    checks++;
    if (passed) return TRUE;
    failures++;
    fprintf(stderr, "linux_chooser: %s: failed: %s\n", stage, what);
    return FALSE;
}

static gboolean expired(gpointer data) {
    (void)data;
    fprintf(stderr, "linux_chooser: %s: timed out\n", stage);
    exit(1);
    return G_SOURCE_REMOVE;
}

/* Runs the main loop for the given time, or until the condition holds when one is given. */
static gboolean wait_until(Condition done, int milliseconds) {
    gint64 deadline = g_get_monotonic_time() + (gint64)milliseconds * G_TIME_SPAN_MILLISECOND;
    while (g_get_monotonic_time() < deadline) {
        if (done && done()) return TRUE;
        if (!gtk_main_iteration_do(FALSE)) g_usleep(1000);
    }
    return done && done();
}

static gboolean has_window_manager(void) {
    GdkAtom type = GDK_NONE;
    int format = 0, length = 0;
    guchar *data = NULL;
    gboolean found = gdk_property_get(gdk_get_default_root_window(),
                                      gdk_atom_intern_static_string("_NET_SUPPORTING_WM_CHECK"), GDK_NONE, 0, 4, FALSE,
                                      &type, &format, &length, &data);
    g_free(data);
    return found && length > 0;
}

/* Looked up each time, because a closed chooser is destroyed. */
static GtkWidget *find_chooser(void) {
    GtkWidget *found = NULL;
    GList *windows = gtk_window_list_toplevels();
    for (GList *item = windows; item; item = item->next)
        if (GTK_IS_FILE_CHOOSER_DIALOG(item->data) && gtk_widget_get_mapped(item->data)) found = item->data;
    g_list_free(windows);
    return found;
}

static gboolean chooser_open(void) {
    return find_chooser() != NULL;
}

static gboolean chooser_closed(void) {
    return !ui.dialog && !find_chooser();
}

static gboolean location_focused(void) {
    GtkWidget *chooser = find_chooser();
    GtkWidget *focus = chooser ? gtk_window_get_focus(GTK_WINDOW(chooser)) : NULL;
    return GTK_IS_ENTRY(focus) && gtk_widget_get_mapped(focus);
}

static guint16 key_code(guint keyval) {
    GdkKeymapKey *keys = NULL;
    int count = 0;
    guint code = 0;
    GdkKeymap *keymap = gdk_keymap_get_for_display(gdk_display_get_default());
    if (gdk_keymap_get_entries_for_keyval(keymap, keyval, &keys, &count) && count > 0) code = keys[0].keycode;
    g_free(keys);
    return (guint16)code;
}

/* Goes through GTK dispatch inside this process, so no global input is sent. */
static void send_key(GtkWidget *window, guint keyval, GdkModifierType mods, GdkEventType type) {
    GdkEvent *event = gdk_event_new(type);
    event->key = (GdkEventKey){.type = type, .window = g_object_ref(gtk_widget_get_window(window)), .send_event = TRUE,
                               .time = GDK_CURRENT_TIME, .state = mods, .keyval = keyval, .string = g_strdup(""),
                               .hardware_keycode = key_code(keyval)};
    gdk_event_set_device(event, gdk_seat_get_keyboard(gdk_display_get_default_seat(gdk_display_get_default())));
    gtk_main_do_event(event);
    gdk_event_free(event);
}

/* The press may close the chooser, so look it up again for the release. */
static void tap_chooser(guint keyval, GdkModifierType mods) {
    GtkWidget *chooser = find_chooser();
    if (chooser) send_key(chooser, keyval, mods, GDK_KEY_PRESS);
    chooser = find_chooser();
    send_key(chooser ? chooser : ui.window, keyval, mods, GDK_KEY_RELEASE);
}

static gboolean inside(GdkRectangle inner, GdkRectangle outer) {
    return inner.x >= outer.x && inner.y >= outer.y && inner.x + inner.width <= outer.x + outer.width &&
           inner.y + inner.height <= outer.y + outer.height;
}

static void print_box(const char *name, GdkRectangle box) {
    fprintf(stderr, "  %s: %dx%d at %d,%d\n", name, box.width, box.height, box.x, box.y);
}

/* Compares screen positions, because a chooser wider than the display still contains all its own controls. */
static void check_visible(GtkWidget *chooser, GtkWidget *widget, const char *what) {
    GdkWindow *window = gtk_widget_get_window(chooser);
    GdkRectangle area = style_work_area(chooser), client = {0}, box = {0};
    gdk_window_get_origin(window, &client.x, &client.y);
    client.width = gdk_window_get_width(window);
    client.height = gdk_window_get_height(window);
    if (!check(gtk_widget_translate_coordinates(widget, chooser, 0, 0, &box.x, &box.y), what)) return;
    box.x += client.x;
    box.y += client.y;
    box.width = gtk_widget_get_allocated_width(widget);
    box.height = gtk_widget_get_allocated_height(widget);
    gboolean fits = box.width > 1 && box.height > 1 && inside(box, client) && inside(box, area);
    if (check(fits, what)) return;
    print_box("control", box);
    print_box("chooser", client);
    print_box("work area", area);
}

static void check_button(GtkWidget *chooser, int response, const char *label) {
    GtkWidget *button = gtk_dialog_get_widget_for_response(GTK_DIALOG(chooser), response);
    char *what = g_strdup_printf("the %s button is fully on the display", label);
    if (check(GTK_IS_BUTTON(button) && gtk_widget_get_mapped(button), what)) {
        check(g_strcmp0(gtk_button_get_label(GTK_BUTTON(button)), label) == 0, "the button has its label");
        check_visible(chooser, button, what);
        int width = gtk_widget_get_allocated_width(button), height = gtk_widget_get_allocated_height(button);
        if (narrow && !check(width >= TARGET && height >= TARGET, "the button has a full input target"))
            fprintf(stderr, "  %s is %dx%d, at least %dx%d needed\n", label, width, height, TARGET, TARGET);
    }
    g_free(what);
}

static void check_buttons(const Case *test) {
    GtkWidget *chooser = find_chooser();
    if (!check(chooser != NULL, "the chooser is still open")) return;
    check_button(chooser, GTK_RESPONSE_ACCEPT, test->accept);
    check_button(chooser, GTK_RESPONSE_CANCEL, "Cancel");
    /* Only the buttons decide the result. The frame also depends on the window manager and its theme. */
    GdkRectangle frame, area = style_work_area(chooser);
    gdk_window_get_frame_extents(gtk_widget_get_window(chooser), &frame);
    if (inside(frame, area)) return;
    fprintf(stderr, "linux_chooser: %s: note: the chooser frame leaves the work area\n", stage);
    print_box("frame", frame);
}

/* The location field is created on demand, after any fitting done when the chooser opened. */
static void check_location(const Case *test) {
    check(!location_focused(), "no location field has the focus before Ctrl+L");
    tap_chooser(GDK_KEY_l, GDK_CONTROL_MASK);
    if (!check(wait_until(location_focused, WAIT_MS), "Ctrl+L focuses a location field")) return;
    wait_until(NULL, SETTLE_MS);
    if (!check(location_focused(), "the location field keeps the focus")) return;
    GtkWidget *chooser = find_chooser();
    check_visible(chooser, gtk_window_get_focus(GTK_WINDOW(chooser)), "the location field is fully on the display");
    check_buttons(test);
}

/* Return accepts the suggested name, so repeats of a key held since before must not reach the chooser. */
static void check_held_return(void) {
    check(ui.opener != 0 && ui.opener == key_code(GDK_KEY_Return), "the chooser waits for Return to be released");
    for (int i = 0; i < REPEATS && find_chooser(); i++) {
        send_key(find_chooser(), GDK_KEY_Return, 0, GDK_KEY_PRESS);
        wait_until(NULL, KEY_MS);
    }
    check(ui.dialog && find_chooser() && g_queue_is_empty(&ui.queue), "a held Return does not accept the chooser");
    GtkWidget *chooser = find_chooser();
    send_key(chooser ? chooser : ui.window, GDK_KEY_Return, 0, GDK_KEY_RELEASE);
    check(ui.opener == 0, "releasing Return ends the wait");
}

/* The first Escape may only close the location field. */
static void check_escape(void) {
    for (int i = 0; i < ESCAPES && !chooser_closed(); i++) {
        tap_chooser(GDK_KEY_Escape, 0);
        wait_until(chooser_closed, KEY_MS);
    }
    check(chooser_closed(), "Escape closes the chooser");
    check(g_queue_is_empty(&ui.queue), "a dismissed chooser sends nothing to the caller");
    if (ui.dialog) close_dialog(); /* Lets the next case run. */
    wait_until(NULL, KEY_MS);
}

/* A middle ellipsis is useful only when some of the surrounding name survives. */
static void check_folder(GtkWidget *widget, gpointer data) {
    if (GTK_IS_LABEL(widget) && gtk_widget_get_mapped(widget) &&
        gtk_widget_get_ancestor(widget, GTK_TYPE_TOGGLE_BUTTON) &&
        g_strcmp0(gtk_label_get_text(GTK_LABEL(widget)), LONG_FOLDER) == 0) {
        int width;
        pango_layout_get_pixel_size(gtk_label_get_layout(GTK_LABEL(widget)), &width, NULL);
        check(width >= TARGET, "the folder shows more than the ellipsis");
        *(gboolean *)data = TRUE;
    }
    if (GTK_IS_CONTAINER(widget)) gtk_container_forall(GTK_CONTAINER(widget), check_folder, data);
}

static void run_case(const Case *test, GSettings *settings) {
    stage = test->name;
    check(g_settings_set_string(settings, "startup-mode", test->startup), "the start folder setting is accepted");
    if (test->held || test->location)
        check(g_settings_set(settings, "window-size", "(ii)", 1920, 1080), "restore a larger chooser");
    if (test->held) {
        gtk_widget_grab_focus(view.strip); /* Ignores Return, so the key only counts as held. */
        send_key(ui.window, GDK_KEY_Return, 0, GDK_KEY_PRESS);
    }
    run_command(test->command);
    if (check(wait_until(chooser_open, WAIT_MS), "GTK's own chooser opens")) {
        wait_until(NULL, SETTLE_MS); /* The sidebar and folder load after the window appears. */
        check_buttons(test);
        if ((test->held || test->location) && find_chooser()) {
            gboolean seen = FALSE;
            check_folder(find_chooser(), &seen);
            check(seen, "the current folder is visible");
        }
        if (test->held) check_held_return();
        if (test->location) check_location(test);
    }
    check_escape();
}

/* GTK holds Add twice for a typed path, so closing within one hold shows that neither delays the file. */
static void check_typed_path(GSettings *settings) {
    stage = "add files, typed path";
    char *path = g_build_filename(g_get_home_dir(), "typed.pdf", NULL);
    check(g_file_set_contents(path, "", 0, NULL), "the file to add is created");
    check(g_settings_set_string(settings, "startup-mode", "cwd"), "the start folder setting is accepted");
    run_command(CMD_ADD);
    if (check(wait_until(chooser_open, WAIT_MS), "GTK's own chooser opens")) {
        wait_until(NULL, SETTLE_MS);
        tap_chooser(GDK_KEY_l, GDK_CONTROL_MASK);
        if (check(wait_until(location_focused, WAIT_MS), "Ctrl+L focuses a location field")) {
            gtk_entry_set_text(GTK_ENTRY(gtk_window_get_focus(GTK_WINDOW(find_chooser()))), path);
            wait_until(NULL, SETTLE_MS);
            tap_chooser(GDK_KEY_Return, 0);
            check(wait_until(chooser_closed, GTK_HOLD_MS), "Return accepts the typed path at once");
            wait_until(chooser_closed, WAIT_MS);
        }
        const Event *event = g_queue_peek_head(&ui.queue);
        check(g_queue_get_length(&ui.queue) == 1 && event->kind == EV_ADD && g_strcmp0(event->text, path) == 0,
              "the typed file is added once");
    }
    if (ui.dialog) close_dialog();
    g_unlink(path);
    g_free(path);
}

/* Must run before GTK or GLib reads any of these settings. */
static char *isolate(void) {
    char *root = g_dir_make_tmp("linux_chooser-XXXXXX", NULL);
    if (!root) return NULL;
    char *home = g_build_filename(root, "home", NULL), *folder = g_build_filename(root, LONG_FOLDER, NULL);
    gboolean ready = g_mkdir(home, 0700) == 0 && g_mkdir(folder, 0700) == 0 && g_chdir(folder) == 0;
    static const char *const unset[] = {"XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"};
    for (size_t i = 0; i < G_N_ELEMENTS(unset); i++) g_unsetenv(unset[i]);
    g_setenv("HOME", home, TRUE);
    g_setenv("GTK_USE_PORTAL", "0", TRUE);
    g_setenv("GSETTINGS_BACKEND", "memory", TRUE); /* GTK saves the chooser size when it closes. */
    g_setenv("GIO_USE_VFS", "local", TRUE);
    g_setenv("GIO_USE_VOLUME_MONITOR", "unix", TRUE);
    g_setenv("GTK_IM_MODULE", "gtk-im-context-simple", TRUE); /* Others may handle keys later. */
    g_setenv("NO_AT_BRIDGE", "1", TRUE);
    g_free(home);
    g_free(folder);
    if (!ready) g_clear_pointer(&root, g_free);
    return root;
}

/* Removes only the empty folders made above. A library cache in the private home is left and reported. */
static void remove_folders(char *root) {
    char *home = g_build_filename(root, "home", NULL), *folder = g_build_filename(root, LONG_FOLDER, NULL);
    gboolean left = g_chdir("/") != 0;
    left = g_rmdir(folder) != 0 || left;
    left = g_rmdir(home) != 0 || left;
    if (left || g_rmdir(root) != 0) fprintf(stderr, "linux_chooser: note: files remain in %s\n", root);
    g_free(home);
    g_free(folder);
    g_free(root);
}

/* A run on another display, without larger text or without a window manager would prove nothing. */
static gboolean check_display(int width, int height) {
    GdkRectangle area = style_work_area(ui.window);
    gboolean right = check(area.width == width && area.height == height, "the display has the expected size");
    if (!right) print_box("work area", area);
    if (narrow)
        right = check(gdk_screen_get_resolution(gtk_widget_get_screen(ui.window)) > NORMAL_DPI,
                      "GDK_DPI_SCALE enlarges the text") && right;
    return right;
}

static void run_cases(void) {
    static const Case cases[] = {
        {"add files, recent", "recent", "Add", CMD_ADD, FALSE, FALSE},
        {"add files, long folder", "cwd", "Add", CMD_ADD, TRUE, FALSE},
        {"save a copy, recent", "recent", "Save", CMD_SAVE, FALSE, FALSE},
        {"save a copy, long folder", "cwd", "Save", CMD_SAVE, FALSE, TRUE},
    };
    GSettings *settings = g_settings_new("org.gtk.Settings.FileChooser");
    bp_ui_update(1, 0, CAN_SAVE, NULL, 0); /* Enables Save. This test never takes an event, so nothing is written. */
    for (size_t i = 0; i < G_N_ELEMENTS(cases); i++) run_case(&cases[i], settings);
    check_typed_path(settings); /* Last, because its event stays in the queue. */
    g_object_unref(settings);
}

int main(int argc, char **argv) {
    narrow = argc == 4 && strcmp(argv[3], "narrow") == 0;
    if (argc != 4 || (!narrow && strcmp(argv[3], "wide") != 0)) {
        fprintf(stderr, "usage: linux_chooser LOGICAL_WIDTH LOGICAL_HEIGHT narrow|wide\n");
        return 2;
    }
    char *root = isolate();
    if (!check(root != NULL, "the private folders are created")) return 1;
    if (check(gtk_init_check(NULL, NULL), "the display opens") &&
        check(wait_until(has_window_manager, WAIT_MS), "a window manager is running") &&
        check(bp_ui_open() == 1, "the workspace opens")) {
        guint limit = g_timeout_add_seconds(LIMIT_SECONDS, expired, NULL);
        wait_until(NULL, SETTLE_MS);
        if (check_display(atoi(argv[1]), atoi(argv[2]))) run_cases();
        g_source_remove(limit);
        bp_ui_close();
    }
    remove_folders(root);
    printf("linux_chooser: %s %sx%s: %d checks, %d failed\n", argv[3], argv[1], argv[2], checks, failures);
    return failures ? 1 : 0;
}
