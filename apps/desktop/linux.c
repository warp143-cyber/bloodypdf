/* Native GTK 3 workspace. Collects user actions and shows the document supplied by the caller. */
#include <locale.h>
#include <string.h>

#include "linux_actions.h"
#include "linux_layout.h"
#include "linux_page_crop.h"
#include "linux_photo.h"
#include "linux_style.h"
#include "linux_view.h"

/* Leave room for the focus ring, comparison labels and three lines of status on short displays. */
enum { SHORT_AREA = 600, PREVIEW_MIN = 120,
       SHORT_PREVIEW_MIN = 2 * BPC_PADDING_MIN + BPC_LABEL + BPC_PAGE_MIN };

static void widget_command(GtkWidget *widget, gpointer data) {
    (void)widget;
    run_command((Command)GPOINTER_TO_INT(data));
}

static gboolean shortcut(GtkAccelGroup *group, GObject *object, guint key, GdkModifierType mods, gpointer data) {
    (void)group, (void)object, (void)key, (void)mods;
    Command command = (Command)GPOINTER_TO_INT(data);
    gboolean edits_text = command == CMD_DELETE || command == CMD_LEFT || command == CMD_RIGHT;
    if (edits_text && gtk_widget_has_focus(ui.entry)) return FALSE;
    if (ui.repeated && runs_once(command)) return TRUE;
    run_command(command);
    return TRUE;
}

/* Any focus change by the user during a save or import cancels the pending restore. */
static void focus_changed(GtkWindow *window, GtkWidget *focus, gpointer data) {
    (void)window, (void)focus, (void)data;
    if (!ui.refreshing) ui.restore = NULL;
}

/* The strip may already hold the focus, so a click on it does not reach focus_changed. */
static gboolean strip_pressed(GtkWidget *widget, GdkEventButton *event, gpointer data) {
    (void)widget, (void)event, (void)data;
    ui.restore = NULL;
    return FALSE;
}

static void restore_focus(void) {
    GtkWidget *target = ui.restore;
    ui.restore = NULL;
    if (target && gtk_widget_is_sensitive(target) && gtk_widget_get_can_focus(target)) gtk_widget_grab_focus(target);
}

static void refresh_controls(void) {
    gboolean any = view.pages > 0;
    /* GTK drops the focus as soon as its control is disabled, so read it first. */
    GtkWidget *before = gtk_window_get_focus(GTK_WINDOW(ui.window));
    ui.refreshing = TRUE;
    gboolean enabled[CMD_BUTTONS] = {
        [CMD_ADD] = TRUE, [CMD_APPLY] = TRUE, [CMD_PHOTO] = TRUE, [CMD_DUPLICATE] = any, [CMD_DELETE] = any,
        [CMD_SAVE] = any && (ui.flags & CAN_SAVE), [CMD_EXPORT] = any,
        [CMD_UNDO] = (ui.flags & CAN_UNDO) != 0, [CMD_REDO] = (ui.flags & CAN_REDO) != 0,
        [CMD_LEFT] = view.selected > 0, [CMD_RIGHT] = view.selected + 1 < view.pages,
        [CMD_TURN_LEFT] = any, [CMD_TURN_RIGHT] = any, [CMD_CROP] = any,
        [CMD_ZOOM_OUT] = bpz_next(-1) != 0, [CMD_ZOOM_IN] = bpz_next(1) != 0, [CMD_FIT] = bpz_percent() > 0,
        [CMD_TOOLS] = !ui.tools_open,
    };
    char *text = any ? g_strdup_printf("Page %d of %d", view.selected + 1, view.pages) : g_strdup("No pages");
    for (int i = 0; i < CMD_BUTTONS; i++) gtk_widget_set_sensitive(ui.buttons[i], enabled[i] && !ui.saving);
    gtk_widget_set_can_focus(view.strip, any);
    gtk_label_set_text(GTK_LABEL(ui.position), text);
    atk_object_set_name(gtk_widget_get_accessible(view.strip), text);
    g_free(text);
    bpz_sync();
    /* Disabling the focused control must not strand keyboard users. */
    GtkWidget *focus = gtk_window_get_focus(GTK_WINDOW(ui.window));
    if (!focus || !gtk_widget_is_sensitive(focus) || !gtk_widget_get_can_focus(focus))
        gtk_widget_grab_focus(any ? view.strip : ui.buttons[CMD_ADD]);
    ui.refreshing = FALSE;
    if ((ui.saving || is_adding()) && !ui.restore && before != gtk_window_get_focus(GTK_WINDOW(ui.window)))
        ui.restore = before;
}

static void add_button(GtkWidget *row, Command command) {
    GtkWidget *button = gtk_button_new_with_label(commands[command].label);
    gtk_widget_set_tooltip_text(button, commands[command].tip);
    g_signal_connect(button, "clicked", G_CALLBACK(widget_command), GINT_TO_POINTER(command));
    gtk_box_pack_start(GTK_BOX(row), button, FALSE, FALSE, 0);
    ui.buttons[command] = button;
}

/* The key that opened the menu must be released before the menu reacts to it. Keys first pressed in the
 * menu never become ui.held while the menu consumes them, so held arrows still repeat. */
static gboolean menu_press(GtkWidget *menu, GdkEventKey *event, gpointer data) {
    (void)menu, (void)data;
    return ui.held != 0 && event->hardware_keycode == ui.held;
}

/* The menu button opens its own menu, so it takes no "clicked" handler. */
static void add_export_menu(GtkWidget *row) {
    GtkWidget *button = gtk_menu_button_new(), *menu = gtk_menu_new();
    gtk_button_set_label(GTK_BUTTON(button), commands[CMD_EXPORT].label);
    gtk_widget_set_tooltip_text(button, commands[CMD_EXPORT].tip);
    style_class(menu, "bp-menu");
    g_signal_connect(menu, "key-press-event", G_CALLBACK(menu_press), NULL);
    for (int i = CMD_PNG; i <= CMD_JPEG; i++) {
        GtkWidget *item = gtk_menu_item_new_with_label(commands[i].label);
        g_signal_connect(item, "activate", G_CALLBACK(widget_command), GINT_TO_POINTER(i));
        gtk_menu_shell_append(GTK_MENU_SHELL(menu), item);
    }
    gtk_widget_show_all(menu);
    gtk_menu_button_set_popup(GTK_MENU_BUTTON(button), menu);
    gtk_box_pack_start(GTK_BOX(row), button, FALSE, FALSE, 0);
    ui.buttons[CMD_EXPORT] = button;
}

static void build_toolbars(GtkWidget *column) {
    GtkWidget *top = gtk_box_new(GTK_ORIENTATION_HORIZONTAL, BP_GAP);
    GtkWidget *edit = gtk_box_new(GTK_ORIENTATION_HORIZONTAL, BP_GAP);
    GtkWidget *title = gtk_label_new("Workspace"), *label = gtk_label_new("Target size (MB)");
    if (style_work_area(ui.window).width <= 860) style_class(top, "compact");
    gtk_box_pack_start(GTK_BOX(column), top, FALSE, FALSE, 0);
    gtk_box_pack_start(GTK_BOX(column), edit, FALSE, FALSE, 0);
    gtk_box_pack_start(GTK_BOX(top), title, FALSE, FALSE, 4);
    add_button(top, CMD_ADD);
    add_button(top, CMD_SAVE);
    style_class(title, "title");
    style_class(ui.buttons[CMD_ADD], "primary");
    ui.entry = gtk_entry_new();
    g_object_set(ui.entry, "width-chars", 10, "placeholder-text", "No limit", "tooltip-text",
                 "Largest file size, for example 2MB or 500KB. A plain number means MB. Leave empty for no limit.", NULL);
    gtk_label_set_mnemonic_widget(GTK_LABEL(label), ui.entry);
    g_signal_connect(ui.entry, "activate", G_CALLBACK(widget_command), GINT_TO_POINTER(CMD_APPLY));
    gtk_box_pack_start(GTK_BOX(top), label, FALSE, FALSE, 4);
    gtk_box_pack_start(GTK_BOX(top), ui.entry, FALSE, FALSE, 0);
    add_button(top, CMD_APPLY);
    add_button(top, CMD_PHOTO);
    for (int i = CMD_UNDO; i <= CMD_CROP; i++) add_button(edit, (Command)i);
    add_export_menu(edit);
    int room = layout_room(column);
    layout_fit_top(top, title, label, room);
    layout_fit_edit(edit, PHOTO_LOSSY_NOTICE, room);
}

/* Wrap unbroken names in the hover text too. Fit the three-line status
 * and its larger tooltip in the smallest tested 800 by 450 work area. */
static gboolean show_status_tip(GtkWidget *widget, int x, int y, gboolean keyboard, GtkTooltip *tip, gpointer data) {
    (void)x, (void)y, (void)keyboard, (void)data;
    const char *text = gtk_label_get_text(GTK_LABEL(widget));
    if (!text || !*text) return FALSE;
    GtkWidget *label = gtk_label_new(text);
    g_object_set(label, "wrap", TRUE, "wrap-mode", PANGO_WRAP_WORD_CHAR, "max-width-chars", 55,
                 "single-line-mode", TRUE, "ellipsize", PANGO_ELLIPSIZE_MIDDLE, "lines", 13, "xalign", 0.0, NULL);
    gtk_widget_show(label);
    gtk_tooltip_set_custom(tip, label);
    return TRUE;
}

static void build_status(GtkWidget *column) {
    GtkWidget *row = gtk_box_new(GTK_ORIENTATION_HORIZONTAL, BP_GAP);
    ui.status = gtk_label_new("");
    g_signal_connect(ui.status, "query-tooltip", G_CALLBACK(show_status_tip), NULL);
    ui.position = gtk_label_new(NULL);
    /* set_status limits the lines. */
    g_object_set(ui.status, "wrap", TRUE, "wrap-mode", PANGO_WRAP_WORD_CHAR, "ellipsize", PANGO_ELLIPSIZE_MIDDLE,
                 "xalign", 0.0, NULL);
    atk_object_set_role(gtk_widget_get_accessible(ui.status), ATK_ROLE_STATUSBAR);
    gtk_box_pack_start(GTK_BOX(row), ui.status, TRUE, TRUE, 0);
    /* Attached first, because the position area is measured with the product font. */
    gtk_box_pack_start(GTK_BOX(column), row, FALSE, FALSE, 0);
    layout_add_position(row, PHOTO_LOSSY_NOTICE);
}

/* The page areas are drawn by hand, so screen readers need their purpose and keys spelled out. */
static void describe_view(GtkWidget *scrollbar) {
    AtkObject *preview = gtk_widget_get_accessible(view.preview);
    atk_object_set_role(preview, ATK_ROLE_IMAGE);
    atk_object_set_name(preview, "Page preview");
    atk_object_set_description(preview, "Shows the selected page. When a comparison is available, "
                                        "it shows both versions of the page. "
                                        "The arrow keys, Page Up, Page Down, Home and End move a page "
                                        "that is larger than its space.");
    /* refresh_controls names the strip after the selected page. */
    atk_object_set_description(gtk_widget_get_accessible(view.strip),
                               "Pages in order. Left, Right, Home and End select a page. "
                               "Ctrl+Left and Ctrl+Right move the selected page.");
    atk_object_set_name(gtk_widget_get_accessible(scrollbar), "Scroll pages");
}

/* The zoom controls share the row of the page scroll bar, so they take no height from the preview. */
static GtkWidget *zoom_row(GtkWidget *scrollbar) {
    static const char *const names[] = {"Zoom out", "Zoom in", "Fit page"};
    GtkWidget *row = gtk_box_new(GTK_ORIENTATION_HORIZONTAL, BP_GAP);
    style_class(row, "zoom");
    gtk_box_pack_start(GTK_BOX(row), scrollbar, TRUE, TRUE, 0);
    add_button(row, CMD_ZOOM_OUT);
    gtk_label_set_width_chars(GTK_LABEL(zoom.text), 5); /* Keeps the buttons still while the number changes. */
    gtk_box_pack_start(GTK_BOX(row), zoom.text, FALSE, FALSE, 0);
    add_button(row, CMD_ZOOM_IN);
    add_button(row, CMD_FIT);
    add_button(row, CMD_TOOLS);
    for (int i = CMD_ZOOM_OUT; i <= CMD_FIT; i++)
        atk_object_set_name(gtk_widget_get_accessible(ui.buttons[i]), names[i - CMD_ZOOM_OUT]);
    return row;
}

static void build_view(GtkWidget *column, int preview_min) {
    view.action = enqueue;
    view.adjust = gtk_adjustment_new(0, 0, 0, 0, 0, 0);
    view.preview = gtk_drawing_area_new();
    view.strip = gtk_drawing_area_new();
    GtkWidget *scrollbar = gtk_scrollbar_new(GTK_ORIENTATION_HORIZONTAL, view.adjust);
    describe_view(scrollbar);
    gtk_widget_set_size_request(view.preview, 320, preview_min);
    gtk_widget_set_size_request(view.strip, -1, view.strip_height);
    gtk_widget_add_events(view.strip, GDK_BUTTON_PRESS_MASK | GDK_BUTTON_RELEASE_MASK | GDK_BUTTON1_MOTION_MASK |
                                          GDK_KEY_PRESS_MASK | GDK_SCROLL_MASK | GDK_SMOOTH_SCROLL_MASK);
    g_signal_connect(view.preview, "draw", G_CALLBACK(bpv_draw_preview), NULL);
    /* Connected before bpv_press, which ends the emission. */
    g_signal_connect(view.strip, "button-press-event", G_CALLBACK(strip_pressed), NULL);
    g_object_connect(view.strip, "signal::draw", bpv_draw_strip, NULL, "signal::size-allocate", bpv_allocated, NULL,
                     "signal::button-press-event", bpv_press, NULL, "signal::button-release-event", bpv_release, NULL,
                     "signal::motion-notify-event", bpv_motion, NULL, "signal::scroll-event", bpv_scroll, NULL,
                     "signal::grab-broken-event", bpv_grab_broken, NULL, "signal::key-press-event", bpv_key, NULL, NULL);
    g_signal_connect_swapped(view.adjust, "value-changed", G_CALLBACK(gtk_widget_queue_draw), view.strip);
    gtk_box_pack_start(GTK_BOX(column), bpz_build(), TRUE, TRUE, 0);
    gtk_box_pack_start(GTK_BOX(column), view.strip, FALSE, FALSE, 0);
    gtk_box_pack_start(GTK_BOX(column), zoom_row(scrollbar), FALSE, FALSE, 0);
}

static void apply_style(void) {
    GtkCssProvider *provider = gtk_css_provider_new();
    gtk_css_provider_load_from_data(provider, stylesheet, -1, NULL);
    gtk_style_context_add_provider_for_screen(gdk_screen_get_default(), GTK_STYLE_PROVIDER(provider),
                                              GTK_STYLE_PROVIDER_PRIORITY_APPLICATION);
    g_object_unref(provider);
    g_object_set(gtk_settings_get_default(), "gtk-enable-animations", FALSE, NULL);
    style_class(ui.window, "bp");
}

static void add_shortcuts(void) {
    /* The plus sign needs Shift on many keyboards, and the number pad has its own keys. */
    static const struct { guint key; Command command; } more[] = {
        {GDK_KEY_equal, CMD_ZOOM_IN}, {GDK_KEY_KP_Add, CMD_ZOOM_IN}, {GDK_KEY_KP_Subtract, CMD_ZOOM_OUT},
        {GDK_KEY_KP_0, CMD_FIT}};
    GtkAccelGroup *group = gtk_accel_group_new();
    for (guint i = 0; i < G_N_ELEMENTS(commands); i++) {
        if (!commands[i].key) continue;
        GClosure *closure = g_cclosure_new(G_CALLBACK(shortcut), GINT_TO_POINTER(i), NULL);
        gtk_accel_group_connect(group, commands[i].key, commands[i].mods, 0, closure);
    }
    for (guint i = 0; i < G_N_ELEMENTS(more); i++) {
        GClosure *closure = g_cclosure_new(G_CALLBACK(shortcut), GINT_TO_POINTER(more[i].command), NULL);
        gtk_accel_group_connect(group, more[i].key, GDK_CONTROL_MASK, 0, closure);
    }
    gtk_window_add_accel_group(GTK_WINDOW(ui.window), group);
    g_object_unref(group);
}

int32_t bp_ui_open(void) {
    if (ui.window) return 1;
    /* The window never uses OpenGL. Without this, GTK on X11 can read the whole 3D driver from disk. */
    g_setenv("GDK_GL", "disable", FALSE);
    if (!gtk_init_check(NULL, NULL)) return 0;
    setlocale(LC_NUMERIC, "C"); /* GTK applies the user locale. Keep number parsing stable for the caller. */
    g_queue_init(&ui.queue);
    ui.applied = g_strdup("");
    ui.window = gtk_window_new(GTK_WINDOW_TOPLEVEL);
    gtk_window_set_title(GTK_WINDOW(ui.window), "Workspace");
    GdkRectangle area = style_work_area(ui.window);
    layout_default_size(area);
    g_signal_connect_swapped(ui.window, "delete-event", G_CALLBACK(raise_flag), &ui.quit);
    g_signal_connect(ui.window, "delete-event", G_CALLBACK(gtk_true), NULL); /* bp_ui_close destroys it. */
    g_signal_connect(ui.window, "key-press-event", G_CALLBACK(cancel_key), NULL);
    g_signal_connect(ui.window, "key-press-event", G_CALLBACK(repeated_press), NULL);
    track_keys();
    g_signal_connect(ui.window, "set-focus", G_CALLBACK(focus_changed), NULL);
    apply_style();
    add_shortcuts();
    gboolean is_short = area.height <= SHORT_AREA;
    /* Leave room for the window frame and wrapped status text on compact desktops. */
    view.thumb_height = layout_thumb_height(area.height);
    view.strip_height = view.thumb_height + 48;
    GtkWidget *column = gtk_box_new(GTK_ORIENTATION_VERTICAL, is_short ? SHORT_SPACE : BP_GAP);
    gtk_container_set_border_width(GTK_CONTAINER(column), is_short ? SHORT_SPACE : BP_MARGIN);
    gtk_container_add(GTK_CONTAINER(ui.window), column);
    build_toolbars(column);
    build_view(column, is_short ? SHORT_PREVIEW_MIN : PREVIEW_MIN);
    build_status(column);
    refresh_controls();
    gtk_widget_show_all(ui.window);
    gtk_window_present(GTK_WINDOW(ui.window));
    return 1;
}

/* One large page can take longer than an input drain, so nothing is rendered until resume_rendering. */
static void pause_rendering(void) {
    view.paused = TRUE;
    if (view.idle) g_source_remove(view.idle);
    view.idle = 0;
}

/* Draws made while paused could not schedule rendering. The idle work redraws whatever it renders. */
static void resume_rendering(void) {
    view.paused = FALSE;
    bpv_schedule();
}

/* Dispatches input that arrived while the caller worked. Input runs before idle thumbnail work,
 * which the deadline keeps short. */
static void drain_input(void) {
    gint64 deadline = g_get_monotonic_time() + 100 * G_TIME_SPAN_MILLISECOND;
    while (gtk_events_pending() && g_get_monotonic_time() < deadline) gtk_main_iteration();
}

/* Input made during an import was aimed at the pages shown before it. Painting makes enqueue drop
 * page edits, and a drag begun in that time must not finish on the new pages. */
static void drop_stale_edits(void) {
    ui.painting = TRUE;
    drain_input();
    ui.painting = FALSE;
    bpv_end_drag();
    zoom.dragging = FALSE;
}

int32_t bp_ui_next(void) {
    /* Read both before the drain, which can queue more files. */
    gboolean changed_pages = is_adding() || (ui.current && ui.current->kind == EV_PHOTO);
    gboolean grouped = add_follows();
    g_clear_pointer(&ui.current, g_free);
    /* Save clicks made during the write must be ignored, so dispatch them before saving is cleared. */
    if (ui.saving) {
        drain_input();
        bpv_end_drag();
        ui.saving = FALSE;
        refresh_controls();
        resume_rendering();
    }
    if (changed_pages) drop_stale_edits();
    ui.cancelled = FALSE;
    /* After the drain, so that Enter or Space typed during the work cannot press the control again.
     * Within a group the control is still disabled, so keep it for the last file. */
    if (!grouped) restore_focus();
    while (ui.window && !ui.quit) {
        Event *event = g_queue_pop_head(&ui.queue);
        if (!event) {
            gtk_main_iteration();
        } else if (!event_valid(event)) {
            if (is_output(event->kind))
                set_status("Nothing was saved. Check the pages and target size, then try again.");
            g_free(event);
        } else {
            ui.current = event;
            if (is_output(event->kind)) pause_rendering(); /* Until the next call, so Escape is seen in time. */
            if (event->kind == EV_ADD || event->kind == EV_PHOTO || is_output(event->kind)) show_pending(event);
            return event->kind;
        }
    }
    return 0;
}

/* Called after preparation and again after staging, before publishing. Returns 1 when the user pressed
 * Escape or asked to close since the event began. Escape is consumed, a close request stays set. */
int32_t bp_ui_cancel_pending(void) {
    if (!ui.window) return 0;
    drain_input();
    gboolean cancel = ui.cancelled || ui.quit;
    ui.cancelled = FALSE;
    return cancel ? 1 : 0;
}

uint64_t bp_ui_a(void) { return ui.current ? ui.current->a : 0; }
uint64_t bp_ui_b(void) {
    const Event *next = g_queue_peek_head(&ui.queue);
    if (is_adding()) return add_follows();
    if (ui.current && ui.current->kind == EV_TARGET) return next && next->kind == EV_SAVE;
    return ui.current ? ui.current->b : 0;
}
uint64_t bp_ui_len(void) { return ui.current ? strlen(ui.current->text) : 0; }

void bp_ui_copy(uint8_t *out, size_t n) {
    size_t length = (size_t)bp_ui_len();
    if (out && length) memcpy(out, ui.current->text, MIN(n, length));
}

void bp_ui_update(uint64_t pages, uint64_t selected, uint64_t flags, const uint8_t *status, size_t n) {
    if (!ui.window) return;
    int count = (int)MIN(pages, (uint64_t)G_MAXINT - 1);
    int chosen = count ? (int)MIN(selected, (uint64_t)count - 1) : 0;
    char *text = status && n ? g_utf8_make_valid((const char *)status, (gssize)n) : g_strdup("");
    photo_take_notice(text);
    set_status(text);
    g_free(text);
    /* A page that is only loaded again or moved in the order keeps its position. Another page starts at its top.
     * Undo and redo can put another page at the same place, so they start at the top too. */
    gboolean same = count == view.pages && chosen == view.selected;
    if (ui.current && ui.current->kind == BP_MOVE) same = ui.current->a == (uint64_t)view.selected;
    if (ui.current && (ui.current->kind == EV_UNDO || ui.current->kind == EV_REDO)) same = FALSE;
    if (!same) zoom.x = zoom.y = 0;
    if (!count) zoom.percent = 0;
    view.pages = count;
    view.selected = chosen;
    ui.flags = flags;
    bpv_sync_scroll();
    gtk_adjustment_clamp_page(view.adjust, (double)chosen * BPV_CELL, (chosen + 1.0) * BPV_CELL);
    refresh_controls();
    bpv_redraw();
}

void bp_ui_preview(const uint8_t *pdf, size_t n) {
    if (!ui.window) return;
    bpv_clear();
    if (pdf && n) bpv_load(pdf, n);
    bpv_redraw();
}

void bp_ui_close(void) {
    if (!ui.window) return;
    untrack_keys();
    close_dialog();
    bpv_end_drag();
    if (view.idle) g_source_remove(view.idle);
    if (zoom.idle) g_source_remove(zoom.idle);
    bpv_clear();
    gtk_widget_destroy(ui.window);
    while (gtk_events_pending()) gtk_main_iteration();
    g_queue_clear_full(&ui.queue, g_free);
    g_free(ui.current);
    g_free(ui.applied);
    memset(&ui, 0, sizeof ui);
    memset(&view, 0, sizeof view);
    memset(&zoom, 0, sizeof zoom);
    memset(&photo, 0, sizeof photo);
}
