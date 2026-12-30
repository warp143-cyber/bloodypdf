/* Keys, wheel and pointer for linux_zoom.c, sent through the X server as from a real keyboard and mouse.
 * GTK then applies its own event masks, key translation and grabs. Included once. */
#ifndef BP_LINUX_ZOOM_INPUT_H
#define BP_LINUX_ZOOM_INPUT_H

#include <dlfcn.h>
#include <gtk/gtk.h>

enum { LEFT_BUTTON = 1, WHEEL_UP = 4, WHEEL_DOWN = 5 };

static struct {
    void *display; /* A connection of its own, as for another program. */
    int (*sync)(void *, int);
    int (*lock)(void *, unsigned, unsigned, unsigned);
    int (*key)(void *, unsigned, int, unsigned long);
    int (*button)(void *, unsigned, int, unsigned long);
    int (*motion)(void *, int, int, int, unsigned long);
} input;

static void settle(void); /* In linux_zoom.c. */

/* Loaded at run time, because the headers of the X test extension are often missing. */
static gboolean open_input(void) {
    void *x11 = dlopen("libX11.so.6", RTLD_NOW), *test = dlopen("libXtst.so.6", RTLD_NOW);
    void *(*open)(const char *) = NULL;
    if (!x11 || !test) return FALSE;
    *(void **)&open = dlsym(x11, "XOpenDisplay");
    *(void **)&input.sync = dlsym(x11, "XSync");
    *(void **)&input.lock = dlsym(x11, "XkbLockModifiers");
    *(void **)&input.key =dlsym(test, "XTestFakeKeyEvent");
    *(void **)&input.button = dlsym(test, "XTestFakeButtonEvent");
    *(void **)&input.motion = dlsym(test, "XTestFakeMotionEvent");
    if (!open || !input.sync || !input.lock || !input.key || !input.button || !input.motion) return FALSE;
    input.display = open(NULL);
    return input.display != NULL;
}

/* Returns the hardware code of a key. The level is 1 when the key needs Shift. */
static unsigned key_code(guint keyval, int *level) {
    GdkKeymapKey *keys = NULL;
    int count = 0;
    gdk_keymap_get_entries_for_keyval(gdk_keymap_get_for_display(gdk_display_get_default()), keyval, &keys, &count);
    unsigned code = count ? keys[0].keycode : 0;
    *level = count ? keys[0].level : 0;    g_free(keys);
    return code;
}

static void hold_key(guint keyval, gboolean down) {
    int level = 0;
    input.key(input.display, key_code(keyval, &level), down, 0);
    input.sync(input.display, FALSE);
}

static void hold_mods(GdkModifierType mods, gboolean down) {
    if (mods & GDK_CONTROL_MASK) hold_key(GDK_KEY_Control_L, down);
    if (mods & GDK_SHIFT_MASK) hold_key(GDK_KEY_Shift_L, down);
}

static void type_code(unsigned code, GdkModifierType mods) {
    hold_mods(mods, TRUE);
    input.key(input.display, code, TRUE, 0);
    input.key(input.display, code, FALSE, 0);
    input.sync(input.display, FALSE);
    hold_mods(mods, FALSE);
    settle();
}

/* Dispatches a key at once, so the caller can look at the window before any idle work. */
static void type_at_once(GtkWidget *window, guint keyval, GdkModifierType mods) {
    int level = 0;
    GdkDisplay *display = gtk_widget_get_display(window);
    for (int type = GDK_KEY_PRESS; type <= GDK_KEY_RELEASE; type++) {
        GdkEvent *event = gdk_event_new((GdkEventType)type);
        event->key.window = g_object_ref(gtk_widget_get_window(window));
        event->key.send_event = TRUE;
        event->key.time = GDK_CURRENT_TIME;
        event->key.state = mods;
        event->key.keyval = keyval;
        event->key.hardware_keycode = (guint16)key_code(keyval, &level);
        event->key.string = g_strdup("");
        gdk_event_set_device(event, gdk_seat_get_keyboard(gdk_display_get_default_seat(display)));
        gtk_main_do_event(event);
        gdk_event_free(event);
    }
}

/* Adds Shift where the keyboard needs it, as for the plus sign on a US keyboard. */
static void type_key(guint keyval, GdkModifierType mods) {
    int level = 0;
    unsigned code = key_code(keyval, &level);
    type_code(code, level == 1 ? mods | GDK_SHIFT_MASK : mods);
}

static void lock_numbers(gboolean on) {
    enum { CORE_KEYBOARD = 0x100, NUM_LOCK = 0x10 };
    input.lock(input.display, CORE_KEYBOARD, NUM_LOCK, on ? NUM_LOCK : 0);
    input.sync(input.display, FALSE);
    settle();
}

/* Digits of the number pad need Num Lock, not Shift. */
static void type_pad(guint keyval, GdkModifierType mods) {
    int level = 0;
    unsigned code = key_code(keyval, &level);
    lock_numbers(TRUE);
    type_code(code, mods);
    lock_numbers(FALSE);
}

/* Takes logical pixels of the window. */
static void point_at(GtkWidget *window, double x, double y) {
    int left = 0, top = 0, scale = gtk_widget_get_scale_factor(window);
    gdk_window_get_origin(gtk_widget_get_window(window), &left, &top);
    input.motion(input.display, -1, (int)((left + x) * scale), (int)((top + y) * scale), 0);
    input.sync(input.display, FALSE);
}

static void press_button(unsigned button, gboolean down) {
    input.button(input.display, button, down, 0);
    input.sync(input.display, FALSE);
}

static void turn_wheel(unsigned button, int clicks, GdkModifierType mods) {
    hold_mods(mods, TRUE);
    for (int i = 0; i < clicks; i++) {
        press_button(button, TRUE);
        press_button(button, FALSE);
    }
    hold_mods(mods, FALSE);
    settle();
}

static void drag_by(GtkWidget *window, double x, double y, double dx, double dy) {
    enum { STEPS = 5 };
    point_at(window, x, y);
    settle();
    press_button(LEFT_BUTTON, TRUE);
    for (int i = 1; i <= STEPS; i++) {
        point_at(window, x + dx * i / STEPS, y + dy * i / STEPS);
        settle();
    }
    press_button(LEFT_BUTTON, FALSE);
    settle();
}

/* A touchpad, and any wheel on Wayland, reports parts of a step. X test input cannot, so GTK dispatches this event. */
static void send_smooth(GtkWidget *widget, double x, double y, double dy, GdkModifierType mods) {
    GdkEvent *event = gdk_event_new(GDK_SCROLL);
    event->scroll.window = g_object_ref(gtk_widget_get_window(widget));
    event->scroll.send_event = TRUE;
    event->scroll.time = GDK_CURRENT_TIME;
    event->scroll.x = x;
    event->scroll.y = y;
    event->scroll.state = mods;
    event->scroll.direction = GDK_SCROLL_SMOOTH;
    event->scroll.delta_y = dy;
    gdk_event_set_device(event, gdk_seat_get_pointer(gdk_display_get_default_seat(gtk_widget_get_display(widget))));
    gtk_main_do_event(event);
    gdk_event_free(event);
    settle();
}

#endif
