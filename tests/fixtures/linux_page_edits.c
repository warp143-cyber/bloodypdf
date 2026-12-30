/* Checks the page turn and crop controls of the GTK workspace: the exact events from buttons and shortcuts,
 * when they are disabled, and what the Crop page dialog sends. Needs a private X display.
 * Controls are found by their visible text or accessible name, as a user finds them.
 *
 * Build and run as linux_shortcut.c, described in shortcuts.md. */
#include <stdio.h>
#include <stdlib.h>

#include "../../apps/desktop/linux.c"

enum { PAGE_TURN = 13, PAGE_CROP = 14 }; /* Event numbers the caller understands. */
enum { RIGHT_ONCE = 1, LEFT_ONCE = 3 };  /* Clockwise quarter turns. */
enum { REPEATS = 3, SETTLE_MS = 400, LIMIT_SECONDS = 30 }; /* GTK shows Enter on a button for 250 ms first. */

#define CROP_KEYS (GDK_CONTROL_MASK | GDK_SHIFT_MASK)

static const char *const edges[] = {"Left", "Top", "Right", "Bottom"};
static int checks;

static void check(gboolean passed, const char *what) {
    checks++;
    if (passed) return;
    fprintf(stderr, "linux_page_edits: check %d failed: %s\n", checks, what);
    exit(1);
}

static gboolean expired(gpointer data) {
    (void)data;
    fprintf(stderr, "linux_page_edits: timed out after check %d\n", checks);
    exit(1);
    return G_SOURCE_REMOVE;
}

static void pump(void) {
    gint64 deadline = g_get_monotonic_time() + SETTLE_MS * G_TIME_SPAN_MILLISECOND;
    while (g_get_monotonic_time() < deadline)
        if (!gtk_main_iteration_do(FALSE)) g_usleep(1000);
}

typedef struct {
    GType type;
    const char *text; /* Label text, or the accessible name of a field. */
    GtkWidget *found;
} Search;

/* A screen reader names a field after the label it is related to. */
static const char *field_name(GtkWidget *widget) {
    AtkRelationSet *relations = atk_object_ref_relation_set(gtk_widget_get_accessible(widget));
    AtkRelation *relation = atk_relation_set_get_relation_by_type(relations, ATK_RELATION_LABELLED_BY);
    GPtrArray *labels = relation ? atk_relation_get_target(relation) : NULL;
    const char *name = labels && labels->len ? atk_object_get_name(g_ptr_array_index(labels, 0)) : NULL;
    g_object_unref(relations);
    return name;
}

static void visit(GtkWidget *widget, gpointer data) {
    Search *search = data;
    if (search->found || !gtk_widget_get_mapped(widget)) return;
    if (G_TYPE_CHECK_INSTANCE_TYPE(widget, search->type)) {
        const char *text = GTK_IS_BUTTON(widget) ? gtk_button_get_label(GTK_BUTTON(widget)) :
                           GTK_IS_LABEL(widget) ? gtk_label_get_text(GTK_LABEL(widget)) :
                           field_name(widget);
        if (g_strcmp0(text, search->text) == 0) search->found = widget;
    }
    if (GTK_IS_CONTAINER(widget)) gtk_container_forall(GTK_CONTAINER(widget), visit, search);
}

static GtkWidget *find(GtkWidget *window, GType type, const char *text) {
    Search search = {type, text, NULL};
    visit(window, &search);
    if (!search.found) fprintf(stderr, "linux_page_edits: no %s \"%s\"\n", g_type_name(type), text);
    check(search.found != NULL, "the control exists");
    return search.found;
}

static GtkWidget *button(const char *text) {
    return find(ui.window, GTK_TYPE_BUTTON, text);
}

static GtkWidget *crop_dialog(void) {
    GtkWidget *found = NULL;
    GList *windows = gtk_window_list_toplevels();
    for (GList *item = windows; item; item = item->next)
        if (g_strcmp0(gtk_window_get_title(item->data), "Crop page") == 0 && gtk_widget_get_mapped(item->data))
            found = item->data;
    g_list_free(windows);
    return found;
}

/* GTK matches accelerators by hardware code, so use the code of the real key. */
static void send_key(GtkWidget *window, guint keyval, GdkModifierType mods, GdkEventType type) {
    GdkKeymapKey *keys = NULL;
    int count = 0;
    GdkDisplay *display = gtk_widget_get_display(window);
    gdk_keymap_get_entries_for_keyval(gdk_keymap_get_for_display(display), keyval, &keys, &count);
    check(count > 0, "the keyboard has the key");
    GdkEvent *event = gdk_event_new(type);
    event->key.window = g_object_ref(gtk_widget_get_window(window));
    event->key.send_event = TRUE;
    event->key.time = GDK_CURRENT_TIME;
    event->key.state = mods;
    event->key.keyval = keyval;
    event->key.hardware_keycode = (guint16)keys[0].keycode;
    event->key.group = (guint8)keys[0].group;
    event->key.string = g_strdup("");
    g_free(keys);
    gdk_event_set_device(event, gdk_seat_get_keyboard(gdk_display_get_default_seat(display)));
    gtk_main_do_event(event);
    gdk_event_free(event);
}

static void press(guint keyval, GdkModifierType mods) {
    send_key(ui.window, keyval, mods, GDK_KEY_PRESS);
}

static void release(guint keyval, GdkModifierType mods) {
    send_key(ui.window, keyval, mods, GDK_KEY_RELEASE);
}

static void show_pages(int pages, int selected) {
    bp_ui_update((uint64_t)pages, (uint64_t)selected, CAN_SAVE | CAN_UNDO, NULL, 0);
}

/* Acts as the caller. The extra event keeps a dropped page event from blocking the run. */
static void expect(int kind, uint64_t page, uint64_t quarters, const char *text, const char *what) {
    char sent[64] = "";
    enqueue(EV_TARGET, 0, 0, "");
    check(bp_ui_next() == kind, what);
    check(bp_ui_a() == page && bp_ui_b() == quarters, what);
    check(bp_ui_len() == strlen(text) && bp_ui_len() < sizeof sent, what);
    bp_ui_copy((uint8_t *)sent, sizeof sent);
    check(strcmp(sent, text) == 0, what);
    check(bp_ui_next() == EV_TARGET && g_queue_is_empty(&ui.queue), "nothing else is sent");
}

static void expect_nothing(const char *what) {
    check(g_queue_is_empty(&ui.queue), what);
    check(!crop_dialog(), what);
}

static void check_turns(int pages, int selected) {
    uint64_t page = (uint64_t)selected;
    show_pages(pages, selected);
    gtk_button_clicked(GTK_BUTTON(button("Rotate left")));
    expect(PAGE_TURN, page, LEFT_ONCE, "", "Rotate left sends three clockwise quarter turns");
    gtk_button_clicked(GTK_BUTTON(button("Rotate right")));
    expect(PAGE_TURN, page, RIGHT_ONCE, "", "Rotate right sends one clockwise quarter turn");
    for (int i = 0; i < REPEATS; i++) {
        press(GDK_KEY_l, GDK_CONTROL_MASK);
        expect(PAGE_TURN, page, LEFT_ONCE, "", "Ctrl+L turns left, also while held");
    }
    release(GDK_KEY_l, GDK_CONTROL_MASK);
    for (int i = 0; i < REPEATS; i++) {
        press(GDK_KEY_r, GDK_CONTROL_MASK);
        expect(PAGE_TURN, page, RIGHT_ONCE, "", "Ctrl+R turns right, also while held");
    }
    release(GDK_KEY_r, GDK_CONTROL_MASK);
}

static void check_stale_turn(void) {
    show_pages(2, 1);
    gtk_button_clicked(GTK_BUTTON(button("Rotate right")));
    show_pages(1, 0);
    enqueue(EV_TARGET, 0, 0, "");
    check(bp_ui_next() == EV_TARGET, "a turn for a page that is gone is dropped");
}

static void press_all(void) {
    static const struct { const char *name; guint key; GdkModifierType mods; } controls[] = {
        {"Rotate left", GDK_KEY_l, GDK_CONTROL_MASK}, {"Rotate right", GDK_KEY_r, GDK_CONTROL_MASK},
        {"Crop", GDK_KEY_c, CROP_KEYS}};
    for (guint i = 0; i < G_N_ELEMENTS(controls); i++) {
        check(!gtk_widget_is_sensitive(button(controls[i].name)), "the page control is disabled");
        press(controls[i].key, controls[i].mods);
        release(controls[i].key, controls[i].mods);
        expect_nothing("a disabled page control does nothing");
    }
}

static void check_disabled(void) {
    show_pages(0, 0);
    press_all();
    show_pages(2, 1);
    enqueue(EV_SAVE, 0, 0, "unused");
    check(bp_ui_next() == EV_SAVE, "the caller starts a save");
    press_all();
    view.action(PAGE_TURN, 0, RIGHT_ONCE, NULL);
    view.action(PAGE_CROP, 0, 0, "1,1,1,1");
    check(g_queue_is_empty(&ui.queue), "late page edits are discarded during a save");
    enqueue(EV_TARGET, 0, 0, "");
    check(bp_ui_next() == EV_TARGET, "the save ends without page edits");
    check(gtk_widget_is_sensitive(button("Crop")), "the page controls return after the save");
}

static GtkWidget *open_crop(void) {
    gtk_button_clicked(GTK_BUTTON(button("Crop")));
    pump();
    GtkWidget *dialog = crop_dialog();
    check(dialog != NULL, "Crop opens the Crop page dialog");
    return dialog;
}

static GtkEntry *edge(GtkWidget *dialog, int index) {
    return GTK_ENTRY(find(dialog, GTK_TYPE_ENTRY, edges[index]));
}

static void type_edges(GtkWidget *dialog, const char *const texts[4]) {
    for (int i = 0; i < 4; i++) {
        check(strcmp(gtk_entry_get_text(edge(dialog, i)), "0") == 0, "every edge starts at 0 each time");
        gtk_entry_set_text(edge(dialog, i), texts[i]);
    }
}

static void check_dialog_controls(void) {
    show_pages(3, 1);
    GtkWidget *dialog = open_crop();
    find(dialog, GTK_TYPE_LABEL, "Hide this much from each edge, in points (72 points = 1 inch). "
                                 "The hidden part stays in the file.");
    check(gtk_window_get_focus(GTK_WINDOW(dialog)) == GTK_WIDGET(edge(dialog, 0)), "typing starts at Left");
    for (int i = 1; i < 4; i++) {
        gtk_widget_child_focus(dialog, GTK_DIR_TAB_FORWARD);
        check(gtk_window_get_focus(GTK_WINDOW(dialog)) == GTK_WIDGET(edge(dialog, i)), "Tab follows the edges");
    }
    check(gtk_window_get_default_widget(GTK_WINDOW(dialog)) == find(dialog, GTK_TYPE_BUTTON, "Crop"),
          "Crop is the default button");
    check(gtk_window_get_modal(GTK_WINDOW(dialog)), "the dialog is modal");
    gtk_button_clicked(GTK_BUTTON(find(dialog, GTK_TYPE_BUTTON, "Cancel")));
    expect_nothing("Cancel sends nothing");
    dialog = open_crop();
    send_key(dialog, GDK_KEY_Escape, 0, GDK_KEY_PRESS);
    pump(); /* GTK closes the window a moment later. */
    expect_nothing("Escape sends nothing");
    release(GDK_KEY_Escape, 0);
}

static void check_dialog_text(void) {
    static const struct { const char *typed[4], *sent; } cases[] = {
        {{"10", "20", "30", "40"}, "10,20,30,40"},
        {{"", "  ", "0", "7"}, "0,0,0,7"},         /* A blank edge hides nothing. */
        {{" 5", "1.5", "-2", "x"}, " 5,1.5,-2,x"}, /* The caller explains what is wrong. */
    };
    for (guint i = 0; i < G_N_ELEMENTS(cases); i++) {
        show_pages(3, 2);
        GtkWidget *dialog = open_crop();
        type_edges(dialog, cases[i].typed);
        show_pages(3, 0); /* The page was chosen when the dialog opened. */
        send_key(dialog, GDK_KEY_Return, 0, GDK_KEY_PRESS);
        pump();
        check(!crop_dialog(), "Enter in a field accepts and closes the dialog");
        release(GDK_KEY_Return, 0);
        expect(PAGE_CROP, 2, 0, cases[i].sent, "Crop sends the edges as typed");
    }
    show_pages(3, 2);
    GtkWidget *dialog = open_crop();
    type_edges(dialog, cases[0].typed);
    gtk_button_clicked(GTK_BUTTON(find(dialog, GTK_TYPE_BUTTON, "Show whole page")));
    check(!crop_dialog(), "Show whole page closes the dialog");
    expect(PAGE_CROP, 2, 0, "", "Show whole page sends empty text");
}

static void check_held_crop(void) {
    show_pages(2, 0);
    gtk_widget_grab_focus(view.strip);
    press(GDK_KEY_c, CROP_KEYS);
    pump();
    GtkWidget *dialog = crop_dialog();
    check(dialog != NULL, "Ctrl+Shift+C opens the Crop page dialog");
    for (int i = 0; i < REPEATS; i++) press(GDK_KEY_c, CROP_KEYS);
    check(crop_dialog() == dialog, "a held shortcut opens one dialog");
    gtk_button_clicked(GTK_BUTTON(find(dialog, GTK_TYPE_BUTTON, "Cancel")));
    for (int i = 0; i < REPEATS; i++) press(GDK_KEY_c, CROP_KEYS);
    expect_nothing("a shortcut held since before the dialog does not open it again");
    release(GDK_KEY_c, CROP_KEYS);
    press(GDK_KEY_c, CROP_KEYS);
    check(crop_dialog() != NULL, "a fresh press opens the dialog again");
    release(GDK_KEY_c, CROP_KEYS);
    gtk_button_clicked(GTK_BUTTON(find(crop_dialog(), GTK_TYPE_BUTTON, "Cancel")));
    expect_nothing("the dialog closes");
}

int main(void) {
    g_setenv("GTK_IM_MODULE", "gtk-im-context-simple", TRUE); /* Others may handle keys later. */
    check(bp_ui_open() == 1, "the workspace opens");
    guint limit = g_timeout_add_seconds(LIMIT_SECONDS, expired, NULL);
    pump();
    check_turns(1, 0); /* The turn count must not be mistaken for a second page position. */
    check_turns(3, 2);
    check_stale_turn();
    check_disabled();
    check_dialog_controls();
    check_dialog_text();
    check_held_crop();
    g_source_remove(limit);
    bp_ui_close();
    check(ui.window == NULL, "the workspace closes");
    printf("linux_page_edits: %d checks passed\n", checks);
    return 0;
}
