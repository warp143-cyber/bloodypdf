/* Commands, event queue and file choosers for the GTK workspace. Included once, by linux.c. */
#ifndef BP_LINUX_ACTIONS_H
#define BP_LINUX_ACTIONS_H

#include <string.h>

#include "linux_view.h"

/* ABI event numbers. BP_MOVE and BP_SELECT come from linux_view.h. */
enum {
    EV_ADD = 1, EV_SAVE = 2, EV_DELETE = 4, EV_DUPLICATE = 5, EV_UNDO = 6, EV_REDO = 7, EV_TARGET = 9,
    EV_JPEG = 10, EV_PNG = 11, EV_PHOTO = 12, EV_TURN = 13, EV_CROP = 14
};
enum { CAN_UNDO = 1, CAN_REDO = 2, CAN_SAVE = 4 };

typedef enum {
    CMD_ADD, CMD_SAVE, CMD_UNDO, CMD_REDO, CMD_DUPLICATE, CMD_DELETE, CMD_LEFT, CMD_RIGHT,
    CMD_TURN_LEFT, CMD_TURN_RIGHT, CMD_CROP, CMD_EXPORT, CMD_APPLY, CMD_PHOTO,
    CMD_ZOOM_OUT, CMD_ZOOM_IN, CMD_FIT, CMD_TOOLS,
    CMD_BUTTONS, /* Every earlier command has a button. */
    CMD_PNG = CMD_BUTTONS, CMD_JPEG, CMD_QUIT
} Command;

typedef struct {
    int kind;
    uint64_t a, b;
    char text[];
} Event;

enum { KEY_HOOKS = 3 };

typedef struct {
    GtkWidget *window, *buttons[CMD_BUTTONS], *entry, *status, *position;
    GtkWidget *photo, *notice; /* Open Photo settings or Crop page dialog, and the photo quality notice. */
    GtkFileChooserNative *dialog;
    GQueue queue;
    Event *current;
    uint64_t flags;
    gboolean quit, painting;
    gboolean tools_open;
    gboolean saving, cancelled; /* An output event is with the caller, and Escape was pressed since. */
    gboolean refreshing;        /* Focus changes now come from refresh_controls, not the user. */
    GtkWidget *restore;         /* Control that lost focus only because the running save or import disabled it. */
    char *applied;   /* Target text last sent to the caller. */
    gulong key_hooks[KEY_HOOKS];
    guint lost_focus;
    guint16 held;      /* Hardware code of the last ordinary key pressed and not yet released, or 0. */
    gboolean repeated; /* The latest key press came from a key that was already down. */
    guint16 down;      /* Like held, but kept through focus changes and also set by keys pressed in menus. */
    guint16 opener;    /* Key that opened the current dialog and has not been released since, or 0. */
} Ui;

static Ui ui;

static void refresh_controls(void); /* In linux.c. */
static void open_photo_settings(void); /* In linux_photo.h. */
static void open_page_crop(void); /* In linux_page_crop.h. */

static gboolean bpz_blocked(void) {
    return ui.painting;
}

static const struct { const char *label, *tip; guint key; GdkModifierType mods; } commands[] = {
    [CMD_ADD] = {"Add files", "Add PDF files or photos (Ctrl+O)", GDK_KEY_o, GDK_CONTROL_MASK},
    [CMD_SAVE] = {"Save a copy", "Save a new PDF (Ctrl+S)", GDK_KEY_s, GDK_CONTROL_MASK},
    [CMD_UNDO] = {"Undo", "Undo the last edit (Ctrl+Z)", GDK_KEY_z, GDK_CONTROL_MASK},
    [CMD_REDO] = {"Redo", "Redo the last undone edit (Ctrl+Shift+Z)", GDK_KEY_z, GDK_CONTROL_MASK | GDK_SHIFT_MASK},
    [CMD_DUPLICATE] = {"Duplicate", "Duplicate the selected page (Ctrl+D)", GDK_KEY_d, GDK_CONTROL_MASK},
    [CMD_DELETE] = {"Delete", "Delete the selected page (Delete)", GDK_KEY_Delete, 0},
    [CMD_LEFT] = {"Move left", "Move the selected page left (Ctrl+Left)", GDK_KEY_Left, GDK_CONTROL_MASK},
    [CMD_RIGHT] = {"Move right", "Move the selected page right (Ctrl+Right)", GDK_KEY_Right, GDK_CONTROL_MASK},
    [CMD_TURN_LEFT] = {"Rotate left", "Turn the selected page left (Ctrl+L)", GDK_KEY_l, GDK_CONTROL_MASK},
    [CMD_TURN_RIGHT] = {"Rotate right", "Turn the selected page right (Ctrl+R)", GDK_KEY_r, GDK_CONTROL_MASK},
    [CMD_CROP] = {"Crop", "Hide the edges of the selected page (Ctrl+Shift+C)", GDK_KEY_c,
                  GDK_CONTROL_MASK | GDK_SHIFT_MASK},
    [CMD_EXPORT] = {"Export page", "Save the selected page as an image (Ctrl+E)", GDK_KEY_e, GDK_CONTROL_MASK},
    [CMD_APPLY] = {"Apply", "Use this target size (Enter in the field)", 0, 0},
    [CMD_PHOTO] = {"Photo settings", "Set paper, layout and quality for all photos (Ctrl+Shift+P)", GDK_KEY_p,
                   GDK_CONTROL_MASK | GDK_SHIFT_MASK},
    [CMD_ZOOM_OUT] = {"\u2212", "Zoom out (Ctrl+Minus)", GDK_KEY_minus, GDK_CONTROL_MASK},
    [CMD_ZOOM_IN] = {"+", "Zoom in (Ctrl+Plus)", GDK_KEY_plus, GDK_CONTROL_MASK},
    [CMD_FIT] = {"Fit", "Fit page (Ctrl+0)", GDK_KEY_0, GDK_CONTROL_MASK},
    [CMD_TOOLS] = {"Document Tools…", "Fill, label, protect or sign a PDF from disk (Ctrl+Shift+T)",
                   GDK_KEY_t, GDK_CONTROL_MASK | GDK_SHIFT_MASK},
    [CMD_PNG] = {"PNG image…", NULL, 0, 0},
    [CMD_JPEG] = {"JPEG image…", NULL, 0, 0},
    [CMD_QUIT] = {NULL, NULL, GDK_KEY_q, GDK_CONTROL_MASK},
};

static gboolean is_positional(int kind) {
    return kind == BP_MOVE || kind == EV_DELETE || kind == EV_DUPLICATE || kind == BP_SELECT || kind == EV_TURN ||
           kind == EV_CROP;
}

static gboolean is_output(int kind) {
    return kind == EV_SAVE || kind == EV_JPEG || kind == EV_PNG;
}

static gboolean is_adding(void) {
    return ui.current && ui.current->kind == EV_ADD;
}

/* The caller rebuilds the document view only after the last add of a group. */
static gboolean add_follows(void) {
    const Event *next = g_queue_peek_head(&ui.queue);
    return is_adding() && next && next->kind == EV_ADD;
}

static void enqueue(int kind, uint64_t a, uint64_t b, const char *text) {
    size_t length = text ? strlen(text) : 0;
    /* Page positions are only meaningful for the document now on screen. */
    if (is_positional(kind) && (ui.saving || ui.painting || !g_queue_is_empty(&ui.queue))) return;
    Event *event = g_malloc0(sizeof *event + length + 1);
    event->kind = kind;
    event->a = a;
    event->b = b;
    if (length) memcpy(event->text, text, length);
    g_queue_push_tail(&ui.queue, event);
}

/* Earlier queued events may have changed the document since this one was made. */
static gboolean event_valid(const Event *event) {
    uint64_t pages = (uint64_t)view.pages, need = 0;
    /* A turn carries its quarter turns in b, not a second page. */
    if (is_positional(event->kind)) return event->a < pages && (event->kind == EV_TURN || event->b < pages);
    if (event->kind == EV_JPEG || event->kind == EV_PNG) return pages > 0;
    if (event->kind == EV_UNDO) need = CAN_UNDO;
    if (event->kind == EV_REDO) need = CAN_REDO;
    if (event->kind == EV_SAVE) need = CAN_SAVE;
    return (ui.flags & need) == need;
}

/* Pango applies the line limit to each paragraph. Keep short multiline
 * messages intact. Treat longer lists as one wrapped paragraph instead. */
static void set_status(const char *text) {
    enum { LINES = 3 };
    GtkLabel *label = GTK_LABEL(ui.status);
    const char *rest = text;
    int parts = 1;
    while (parts <= LINES) {
        int end, next;
        pango_find_paragraph_boundary(rest, -1, &end, &next);
        if (next == end) break;
        rest += next;
        parts++;
    }
    gtk_label_set_single_line_mode(label, parts > LINES);
    gtk_label_set_lines(label, parts > 1 && parts <= LINES ? 1 : LINES);
    gtk_label_set_text(label, text);
    gtk_widget_set_tooltip_text(ui.status, text);
    atk_object_set_name(gtk_widget_get_accessible(ui.status), text);
}

static gboolean raise_flag(gpointer data) {
    *(gboolean *)data = TRUE;
    return G_SOURCE_REMOVE;
}

enum { PAINT_LIMIT_MS = 250 }; /* A hidden window may never paint, so the wait must end. */

typedef struct {
    gboolean drawn, done;
    guint timer;
} PaintWait;

static gboolean status_drawn(GtkWidget *widget, cairo_t *cr, gpointer data) {
    (void)widget, (void)cr;
    ((PaintWait *)data)->drawn = TRUE;
    return FALSE;
}

static void frame_painted(GdkFrameClock *clock, gpointer data) {
    (void)clock;
    PaintWait *wait = data;
    if (wait->drawn) wait->done = TRUE; /* Frames without the status text do not count. */
}

static gboolean paint_expired(gpointer data) {
    PaintWait *wait = data;
    wait->timer = 0;
    wait->done = TRUE;
    return G_SOURCE_REMOVE;
}

/* Runs the main loop until a frame with the current status text is painted, or the limit passes. */
static void wait_for_status_paint(void) {
    GdkFrameClock *clock = gtk_widget_get_frame_clock(ui.window);
    if (!clock || !gtk_widget_get_mapped(ui.status)) return;
    PaintWait wait = {FALSE, FALSE, 0};
    /* One large thumbnail can outlast the limit, so hold that work back until the frame is out. */
    gboolean rendering = view.idle != 0;
    if (rendering) g_source_remove(view.idle);
    view.idle = 0;
    g_object_ref(clock);
    gulong draw = g_signal_connect(ui.status, "draw", G_CALLBACK(status_drawn), &wait);
    gulong after = g_signal_connect(clock, "after-paint", G_CALLBACK(frame_painted), &wait);
    /* Ranked below redraw, so a frame that is already due wins over the limit. */
    wait.timer = g_timeout_add_full(GDK_PRIORITY_REDRAW + 10, PAINT_LIMIT_MS, paint_expired, &wait, NULL);
    gtk_widget_queue_draw(ui.status); /* Unchanged text would not request a frame. */
    while (!wait.done) gtk_main_iteration();
    if (wait.timer) g_source_remove(wait.timer);
    g_signal_handler_disconnect(clock, after);
    g_signal_handler_disconnect(ui.status, draw);
    g_object_unref(clock);
    gdk_display_flush(gtk_widget_get_display(ui.window)); /* The caller blocks before the loop could send it. */
    if (rendering) bpv_schedule();
}

/* The caller blocks this thread while it works, so the pending text must be on screen first. */
static void show_pending(const Event *event) {
    ui.saving = is_output(event->kind);
    if (ui.saving) refresh_controls();
    ui.cancelled = FALSE;
    set_status(event->kind == EV_ADD ? "Adding files…" :
               event->kind == EV_PHOTO ? "Applying photo settings…" :
               event->kind == EV_SAVE ? "Saving a copy…" : "Saving the page image…");
    ui.painting = TRUE;
    wait_for_status_paint();
    ui.painting = FALSE;
}

/* Escape belongs to the running save, so it must not reach other controls. */
static gboolean cancel_key(GtkWidget *widget, const GdkEventKey *event, gpointer data) {
    (void)widget, (void)data;
    if (!ui.saving || event->keyval != GDK_KEY_Escape) return FALSE;
    ui.cancelled = TRUE;
    return TRUE;
}

/* Key releases that go to another program are never reported here, so forget the held key when the
 * keyboard leaves. It stays when it moves to a dialog or menu of this program, which holds the GTK grab. */
static gboolean keyboard_left(GtkWidget *window) {
    GtkWidget *grab = gtk_grab_get_current();
    GtkWidget *owner = grab ? gtk_widget_get_toplevel(grab) : NULL;
    /* A closing dialog is already hidden and hands the keyboard back to the workspace. */
    return gtk_widget_get_visible(window) && (owner == window || !GTK_IS_WINDOW(owner));
}

/* Dialog dismissal may focus out and straight back into Workspace in one event batch. */
static gboolean reset_after_focus_change(gpointer data) {
    GtkWindow *window = GTK_WINDOW(data);
    if (!gtk_window_has_toplevel_focus(window)) ui.held = ui.down = ui.opener = 0;
    ui.lost_focus = 0;
    return G_SOURCE_REMOVE;
}

/* Sees the key events of every window in this program, including the private window of the native file
 * chooser. Runs before the handlers of the event and never consumes it. One key is enough, because
 * pressing another ordinary key ends the repeats of the first. */
static gboolean track_key(GSignalInvocationHint *hint, guint count, const GValue *values, gpointer data) {
    (void)hint, (void)count, (void)data;
    GtkWidget *widget = g_value_get_object(&values[0]);
    const GdkEvent *event = g_value_get_boxed(&values[1]);
    if (!event) return TRUE;
    /* An open menu consumes its keys before any window sees them, so note the key for every widget. */
    if (event->type == GDK_KEY_PRESS && !event->key.is_modifier) ui.down = event->key.hardware_keycode;
    /* A menu that already has the keyboard takes Escape before the workspace sees it. */
    if (event->type == GDK_KEY_PRESS && GTK_IS_MENU_SHELL(widget)) cancel_key(widget, &event->key, NULL);
    if (event->type == GDK_KEY_RELEASE) {
        guint16 code = event->key.hardware_keycode;
        if (code == ui.held) ui.held = 0;
        if (code == ui.down) ui.down = 0;
        if (code == ui.opener) ui.opener = 0;
    } else if (!GTK_IS_WINDOW(widget)) {
        return TRUE; /* The window passes the same event on to its controls. Count it once. */
    } else if (event->type == GDK_KEY_PRESS) {
        guint16 code = event->key.hardware_keycode;
        ui.repeated = code != 0 && code == ui.held;
        if (!event->key.is_modifier) ui.held = code;
    } else if (event->type == GDK_FOCUS_CHANGE && keyboard_left(widget)) {
        if (!ui.lost_focus && ui.held)
            ui.lost_focus = g_idle_add_full(G_PRIORITY_DEFAULT_IDLE, reset_after_focus_change,
                                            g_object_ref(widget), g_object_unref);
    }
    return TRUE; /* Keeps the hook until untrack_keys. */
}

static const char *const key_signals[KEY_HOOKS] = {"key-press-event", "key-release-event", "focus-out-event"};

/* Call after the first widget exists, which registers the signals. */
static void track_keys(void) {
    for (int i = 0; i < KEY_HOOKS; i++)
        ui.key_hooks[i] = g_signal_add_emission_hook(g_signal_lookup(key_signals[i], GTK_TYPE_WIDGET), 0,
                                                     track_key, NULL, NULL);
}

static void untrack_keys(void) {
    if (ui.lost_focus) g_source_remove(ui.lost_focus);
    for (int i = 0; i < KEY_HOOKS; i++)
        g_signal_remove_emission_hook(g_signal_lookup(key_signals[i], GTK_TYPE_WIDGET), ui.key_hooks[i]);
}

/* These run once per key press. Undo, redo, duplicate, moves and turns may repeat while held. */
static gboolean runs_once(Command command) {
    return command == CMD_ADD || command == CMD_SAVE || command == CMD_EXPORT || command == CMD_PHOTO ||
           command == CMD_DELETE || command == CMD_CROP || command == CMD_TOOLS;
}

/* Enter held to accept a dialog must not press the focused button that opened it. */
static gboolean repeated_press(GtkWidget *window, GdkEventKey *event, gpointer data) {
    (void)data;
    guint key = event->keyval;
    gboolean presses = key == GDK_KEY_Return || key == GDK_KEY_KP_Enter || key == GDK_KEY_ISO_Enter ||
                       key == GDK_KEY_space || key == GDK_KEY_KP_Space;
    if (!presses) return FALSE;
    GtkWidget *focus = gtk_window_get_focus(GTK_WINDOW(window));
    /* Open the menu while GTK still has the trigger event. Its delayed click loses the key press. */
    if (!ui.painting && !ui.saving && !ui.repeated && focus && focus == ui.buttons[CMD_EXPORT] &&
        !(event->state & gtk_accelerator_get_default_mod_mask())) {
        gtk_button_clicked(GTK_BUTTON(focus));
        return TRUE;
    }
    if (!ui.repeated) return FALSE;
    for (int i = 0; focus && i < CMD_BUTTONS; i++)
        if (ui.buttons[i] == focus) return runs_once((Command)i);
    return FALSE;
}

#include "linux_chooser.h" /* Here because its handlers use ui. */

static void close_dialog(void) {
    GtkFileChooserNative *dialog = ui.dialog;
    ui.opener = 0;
    g_clear_pointer(&ui.photo, gtk_widget_destroy);
    if (!dialog) return;
    ui.dialog = NULL;
    gtk_native_dialog_destroy(GTK_NATIVE_DIALOG(dialog));
    g_object_unref(dialog);
}

/* Sends the trimmed text as typed, even when malformed. The caller parses it and reports errors. */
static void apply_target(void) {
    char *text = g_strstrip(g_strdup(gtk_entry_get_text(GTK_ENTRY(ui.entry))));
    gtk_entry_set_text(GTK_ENTRY(ui.entry), text);
    g_free(ui.applied);
    ui.applied = text;
    enqueue(EV_TARGET, 0, 0, text);
}

static void dialog_response(GtkNativeDialog *dialog, int response, gpointer data) {
    GSList *paths = NULL;
    if (response == GTK_RESPONSE_ACCEPT) paths = gtk_file_chooser_get_filenames(GTK_FILE_CHOOSER(dialog));
    gboolean readable = TRUE;
    for (GSList *item = paths; item; item = item->next)
        readable = readable && g_utf8_validate(item->data, -1, NULL);
    if (!readable) set_status("A file name is not valid UTF-8, so nothing was done. Rename it and try again.");
    /* A typed target reaches the caller just before the save that depends on it. Sending it when the
     * dialog opens would let the caller's estimate freeze the dialog. */
    if (paths && readable && GPOINTER_TO_INT(data) == EV_SAVE &&
        strcmp(gtk_entry_get_text(GTK_ENTRY(ui.entry)), ui.applied) != 0) apply_target();
    for (GSList *item = paths; item && readable; item = item->next)
        enqueue(GPOINTER_TO_INT(data), 0, 0, item->data);
    g_slist_free_full(paths, g_free);
    close_dialog();
}

static void suggest_name(GtkFileChooser *chooser, int kind) {
    char *name = kind == EV_SAVE ? g_strdup("Copy.pdf") :
                 g_strdup_printf("Page %d.%s", view.selected + 1, kind == EV_PNG ? "png" : "jpg");
    gtk_file_chooser_set_current_name(chooser, name);
    /* Publication always refuses occupied paths. Never offer to replace a file. */
    gtk_file_chooser_set_do_overwrite_confirmation(chooser, FALSE);
    g_free(name);
}

static void open_dialog(int kind) {
    if (ui.dialog || ui.photo || ui.saving) return;
    if ((kind == EV_PNG || kind == EV_JPEG) && (ui.painting || !g_queue_is_empty(&ui.queue))) {
        set_status("Wait for the current files to finish, then select the page to export.");
        return;
    }
    gboolean add = kind == EV_ADD;
    const char *title = add ? "Add files" : kind == EV_SAVE ? "Save a copy" :
                        kind == EV_PNG ? "Export page as PNG" : "Export page as JPEG";
    ui.dialog = gtk_file_chooser_native_new(
        title, GTK_WINDOW(ui.window), add ? GTK_FILE_CHOOSER_ACTION_OPEN : GTK_FILE_CHOOSER_ACTION_SAVE,
        add ? "Add" : "Save", "Cancel");
    GtkFileChooser *chooser = GTK_FILE_CHOOSER(ui.dialog);
    if (add) {
        GtkFileFilter *filter = gtk_file_filter_new();
        gtk_file_filter_set_name(filter, "PDF files and photos");
        gtk_file_filter_add_mime_type(filter, "application/pdf");
        gtk_file_filter_add_mime_type(filter, "image/*");
        gtk_file_chooser_add_filter(chooser, filter);
        gtk_file_chooser_set_select_multiple(chooser, TRUE);
    } else {
        suggest_name(chooser, kind);
    }
    gtk_native_dialog_set_modal(GTK_NATIVE_DIALOG(ui.dialog), TRUE);
    g_signal_connect(ui.dialog, "response", G_CALLBACK(dialog_response), GINT_TO_POINTER(kind));
    gtk_native_dialog_show(GTK_NATIVE_DIALOG(ui.dialog));
    guard_dialog();
}

#include "linux_tools.h"

static void run_command(Command command) {
    static const int edits[CMD_BUTTONS] = {
        [CMD_UNDO] = EV_UNDO, [CMD_REDO] = EV_REDO, [CMD_DUPLICATE] = EV_DUPLICATE,
        [CMD_DELETE] = EV_DELETE, [CMD_LEFT] = BP_MOVE, [CMD_RIGHT] = BP_MOVE,
        [CMD_TURN_LEFT] = EV_TURN, [CMD_TURN_RIGHT] = EV_TURN};
    uint64_t page = (uint64_t)view.selected;
    /* The page to move to, or the clockwise quarter turns. */
    uint64_t target = command == CMD_LEFT ? page - 1 : command == CMD_RIGHT ? page + 1 :
                      command == CMD_TURN_LEFT ? 3 : command == CMD_TURN_RIGHT ? 1 : 0;
    Command control = command == CMD_PNG || command == CMD_JPEG ? CMD_EXPORT : command;
    if (command != CMD_QUIT && (ui.painting || (control < CMD_BUTTONS && !gtk_widget_is_sensitive(ui.buttons[control])))) return;
    switch (command) {
    case CMD_ADD: open_dialog(EV_ADD); break;
    case CMD_SAVE: open_dialog(EV_SAVE); break;
    case CMD_EXPORT: gtk_button_clicked(GTK_BUTTON(ui.buttons[CMD_EXPORT])); break; /* Opens the menu. */
    case CMD_PNG: open_dialog(EV_PNG); break;
    case CMD_JPEG: open_dialog(EV_JPEG); break;
    case CMD_APPLY: apply_target(); break;
    case CMD_PHOTO: open_photo_settings(); break;
    case CMD_CROP: open_page_crop(); break;
    case CMD_ZOOM_OUT: bpz_command(-1); break;
    case CMD_ZOOM_IN: bpz_command(1); break;
    case CMD_FIT: bpz_command(0); break;
    case CMD_TOOLS: open_document_tools(); break;
    case CMD_QUIT: ui.quit = TRUE; break;
    default: enqueue(edits[command], page, target, NULL);
    }
}

#endif
