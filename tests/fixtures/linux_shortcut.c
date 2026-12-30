/* Held Delete, held Return and editable field regressions for the GTK workspace. Needs a private X display.
 * Key events go through GTK dispatch inside this process, so no global input is sent. */
#include <cairo-pdf.h>
#include <stdio.h>
#include <stdlib.h>

#include "../../apps/desktop/linux.c"

enum { START_PAGES = 8, REPEATS = 3, FOCUS_MS = 500, SETTLE_MS = 100, LIMIT_SECONDS = 30 };

static int checks;

static void check(gboolean passed, const char *what) {
    checks++;
    if (passed) return;
    fprintf(stderr, "linux_shortcut: check %d failed: %s\n", checks, what);
    exit(1);
}

static gboolean expired(gpointer data) {
    (void)data;
    fprintf(stderr, "linux_shortcut: timed out after check %d\n", checks);
    exit(1);
    return G_SOURCE_REMOVE;
}

/* Runs the main loop for the given time, or until the window is active when one is given. */
static void pump(int milliseconds, GtkWidget *window) {
    gint64 deadline = g_get_monotonic_time() + (gint64)milliseconds * G_TIME_SPAN_MILLISECOND;
    while (g_get_monotonic_time() < deadline && !(window && gtk_window_is_active(GTK_WINDOW(window))))
        if (!gtk_main_iteration_do(FALSE)) g_usleep(1000);
}

static void dispatch(GtkWidget *window, GdkEvent *event) {
    GdkSeat *seat = gdk_display_get_default_seat(gtk_widget_get_display(window));
    gdk_event_set_device(event, gdk_seat_get_keyboard(seat));
    gtk_main_do_event(event);
    gdk_event_free(event);
}

/* GTK matches accelerators by hardware code, so use the code of the real key. */
static GdkKeymapKey find_key(guint keyval) {
    GdkKeymapKey *keys = NULL, found = {0, 0, 0};
    int count = 0;
    GdkKeymap *keymap = gdk_keymap_get_for_display(gtk_widget_get_display(ui.window));
    if (gdk_keymap_get_entries_for_keyval(keymap, keyval, &keys, &count) && count > 0) found = keys[0];
    for (int i = 0; i < count; i++) {
        if (keys[i].group != 0 || keys[i].level != 0) continue;
        found = keys[i];
        break;
    }
    g_free(keys);
    return found;
}

static void send_combo(GtkWidget *window, guint keyval, GdkModifierType mods, GdkEventType type) {
    GdkKeymapKey key = find_key(keyval);
    GdkEvent *event = gdk_event_new(type);
    event->key.window = g_object_ref(gtk_widget_get_window(window));
    event->key.send_event = TRUE;
    event->key.time = GDK_CURRENT_TIME;
    event->key.state = mods;
    event->key.keyval = keyval;
    event->key.hardware_keycode = (guint16)key.keycode;
    event->key.group = (guint8)key.group;
    event->key.string = g_strdup("");
    dispatch(window, event);
}

static void send_key(GtkWidget *window, guint keyval, GdkEventType type) {
    send_combo(window, keyval, 0, type);
}

static void send_delete(GtkWidget *window, GdkEventType type) {
    send_key(window, GDK_KEY_Delete, type);
}

/* Acts as the caller: applies every queued delete. The queue must be empty before the next press,
 * because enqueue drops page edits behind a waiting event and would hide an unwanted repeat. */
static void apply_edits(void) {
    while (!g_queue_is_empty(&ui.queue)) {
        check(bp_ui_next() == EV_DELETE, "only delete events are queued");
        bp_ui_update((uint64_t)view.pages - 1, 0, CAN_SAVE, NULL, 0);
    }
}

static void press(void) {
    send_delete(ui.window, GDK_KEY_PRESS);
    apply_edits();
}

static void release(void) {
    send_delete(ui.window, GDK_KEY_RELEASE);
}

/* Without a window manager X may leave the window inactive. Then deliver the focus event directly. */
static void focus_on(GtkWidget *control) {
    if (!gtk_window_is_active(GTK_WINDOW(ui.window))) gtk_window_present(GTK_WINDOW(ui.window));
    pump(FOCUS_MS, ui.window);
    if (!gtk_window_is_active(GTK_WINDOW(ui.window))) {
        GdkEvent *event = gdk_event_new(GDK_FOCUS_CHANGE);
        event->focus_change.window = g_object_ref(gtk_widget_get_window(ui.window));
        event->focus_change.send_event = TRUE;
        event->focus_change.in = TRUE;
        dispatch(ui.window, event);
    }
    gtk_widget_grab_focus(control);
    check(gtk_widget_has_focus(control), "the control has keyboard focus");
}

static void check_page_delete(void) {
    int pages = view.pages;
    focus_on(view.strip);
    press();
    check(view.pages == pages - 1, "the first press deletes one page");
    for (int i = 0; i < REPEATS; i++) press();
    check(view.pages == pages - 1, "a held key deletes no more pages");
    release();
    check(view.pages == pages - 1, "a release deletes nothing");
    press();
    check(view.pages == pages - 2, "a fresh press deletes one page");
    release();
}

static void check_field_delete(void) {
    int pages = view.pages;
    GtkEntry *entry = GTK_ENTRY(ui.entry);
    focus_on(ui.entry);
    gtk_entry_set_text(entry, "2MB");
    gtk_editable_set_position(GTK_EDITABLE(entry), 0); /* Taking the focus selects all text. */
    press();
    check(strcmp(gtk_entry_get_text(entry), "MB") == 0, "the first press deletes one character");
    press();
    check(strcmp(gtk_entry_get_text(entry), "B") == 0, "a held key keeps deleting characters");
    press();
    press();
    check(gtk_entry_get_text_length(entry) == 0, "a held key empties the field");
    check(view.pages == pages, "editing the size limit keeps every page");
    focus_on(view.strip);
    press();
    check(view.pages == pages, "a key held since the field deletes no page");
    release();
    press();
    check(view.pages == pages - 1, "a fresh press after the field deletes one page");
    release();
}

static void open_settings(void) {
    run_command(CMD_PHOTO);
    check(GTK_IS_WINDOW(ui.photo), "photo settings open");
    pump(SETTLE_MS, NULL);
}

static void check_dialog_release(void) {
    int pages = view.pages;
    focus_on(view.strip);
    press();
    check(view.pages == pages - 1, "the press before the dialog deletes one page");
    open_settings();
    close_dialog();
    focus_on(view.strip);
    press();
    check(view.pages == pages - 1, "a key held across the dialog deletes no more pages");
    open_settings();
    send_delete(ui.photo, GDK_KEY_RELEASE);
    close_dialog();
    focus_on(view.strip);
    press();
    check(view.pages == pages - 2, "a release in the dialog allows a fresh press");
    release();
}

static void count_choice(GtkWidget *item, gpointer data) {
    (void)item;
    ++*(int *)data;
}

/* The export command of the PNG item is blocked and its activations are counted instead. A regression
 * then fails a check at once, and no file chooser can open and stall the run or read a folder. */
static void check_export_menu(void) {
    int chosen = 0;
    GtkWidget *button = ui.buttons[CMD_EXPORT];
    GtkWidget *menu = GTK_WIDGET(gtk_menu_button_get_popup(GTK_MENU_BUTTON(button)));
    GList *items = gtk_container_get_children(GTK_CONTAINER(menu));
    check(items != NULL, "the format menu has items");
    GtkWidget *png = items->data;
    g_list_free(items);
    GSignalMatchType match = G_SIGNAL_MATCH_ID | G_SIGNAL_MATCH_DATA;
    guint activate = g_signal_lookup("activate", GTK_TYPE_MENU_ITEM);
    gpointer command = GINT_TO_POINTER(CMD_PNG);
    check(g_signal_handlers_block_matched(png, match, activate, 0, NULL, NULL, command) == 1,
          "the first format runs the PNG export");
    gulong counter = g_signal_connect(png, "activate", G_CALLBACK(count_choice), &chosen);

    focus_on(button);
    send_key(ui.window, GDK_KEY_Return, GDK_KEY_PRESS);
    pump(FOCUS_MS, NULL); /* Allow delayed button activations to surface. */
    check(gtk_widget_get_mapped(menu), "a held Return opens the format menu");
    /* Without a selected item a repeat could do nothing, and the checks below would prove nothing. */
    gtk_menu_shell_select_item(GTK_MENU_SHELL(menu), png);
    for (int i = 0; i < REPEATS; i++) {
        send_key(ui.window, GDK_KEY_Return, GDK_KEY_PRESS); /* The menu grab redirects it to the menu. */
        pump(SETTLE_MS, NULL);
    }
    check(chosen == 0, "a held Return does not choose PNG");
    check(!ui.dialog, "a held Return opens no file chooser");
    check(gtk_widget_get_mapped(menu), "a held Return keeps the format menu open");
    send_key(ui.window, GDK_KEY_Return, GDK_KEY_RELEASE);
    pump(SETTLE_MS, NULL);
    check(chosen == 0 && gtk_widget_get_mapped(menu), "releasing Return chooses nothing");
    check(gtk_menu_shell_get_selected_item(GTK_MENU_SHELL(menu)) == png, "PNG is still selected");
    send_key(ui.window, GDK_KEY_Return, GDK_KEY_PRESS);
    check(chosen == 1, "a fresh Return chooses PNG once");
    send_key(ui.window, GDK_KEY_Return, GDK_KEY_RELEASE);
    pump(SETTLE_MS, NULL);
    check(!gtk_widget_get_mapped(menu), "choosing a format closes the menu");

    g_signal_handler_disconnect(png, counter);
    g_signal_handlers_unblock_matched(png, match, activate, 0, NULL, NULL, command);
}

typedef struct {
    int kind;
    guint key;
    GdkModifierType mods;
    gboolean early; /* The menu already holds the grab when the caller receives the event. */
} PendingCase;

/* Escape must cancel the output that is with the caller, whether or not the format menu has the grab.
 * This test is the caller and writes nothing, so the event text is never used as a path. */
static void check_pending_cancel(const PendingCase *test) {
    GtkWidget *button = ui.buttons[CMD_EXPORT];
    GtkWidget *menu = GTK_WIDGET(gtk_menu_button_get_popup(GTK_MENU_BUTTON(button)));
    focus_on(button);
    if (test->early) {
        send_combo(ui.window, test->key, test->mods, GDK_KEY_PRESS);
        pump(SETTLE_MS, NULL);
        check(gtk_widget_get_mapped(menu), "the format menu is open before the output starts");
    }
    enqueue(test->kind, 0, 0, "unused");
    check(bp_ui_next() == test->kind, "the caller receives the output event");
    /* The first press is new unless the key is held since before the event. The rest are repeats. */
    for (int i = 0; i < REPEATS; i++) send_combo(ui.window, test->key, test->mods, GDK_KEY_PRESS);
    pump(FOCUS_MS, NULL); /* Long enough for GTK's delayed click to open the menu. */
    send_key(ui.window, GDK_KEY_Escape, GDK_KEY_PRESS);
    check(bp_ui_cancel_pending() == 1, "Escape cancels the pending output");
    check(!gtk_widget_get_mapped(menu), "no format menu is open after the cancellation");
    send_key(ui.window, GDK_KEY_Escape, GDK_KEY_RELEASE);
    send_combo(ui.window, test->key, test->mods, GDK_KEY_RELEASE);

    /* The output ends when the caller asks for the next event. */
    bp_ui_update((uint64_t)view.pages, (uint64_t)view.selected, CAN_SAVE, NULL, 0);
    enqueue(EV_TARGET, 0, 0, "");
    check(bp_ui_next() == EV_TARGET, "the cancelled output completes");
    focus_on(button);
    send_combo(ui.window, test->key, test->mods, GDK_KEY_PRESS);
    pump(SETTLE_MS, NULL);
    check(gtk_widget_get_mapped(menu), "a fresh press opens the format menu after completion");
    send_combo(ui.window, test->key, test->mods, GDK_KEY_RELEASE);
    send_key(ui.window, GDK_KEY_Escape, GDK_KEY_PRESS);
    send_key(ui.window, GDK_KEY_Escape, GDK_KEY_RELEASE);
    pump(SETTLE_MS, NULL);
    check(!gtk_widget_get_mapped(menu), "Escape closes the format menu after completion");
}

static void check_pending_cancels(void) {
    static const PendingCase tests[] = {
        {EV_SAVE, GDK_KEY_Return, 0, FALSE}, {EV_SAVE, GDK_KEY_e, GDK_CONTROL_MASK, FALSE},
        {EV_PNG, GDK_KEY_Return, 0, FALSE},  {EV_PNG, GDK_KEY_e, GDK_CONTROL_MASK, FALSE},
        {EV_SAVE, GDK_KEY_Return, 0, TRUE},  {EV_PNG, GDK_KEY_e, GDK_CONTROL_MASK, TRUE},
    };
    for (size_t i = 0; i < G_N_ELEMENTS(tests); i++) check_pending_cancel(&tests[i]);
}

/* A keystroke made while the caller writes a file must not edit the document after cancellation. */
static void check_pending_edits(void) {
    GtkWidget *button = ui.buttons[CMD_DELETE];
    uint64_t pages = (uint64_t)view.pages;
    bp_ui_update(pages, 0, CAN_SAVE | CAN_UNDO, NULL, 0);
    focus_on(button);
    enqueue(EV_SAVE, 0, 0, "unused");
    check(bp_ui_next() == EV_SAVE, "the caller starts the pending save");
    send_delete(ui.window, GDK_KEY_PRESS);
    send_delete(ui.window, GDK_KEY_RELEASE);
    check(g_queue_is_empty(&ui.queue), "a pending save discards Delete");
    send_combo(ui.window, GDK_KEY_z, GDK_CONTROL_MASK, GDK_KEY_PRESS);
    send_combo(ui.window, GDK_KEY_z, GDK_CONTROL_MASK, GDK_KEY_RELEASE);
    check(g_queue_is_empty(&ui.queue), "a pending save discards Undo");
    view.action(BP_MOVE, 0, 1, NULL);
    check(g_queue_is_empty(&ui.queue), "a delayed drop is discarded during saving");
    send_key(ui.window, GDK_KEY_Escape, GDK_KEY_PRESS);
    send_key(ui.window, GDK_KEY_Escape, GDK_KEY_RELEASE);
    check(bp_ui_cancel_pending() == 1, "Escape after the edits still cancels the save");
    check(bp_ui_cancel_pending() == 0, "the cancelled save does not cancel the next attempt");
    bp_ui_update(pages, 0, CAN_SAVE | CAN_UNDO, NULL, 0);
    enqueue(EV_TARGET, 0, 0, "");
    check(bp_ui_next() == EV_TARGET, "no page edit arrives after the cancellation");
    check(gtk_widget_has_focus(button), "the focused action regains focus after cancellation");
    send_delete(ui.window, GDK_KEY_PRESS);
    send_delete(ui.window, GDK_KEY_RELEASE);
    check(g_queue_get_length(&ui.queue) == 1 && bp_ui_next() == EV_DELETE, "a fresh Delete still works");
}

static cairo_status_t append_pdf(void *bytes, const unsigned char *data, unsigned int length) {
    g_byte_array_append(bytes, data, length);
    return CAIRO_STATUS_SUCCESS;
}

/* A slow render inside the cancellation check would delay Escape until after publication. */
static void check_pending_render(void) {
    GByteArray *pdf = g_byte_array_new();
    cairo_surface_t *surface = cairo_pdf_surface_create_for_stream(append_pdf, pdf, 72, 72);
    cairo_surface_show_page(surface);
    cairo_surface_destroy(surface);
    bp_ui_update((uint64_t)view.pages, 0, CAN_SAVE, NULL, 0);
    bp_ui_preview(pdf->data, pdf->len);
    g_byte_array_unref(pdf);
    check(view.doc && view.doc_pages > 0, "the preview document loads");
    enqueue(EV_SAVE, 0, 0, "unused");
    check(bp_ui_next() == EV_SAVE, "the caller starts a save with previews outstanding");
    send_key(ui.window, GDK_KEY_Escape, GDK_KEY_PRESS);
    send_key(ui.window, GDK_KEY_Escape, GDK_KEY_RELEASE);
    for (int i = 0; i < 2; i++) { /* The caller asks after preparation and again after staging. */
        bpv_schedule();
        check(bp_ui_cancel_pending() == (i == 0), "only the first request reports Escape");
        check(!view.page && !view.thumbs[0].tried, "nothing renders while the save is pending");
    }
    enqueue(EV_TARGET, 0, 0, "");
    check(bp_ui_next() == EV_TARGET, "the save with previews outstanding completes");
    pump(FOCUS_MS, NULL);
    check(view.page && view.thumbs[0].tried, "rendering resumes after the save");
    bp_ui_preview(NULL, 0);
}

/* Runs in the drain that ends an import. Outside it the item would open a file chooser, so do nothing. */
static gboolean choose_late(gpointer data) {
    if (ui.painting) gtk_menu_item_activate(GTK_MENU_ITEM(*(GtkWidget **)data));
    if (ui.painting) *(GtkWidget **)data = NULL;
    enqueue(EV_TARGET, 0, 0, ""); /* Lets bp_ui_next return. */
    return G_SOURCE_REMOVE;
}

static void check_late_export(int kind) {
    static const char result[] = "The file could not be read.";
    GtkMenu *menu = gtk_menu_button_get_popup(GTK_MENU_BUTTON(ui.buttons[CMD_EXPORT]));
    GList *items = gtk_container_get_children(GTK_CONTAINER(menu));
    GtkWidget *png = items->data;
    g_list_free(items);
    enqueue(kind, 0, 0, "unused");
    check(bp_ui_next() == kind, "the caller receives the import or photo event");
    bp_ui_update((uint64_t)view.pages, 0, CAN_SAVE, (const uint8_t *)result, strlen(result));
    g_idle_add_full(G_PRIORITY_DEFAULT, choose_late, &png, NULL);
    check(bp_ui_next() == EV_TARGET, "the event after the import arrives");
    check(!png && !ui.dialog, "the late PNG choice runs and opens no file chooser");
    check(strcmp(gtk_label_get_text(GTK_LABEL(ui.status)), result) == 0, "a late PNG choice keeps the final status");
}

int main(void) {
    g_setenv("GTK_IM_MODULE", "gtk-im-context-simple", TRUE); /* Others may handle keys later. */
    check(bp_ui_open() == 1, "the workspace opens");
    guint limit = g_timeout_add_seconds(LIMIT_SECONDS, expired, NULL);
    bp_ui_update(START_PAGES, 0, CAN_SAVE, NULL, 0);
    check(find_key(GDK_KEY_Delete).keycode != 0, "the keyboard has a Delete key");
    check_page_delete();
    check_field_delete();
    check_dialog_release();
    check_export_menu();
    check_pending_cancels();
    check_pending_edits();
    check_pending_render();
    check_late_export(EV_ADD);
    check_late_export(EV_PHOTO);
    g_source_remove(limit);
    bp_ui_close();
    check(ui.window == NULL, "the workspace closes");
    printf("linux_shortcut: %d checks passed\n", checks);
    return 0;
}
