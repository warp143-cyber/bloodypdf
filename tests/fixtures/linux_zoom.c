/* Checks the preview zoom of the GTK workspace: buttons, keys and wheel, the real size of a page, moving a large
 * page, Before and After, what keeps or resets the zoom, memory, resizing and layout.
 * Controls are found by accessible name and the page is measured in the drawn window, so no name of the zoom code
 * is used. Keys, wheel and pointer go through the X server. Needs a private X display, without a window manager.
 *
 * Set BLOODYPDF_LINUX_PDFIUM to the application's libpdfium.so. Build from the repository root:
 *   out="$(mktemp -d)"
 *   cp "$BLOODYPDF_LINUX_PDFIUM" "$out/libpdfium.so"
 *   cc -Wall -Wextra tests/fixtures/linux_zoom.c -o "$out/linux_zoom" \
 *      apps/desktop/linux_pdfium.c $(pkg-config --cflags --libs gtk+-3.0) -lm -ldl
 * Run each size on its own display:
 *   GDK_BACKEND=x11 xvfb-run -a -s "-screen 0 1440x960x24" "$out/linux_zoom"
 *   GDK_BACKEND=x11 xvfb-run -a -s "-screen 0 1280x800x24" "$out/linux_zoom"
 *   GDK_BACKEND=x11 xvfb-run -a -s "-screen 0 800x600x24" "$out/linux_zoom"
 *   GDK_BACKEND=x11 GDK_SCALE=2 xvfb-run -a -s "-screen 0 2880x1920x24" "$out/linux_zoom"
 * Repeat with GDK_DPI_SCALE=1.50 and the wide font described in linux_bounds.c.
 * Exit status 2 means that the X test extension is missing, so nothing was checked. */
#include <math.h>
#include <stdio.h>

#include "../../apps/desktop/linux.c"
#include "linux_zoom_input.h"
#include "linux_zoom_page.h"

enum { QUIET_MS = 60, READY_MS = 5000, LIMIT_SECONDS = 400, FLAGS = CAN_SAVE | CAN_UNDO };
enum { PAD = 24, PANE_LABEL = 24, PANE_GOAL = 96, PAD_MIN = 4 }; /* Margins of the preview before the zoom existed. */
enum { MEMORY_LIMIT_MB = 100 }; /* One whole A3 page at 400 percent takes 114 MB, or 456 MB at display scale 2. */

#define STATUS "Ready. original 3,000,000 B    estimate 1,900,000 B"

typedef enum {
    R_CONTROLS, R_KEYS, R_STEPS, R_SIZE, R_FIT, R_WHEEL_ZOOM, R_MOVE, R_STRIP, R_COMPARE, R_KEPT, R_LATE, R_SAVE,
    R_ODD, R_MEMORY, R_RESIZE, R_EFFECTS, R_LAYOUT, RULES
} Rule;

static const char *const rule_names[RULES] = {
    "controls", "keys", "steps", "actual size", "fit", "wheel zoom", "moving", "page strip", "before and after",
    "kept zoom", "late input", "running save", "unusual pages", "memory", "resizing", "no edits", "layout"};
static const int steps[] = {25, 33, 50, 67, 75, 100, 125, 150, 200, 300, 400};
enum { STEPS = G_N_ELEMENTS(steps) };

static int checks[RULES], failures[RULES];
static Rule rule;
static const char *stage = "open";
static GString *before_pdf, *after_pdf;
static const int everything[] = {LETTER, SECOND, A3, TURNED, TINY, HUGE_PAGE, STRIPES};

/* Continues after a failure, so that one run reports every broken rule. */
static gboolean check(gboolean passed, const char *what) {
    checks[rule]++;
    if (passed) return TRUE;
    failures[rule]++;
    fprintf(stderr, "linux_zoom: %s: %s: failed: %s\n", rule_names[rule], stage, what);
    return FALSE;
}

static gboolean near_to(double value, double wanted, double slack, const char *what) {
    if (check(fabs(value - wanted) <= slack, what)) return TRUE;
    fprintf(stderr, "  %.3f instead of %.3f, allowed difference %.3f\n", value, wanted, slack);
    return FALSE;
}

static gboolean expired(gpointer data) {
    (void)data;
    fprintf(stderr, "linux_zoom: %s: %s: timed out\n", rule_names[rule], stage);
    exit(1);
    return G_SOURCE_REMOVE;
}

static gboolean blocked; /* The caller works, so the window handles no input until the caller asks for it. */

/* Runs the main loop until nothing has happened for a while and no rendering is pending. */
static void settle(void) {
    if (blocked) return;
    gint64 now = g_get_monotonic_time(), last = now, most = now + READY_MS * G_TIME_SPAN_MILLISECOND;
    while (now < most && (view.idle || now - last < QUIET_MS * G_TIME_SPAN_MILLISECOND)) {
        /* gtk_main_iteration_do always returns TRUE here, so it cannot tell whether anything happened. */
        if (gtk_events_pending()) gtk_main_iteration(), last = g_get_monotonic_time();
        else g_usleep(1000);
        now = g_get_monotonic_time();
    }
}

/* Controls */

typedef struct {
    const char *name;
    GtkWidget *found;
} Search;

static void visit_control(GtkWidget *widget, gpointer data) {
    Search *search = data;
    if (search->found || !gtk_widget_get_mapped(widget)) return;
    if (GTK_IS_BUTTON(widget) && g_strcmp0(atk_object_get_name(gtk_widget_get_accessible(widget)), search->name) == 0)
        search->found = widget;
    if (GTK_IS_CONTAINER(widget)) gtk_container_forall(GTK_CONTAINER(widget), visit_control, search);
}

static GtkWidget *control(const char *name) {
    Search search = {name, NULL};
    visit_control(ui.window, &search);
    return search.found;
}

/* The one visible label that holds only a number and a percent sign. */
static void visit_percent(GtkWidget *widget, gpointer data) {
    GtkWidget **found = data;
    if (*found || !gtk_widget_get_mapped(widget)) return;
    if (GTK_IS_LABEL(widget) && g_regex_match_simple("^\\d+ ?%$", gtk_label_get_text(GTK_LABEL(widget)), 0, 0))
        *found = widget;
    if (GTK_IS_CONTAINER(widget)) gtk_container_forall(GTK_CONTAINER(widget), visit_percent, data);
}

static GtkWidget *percent_label(void) {
    GtkWidget *found = NULL;
    visit_percent(ui.window, &found);
    return found;
}

static int percent(void) {
    GtkWidget *label = percent_label();
    return label ? atoi(gtk_label_get_text(GTK_LABEL(label))) : 0;
}

static gboolean enabled(const char *name) {
    GtkWidget *button = control(name);
    return button && gtk_widget_is_sensitive(button);
}

static GdkRectangle box_of(GtkWidget *widget) {
    GdkRectangle box = {0, 0, gtk_widget_get_allocated_width(widget), gtk_widget_get_allocated_height(widget)};
    gtk_widget_translate_coordinates(widget, ui.window, 0, 0, &box.x, &box.y);
    return box;
}

static void click_at(double x, double y) {
    point_at(ui.window, x, y);
    press_button(LEFT_BUTTON, TRUE);
    press_button(LEFT_BUTTON, FALSE);
    settle();
}

static void click(const char *name) {
    GtkWidget *button = control(name);
    if (!button) return;
    GdkRectangle box = box_of(button);
    click_at(box.x + box.width / 2.0, box.y + box.height / 2.0);
}

/* Reaches a step from Fit with the buttons. */
static gboolean zoom_to(int wanted) {
    click("Fit page");
    if (percent() == wanted) click(wanted < 400 ? "Zoom in" : "Zoom out"); /* Fit can read the same without being the step. */
    for (int i = 0; i <= STEPS && percent() && percent() != wanted; i++)
        click(percent() < wanted ? "Zoom in" : "Zoom out");
    return check(percent() == wanted, "the buttons reach the wanted step");
}

/* The step after or before a zoom, or 0 at the limit. */
static int next_step(double from, int direction) {
    int found = 0;
    for (int i = 0; i < STEPS; i++) {
        if (direction > 0 && steps[i] > from) return steps[i];
        if (direction < 0 && steps[i] < from) found = steps[i];
    }
    return found;
}

/* Page */

static GdkRectangle preview_box(void) { return box_of(view.preview); }

/* Space for one page. In a comparison pane 0 is Before and pane 1 is After. */
static GdkRectangle pane_box(int pane, gboolean compared) {
    GdkRectangle box = preview_box();
    int pad = CLAMP((box.height - PANE_LABEL - PANE_GOAL) / 2, PAD_MIN, PAD);
    box = (GdkRectangle){box.x + PAD, box.y + pad, box.width - 2 * PAD, box.height - 2 * pad};
    if (!compared) return box;
    box.width = (box.width - PAD) / 2;
    box.x += pane * (box.width + PAD);
    box.y += PANE_LABEL;
    box.height -= PANE_LABEL;
    return box;
}

static cairo_surface_t *measured; /* The last picture that was measured. */

static Seen see_in(GdkRectangle box, int number, int side) {
    Picture shot = take_picture(ui.window);
    Seen seen = find_page(&shot, box, number, side);
    g_clear_pointer(&measured, cairo_surface_destroy);
    measured = shot.surface;
    return seen;
}

static Seen see(int number) { return see_in(preview_box(), number, 0); }

static Seen see_pane(int number, int pane, int side) {
    GdkRectangle box = preview_box();
    box.width /= 2;
    box.x += pane * box.width;
    return see_in(box, number, side);
}

/* Set BLOODYPDF_TEST_SHOTS to a folder to keep the last measured picture of every failure. */
static void keep_picture(void) {
    const char *folder = g_getenv("BLOODYPDF_TEST_SHOTS");
    static int count;
    if (!folder || !measured) return;
    char *path = g_strdup_printf("%s/failure-%03d.png", folder, ++count);
    cairo_surface_write_to_png(measured, path);
    fprintf(stderr, "  picture: %s\n", path);
    g_free(path);
}

static void say(const char *name, Seen seen) {
    if (strcmp(name, "before") != 0 && strcmp(name, "Before") != 0) keep_picture();
    fprintf(stderr, "  %s: %.4f pixels per point, page at %.1f,%.1f, in view %.1f,%.1f to %.1f,%.1f\n", name, seen.scale,
            seen.x, seen.y, seen.left, seen.top, seen.right, seen.bottom);
}

/* 100 percent is 96 pixels for 72 points. */
static double ratio_of(double shown) { return shown * 96 / 72 / 100; }

static void has_ratio(Seen now, double ratio, const char *what) {
    gboolean right = now.found && fabs(now.scale / ratio - 1) <= MAX(0.005, now.error) &&
                     fabs(now.scale_y / ratio - 1) <= MAX(0.005, now.error_y);
    if (check(right, what)) return;
    fprintf(stderr, "  %.4f across and %.4f down instead of %.4f, allowed %.1f%% and %.1f%%\n", now.scale, now.scale_y,
            ratio, 100 * MAX(0.005, now.error), 100 * MAX(0.005, now.error_y));
    say("page", now);
}

static gboolean same_place(Seen a, Seen b, const char *what) {
    gboolean same = a.found && b.found && fabs(moved_across(a, b)) <= 1.5 && fabs(moved_down(a, b)) <= 1.5 &&
                    fabs(a.scale / b.scale - 1) <= MAX(0.005, a.error + b.error);
    if (check(same, what)) return TRUE;
    say("before", a);
    say("after", b);
    return FALSE;
}

static gboolean moved(Seen from, Seen to, int across, int down, const char *what) {
    double dx = moved_across(from, to), dy = moved_down(from, to);
    gboolean right = from.found && to.found && (across ? dx * across > 2 : fabs(dx) <= 1.5) &&
                     (down ? dy * down > 2 : fabs(dy) <= 1.5);
    if (check(right, what)) return TRUE;
    say("before", from);
    say("after", to);
    return FALSE;
}

/* A page larger than its pane leaves no empty space, except for a scroll bar where the margins are small. */
static gboolean fills_pane(Seen seen, GdkRectangle pane) {
    int bar = PAD - (pane.y - box_of(view.preview).y);
    return seen.right - seen.left > pane.width - 4 && seen.bottom - seen.top > pane.height - bar - 4;
}

/* The largest zoom at which a pane still shows enough borders to measure a letter page. */
static int largest_measured(GdkRectangle pane) {
    double cells = pane.height / (cell_size(&samples[LETTER]) * ratio_of(100));
    return cells >= 9 ? 400 : 200;
}

/* True when that edge of the page is in view. */
static gboolean at_edge(Seen seen, int number, GtkPositionType edge) {
    const Sample *page = &samples[number];
    double slack = 2;
    switch (edge) {
    case GTK_POS_LEFT: return fabs(seen.left - seen.x) <= slack;
    case GTK_POS_TOP: return fabs(seen.top - seen.y) <= slack;
    case GTK_POS_RIGHT: return fabs(seen.right - seen.border - (page->width - seen.point) * seen.scale) <= slack;
    default: return fabs(seen.bottom - seen.border_y - (page->height - seen.point_y) * seen.scale_y) <= slack;
    }
}

static void show_pages(int selected) {
    bp_ui_update(G_N_ELEMENTS(everything), (uint64_t)selected, FLAGS, (const uint8_t *)STATUS, strlen(STATUS));
    settle();
}

/* In the order of the caller. Loading the same document again is what every edit does. */
static void reload(int selected, uint64_t mode) {
    bp_ui_preview((const uint8_t *)before_pdf->str, before_pdf->len);
    bp_ui_compare(mode, mode == BPC_TARGET ? (const uint8_t *)after_pdf->str : NULL, mode == BPC_TARGET ? after_pdf->len : 0);
    show_pages(selected);
}

static void clear_pages(void) {
    bp_ui_preview(NULL, 0);
    bp_ui_update(0, 0, 0, NULL, 0);
    settle();
}

/* Starts a rule or a part of one from a fresh document at Fit. */
static void start(Rule next, const char *name, int selected, uint64_t mode) {
    rule = next;
    stage = name;
    clear_pages();
    reload(selected, mode);
    click("Fit page");
    gtk_widget_grab_focus(view.strip);
    settle();
}

/* Rules */

static void check_empty(const char *name) {
    static const char *const names[] = {"Zoom out", "Zoom in", "Fit page"};
    stage = name;
    for (guint i = 0; i < G_N_ELEMENTS(names); i++) check(control(names[i]) && !enabled(names[i]), "the control is disabled");
    type_key(GDK_KEY_plus, GDK_CONTROL_MASK);
    type_key(GDK_KEY_minus, GDK_CONTROL_MASK);
    type_key(GDK_KEY_0, GDK_CONTROL_MASK);
    GdkRectangle box = preview_box();
    point_at(ui.window, box.x + box.width / 2.0, box.y + box.height / 2.0);
    turn_wheel(WHEEL_UP, 1, GDK_CONTROL_MASK);
    turn_wheel(WHEEL_DOWN, 1, 0);
    check(g_queue_is_empty(&ui.queue) && percent() == 0, "keys and wheel do nothing without a page");
}

static void check_tooltip(const char *name, const char *const *keys) {
    GtkWidget *button = control(name);
    char *tip = button ? gtk_widget_get_tooltip_text(button) : NULL;
    gboolean shown = FALSE;
    for (int i = 0; tip && keys[i]; i++) shown = shown || strstr(tip, keys[i]);
    if (!check(shown, "the tooltip shows the shortcut")) fprintf(stderr, "  %s: \"%s\"\n", name, tip ? tip : "");
    g_free(tip);
}

static void check_controls(void) {
    static const char *const out[] = {"Ctrl+-", "Ctrl+\342\210\222", "Ctrl+Minus", NULL};
    static const char *const in[] = {"Ctrl++", "Ctrl+Plus", NULL}, *const fit[] = {"Ctrl+0", NULL};
    static const char *const names[] = {"Zoom out", "Zoom in", "Fit page"};
    rule = R_CONTROLS;
    check_empty("before the first file");
    start(R_CONTROLS, "with a page", LETTER, BPC_OFF);
    for (guint i = 0; i < G_N_ELEMENTS(names); i++)
        if (!check(control(names[i]) != NULL, "the control is visible")) fprintf(stderr, "  no button \"%s\"\n", names[i]);
    check(percent_label() != NULL, "the current zoom is shown as text");
    double fitted = see(LETTER).scale * 75; /* Below 25 percent on a small screen. */
    check(enabled("Zoom in") && enabled("Zoom out") == (fitted > steps[0]), "every direction with a step is available");
    check_tooltip("Zoom out", out);
    check_tooltip("Zoom in", in);
    check_tooltip("Fit page", fit);
    if (control("Zoom out") && control("Zoom in") && control("Fit page") && percent_label()) {
        const char *plus = gtk_button_get_label(GTK_BUTTON(control("Zoom in")));
        const char *minus = gtk_button_get_label(GTK_BUTTON(control("Zoom out")));
        const char *label = gtk_button_get_label(GTK_BUTTON(control("Fit page")));
        int a = box_of(control("Zoom out")).x, b = box_of(percent_label()).x, c = box_of(control("Zoom in")).x;
        check(a < b && b < c && c < box_of(control("Fit page")).x, "the order is minus, zoom, plus, Fit");
        check(g_strcmp0(plus, "+") == 0 && (g_strcmp0(minus, "-") == 0 || g_strcmp0(minus, "\342\210\222") == 0) &&
              g_strcmp0(label, "Fit") == 0, "the labels are minus, plus and Fit");
    }
    bp_ui_preview(NULL, 0); /* The caller does this when the pages cannot be prepared. */
    show_pages(LETTER);
    check_empty("pages without a preview");
    clear_pages();
    check_empty("after the last page is removed");
}

typedef struct {
    const char *name;
    guint key;
    GdkModifierType mods;
    gboolean pad;
    int direction; /* 0 for Fit. */
} Shortcut;

static const Shortcut shortcuts[] = {
    {"Ctrl and plus", GDK_KEY_plus, GDK_CONTROL_MASK, FALSE, 1},
    {"Ctrl and minus", GDK_KEY_minus, GDK_CONTROL_MASK, FALSE, -1},
    {"Ctrl and equals", GDK_KEY_equal, GDK_CONTROL_MASK, FALSE, 1},
    {"Ctrl and minus on the number pad", GDK_KEY_KP_Subtract, GDK_CONTROL_MASK, FALSE, -1},
    {"Ctrl and plus on the number pad", GDK_KEY_KP_Add, GDK_CONTROL_MASK, FALSE, 1},
    {"Ctrl and plus with Num Lock", GDK_KEY_KP_Add, GDK_CONTROL_MASK, TRUE, 1},
    {"Ctrl and minus with Num Lock", GDK_KEY_KP_Subtract, GDK_CONTROL_MASK, TRUE, -1},
    {"Ctrl and 0", GDK_KEY_0, GDK_CONTROL_MASK, FALSE, 0},
    {"Ctrl and 0 with Num Lock", GDK_KEY_KP_0, GDK_CONTROL_MASK, TRUE, 0}};

/* The page is measured too, because the text alone could change without it. */
static void check_shortcut(const Shortcut *item, double fitted) {
    int from = percent();
    stage = item->name;
    if (!item->direction) zoom_to(200);
    Seen old = see(LETTER);
    if (item->pad) type_pad(item->key, item->mods);
    else type_key(item->key, item->mods);
    Seen now = see(LETTER);
    double wanted = item->direction ? ratio_of(next_step(from, item->direction)) : fitted;
    if (!check(old.found && now.found && fabs(old.scale / now.scale - 1) > 0.05, "the key changes the zoom"))
        say("before", old), say("after", now);
    has_ratio(now, wanted, "the key gives the right zoom");
}

static void check_keys(void) {
    start(R_KEYS, "start", LETTER, BPC_OFF);
    double fitted = see(LETTER).scale;
    zoom_to(100);
    for (guint i = 0; i < G_N_ELEMENTS(shortcuts); i++) check_shortcut(&shortcuts[i], fitted);

    stage = "typing in the size field";
    zoom_to(150);
    Seen old = see(LETTER);
    gtk_entry_set_text(GTK_ENTRY(ui.entry), "");
    gtk_widget_grab_focus(ui.entry);
    settle();
    check(gtk_widget_has_focus(ui.entry), "the field has the keyboard");
    static const guint typed[] = {GDK_KEY_1, GDK_KEY_0, GDK_KEY_minus, GDK_KEY_plus, GDK_KEY_equal, GDK_KEY_KP_Add,
                                  GDK_KEY_KP_Subtract, GDK_KEY_M, GDK_KEY_B};
    for (guint i = 0; i < G_N_ELEMENTS(typed); i++) type_key(typed[i], 0);
    type_pad(GDK_KEY_KP_0, 0);
    if (!check(strcmp(gtk_entry_get_text(GTK_ENTRY(ui.entry)), "10-+=+-MB0") == 0, "every typed character arrives"))
        fprintf(stderr, "  the field holds \"%s\"\n", gtk_entry_get_text(GTK_ENTRY(ui.entry)));
    same_place(old, see(LETTER), "typing leaves the page alone");
    type_key(GDK_KEY_Home, 0);
    type_key(GDK_KEY_Delete, 0);
    type_key(GDK_KEY_Left, 0);
    type_key(GDK_KEY_End, 0);
    type_key(GDK_KEY_BackSpace, 0);
    if (!check(strcmp(gtk_entry_get_text(GTK_ENTRY(ui.entry)), "0-+=+-MB") == 0, "Home, Delete, End and Backspace edit the text"))
        fprintf(stderr, "  the field holds \"%s\"\n", gtk_entry_get_text(GTK_ENTRY(ui.entry)));
    same_place(old, see(LETTER), "editing leaves the page alone");
    static const guint zoomed[] = {GDK_KEY_plus, GDK_KEY_equal, GDK_KEY_minus, GDK_KEY_0};
    for (guint i = 0; i < G_N_ELEMENTS(zoomed); i++) type_key(zoomed[i], GDK_CONTROL_MASK);
    check(strcmp(gtk_entry_get_text(GTK_ENTRY(ui.entry)), "0-+=+-MB") == 0, "the zoom keys do not type into the field");
    type_key(GDK_KEY_a, GDK_CONTROL_MASK);
    type_key(GDK_KEY_Delete, 0);
    check(*gtk_entry_get_text(GTK_ENTRY(ui.entry)) == 0, "Ctrl+A and Delete empty the field");
    check(g_queue_is_empty(&ui.queue), "typing sends no page edit");
}

static void check_limit(const char *button, guint key, unsigned wheel) {
    Seen old = see(LETTER);
    int shown = percent();
    check(control(button) && !enabled(button), "the button is disabled at its limit");
    type_key(key, GDK_CONTROL_MASK);
    GdkRectangle box = preview_box();
    point_at(ui.window, box.x + box.width / 2.0, box.y + box.height / 2.0);
    turn_wheel(wheel, 2, GDK_CONTROL_MASK);
    check(percent() == shown, "keys and wheel stop at the limit");
    same_place(old, see(LETTER), "the page stays at the limit");
}

/* A page whose Fit lies beyond the steps still reaches the nearest step. */
static void check_beyond(const char *name, int number, const char *blocked, const char *open, int wanted) {
    start(R_STEPS, name, number, BPC_OFF);
    double fitted = see(number).scale * 75;
    near_to(percent(), fitted, MAX(1, fitted / 150), "the text shows the percent of Fit"); /* Measured to a pixel or two. */
    if (fitted > steps[0] && fitted < steps[STEPS - 1]) {
        printf("SKIP: %s: Fit is %.0f percent on this screen\n", name, fitted);
        return;
    }
    check(control(blocked) && !enabled(blocked), "the direction without a step is disabled");
    check(enabled(open), "the other direction is available");
    click(open);
    check(percent() == wanted, "the first step is the nearest one");
    has_ratio(see(number), ratio_of(wanted), "the page has that size");
}

static void check_steps(void) {
    start(R_STEPS, "from Fit", LETTER, BPC_OFF);
    double fitted = see(LETTER).scale * 75;
    near_to(percent(), fitted, 1, "the text shows the percent of Fit");
    click("Zoom in");
    check(percent() == next_step(fitted, 1), "zoom in goes to the next larger step");
    click("Fit page");
    near_to(percent(), fitted, 1, "Fit returns to the same percent");
    click("Zoom out");
    if (fitted > steps[0]) check(percent() == next_step(fitted, -1), "zoom out goes to the next smaller step");
    else check(control("Zoom out") && !enabled("Zoom out"), "zoom out is disabled without a smaller step");

    stage = "all steps";
    zoom_to(100);
    for (int i = 0; i < STEPS && enabled("Zoom out"); i++) click("Zoom out");
    check(percent() == steps[0], "zoom out ends at 25 percent");
    check(enabled("Zoom in"), "zoom in is available at 25 percent");
    check_limit("Zoom out", GDK_KEY_minus, WHEEL_DOWN);
    for (int i = 0; i < STEPS; i++) {
        if (!check(percent() == steps[i], "the steps go up in order"))
            fprintf(stderr, "  %d%% instead of %d%%\n", percent(), steps[i]);
        has_ratio(see(LETTER), ratio_of(steps[i]), "the page is as large as the step says");
        if (i + 1 < STEPS) click("Zoom in");
    }
    check(enabled("Zoom out"), "zoom out is available at 400 percent");
    check_limit("Zoom in", GDK_KEY_plus, WHEEL_UP);
    for (int i = STEPS - 2; i >= 0; i--) {
        click("Zoom out");
        check(percent() == steps[i], "the steps go down in order");
    }

    stage = "keyboard at a limit";
    if (control("Zoom out") && zoom_to(33)) {
        gtk_widget_grab_focus(control("Zoom out"));
        settle();
        type_key(GDK_KEY_space, 0);
        for (int i = 0; i < 8 && percent() == 33; i++) settle(); /* GTK shows the press for 250 ms first. */
        GtkWidget *focus = gtk_window_get_focus(GTK_WINDOW(ui.window));
        if (!check(percent() == 25, "Space presses the button"))
            fprintf(stderr, "  %d%%, focus on %s\n", percent(), focus ? atk_object_get_name(gtk_widget_get_accessible(focus)) : "nothing"), keep_picture();
        check(focus && gtk_widget_is_sensitive(focus) && gtk_widget_has_focus(focus), "the keyboard is not stranded");
    }
    check_beyond("page larger than every step", HUGE_PAGE, "Zoom out", "Zoom in", 25);
    check_beyond("page smaller than every step", TINY, "Zoom in", "Zoom out", 400);
}

static void check_sharp(const char *what) {
    Picture shot = take_picture(ui.window);
    int blur = widest_blur(&shot, pane_box(0, FALSE));
    cairo_surface_destroy(shot.surface);
    if (!check(blur >= 0 && blur <= 1, what)) fprintf(stderr, "  %d pixels of blur, -1 means no border was found\n", blur);
}

static void check_size(void) {
    static const int pages[] = {LETTER, A3, TURNED};
    start(R_SIZE, "100 percent", LETTER, BPC_OFF);
    if (zoom_to(100)) {
        for (guint i = 0; i < G_N_ELEMENTS(pages); i++) {
            show_pages(pages[i]);
            has_ratio(see(pages[i]), 96 / 72.0, "72 points are 96 pixels");
        }
    }
    start(R_SIZE, "sharpness", STRIPES, BPC_OFF);
    check_sharp("Fit is drawn at the display resolution");
    static const int sharp[] = {33, 100, 400};
    for (guint i = 0; i < G_N_ELEMENTS(sharp); i++)
        if (zoom_to(sharp[i])) check_sharp("the zoomed page is drawn at the display resolution");
}

/* The place and size that a fitted page had before the zoom existed. */
static void check_fitted(int number, int pane, uint64_t mode, const char *what) {
    GdkRectangle box = pane_box(pane, mode != BPC_OFF);
    const Sample *page = &samples[number];
    double ratio = MIN(box.width / page->width, box.height / page->height);
    int side = pane && mode == BPC_TARGET ? SIDE : 0;
    Seen now = mode == BPC_OFF ? see(number) : see_pane(number, pane, side);
    has_ratio(now, ratio, what);
    near_to(now.left, box.x + (box.width - page->width * ratio) / 2, 1.5, "the fitted page is centered across");
    near_to(now.top, box.y + (box.height - page->height * ratio) / 2, 1.5, "the fitted page is centered down");
    near_to(now.right - now.left, page->width * ratio, 2, "the whole width is shown");
    if (!near_to(now.bottom - now.top, page->height * ratio, 2, "the whole height is shown")) say("page", now);
}

typedef struct {
    GtkOrientation orientation;
    GtkWidget *found;
} BarSearch;

static void visit_bar(GtkWidget *widget, gpointer data) {
    BarSearch *search = data;
    if (search->found || !gtk_widget_get_mapped(widget)) return;
    if (GTK_IS_SCROLLBAR(widget) && gtk_range_get_adjustment(GTK_RANGE(widget)) != view.adjust &&
        gtk_orientable_get_orientation(GTK_ORIENTABLE(widget)) == search->orientation)
        search->found = widget;
    if (GTK_IS_CONTAINER(widget)) gtk_container_forall(GTK_CONTAINER(widget), visit_bar, search);
}

/* A scroll bar of the page, not of the page strip. */
static GtkWidget *page_bar(GtkOrientation orientation) {
    BarSearch search = {orientation, NULL};
    visit_bar(ui.window, &search);
    return search.found;
}

static void check_fit(void) {
    static const int pages[] = {LETTER, A3, TURNED};
    for (guint i = 0; i < G_N_ELEMENTS(pages); i++) {
        rule = R_FIT;
        stage = "first view";
        clear_pages();
        reload(pages[i], BPC_OFF); /* Without pressing Fit, because it is the start value. */
        check_fitted(pages[i], 0, BPC_OFF, "the first view fits the page");
        near_to(percent(), see(pages[i]).scale * 75, 1, "the text shows the resulting percent");
        stage = "after zooming";
        if (zoom_to(200)) {
            click("Fit page");
            check_fitted(pages[i], 0, BPC_OFF, "Fit returns to the first view");
        }
        reload(pages[i], BPC_SAME);
        stage = "comparison";
        check_fitted(pages[i], 0, BPC_SAME, "Before fits its pane");
        check_fitted(pages[i], 1, BPC_SAME, "After fits its pane");
    }
    stage = "nothing to move";
    start(R_FIT, "nothing to move", LETTER, BPC_OFF);
    Seen old = see(LETTER);
    GdkRectangle box = pane_box(0, FALSE);
    double x = box.x + box.width / 2.0, y = box.y + box.height / 2.0;
    check(!page_bar(GTK_ORIENTATION_HORIZONTAL) && !page_bar(GTK_ORIENTATION_VERTICAL), "a fitted page has no scroll bars");
    point_at(ui.window, x, y);
    turn_wheel(WHEEL_DOWN, 3, 0);
    turn_wheel(WHEEL_DOWN, 3, GDK_SHIFT_MASK);
    drag_by(ui.window, x, y, 60, 40);
    same_place(old, see(LETTER), "wheel and dragging do not move a fitted page");
    check(g_queue_is_empty(&ui.queue), "wheel and dragging send nothing");
}

/* The page point under the pointer stays there, unless an edge of the page has reached the edge of its pane. */
static void check_anchor(int number, int pane, int side, gboolean compared, double x, double y, int direction, gboolean strict) {
    Seen old = compared ? see_pane(number, pane, side) : see(number);
    int from = percent(), wanted = next_step(from ? from : old.scale * 75, direction);
    point_at(ui.window, x, y);
    turn_wheel(direction > 0 ? WHEEL_UP : WHEEL_DOWN, 1, GDK_CONTROL_MASK);
    Seen now = compared ? see_pane(number, pane, side) : see(number);
    if (!check(wanted && percent() == wanted, "one wheel click is one step"))
        fprintf(stderr, "  from %d%% to %d%% instead of %d%%\n", from, percent(), wanted);
    /* The exact zoom, because a small error of a measured one grows with the distance. Fit is only measured. */
    double before = next_step(from - 1, 1) == from ? ratio_of(from) : old.scale, after = ratio_of(percent());
    double across_point = old.point + (x - old.border) / before, down_point = old.point_y + (y - old.border_y) / before;
    double dx = now.border + (across_point - now.point) * after - x, dy = now.border_y + (down_point - now.point_y) * after - y;
    gboolean across = fabs(dx) <= 3, down = fabs(dy) <= 3;
    if (!strict) {
        across = across || at_edge(now, number, GTK_POS_LEFT) || at_edge(now, number, GTK_POS_RIGHT);
        down = down || at_edge(now, number, GTK_POS_TOP) || at_edge(now, number, GTK_POS_BOTTOM);
    }
    if (check(old.found && now.found && across && down, "the page point under the pointer stays there")) return;
    fprintf(stderr, "  the point moved by %.1f,%.1f from %d%% to %d%% at %.0f,%.0f\n", dx, dy, from, percent(), x, y);
    say("before", old);
    say("after", now);
}

static void check_wheel_zoom(void) {
    static const double places[][2] = {{0.25, 0.3}, {0.8, 0.7}, {0.5, 0.5}};
    GdkRectangle box = pane_box(0, FALSE);
    for (guint i = 0; i < G_N_ELEMENTS(places); i++) {
        double x = box.x + box.width * places[i][0], y = box.y + box.height * places[i][1];
        start(R_WHEEL_ZOOM, "around the pointer", LETTER, BPC_OFF);
        if (!zoom_to(200)) continue;
        check_anchor(LETTER, 0, 0, FALSE, x, y, 1, TRUE);
        check_anchor(LETTER, 0, 0, FALSE, x, y, 1, TRUE);
        check_anchor(LETTER, 0, 0, FALSE, x, y, -1, TRUE);
        check_anchor(LETTER, 0, 0, FALSE, x, y, -1, TRUE);
        stage = "from Fit to the limits";
        click("Fit page");
        for (int n = 0; n < STEPS && enabled("Zoom in"); n++) check_anchor(LETTER, 0, 0, FALSE, x, y, 1, FALSE);
        for (int n = 0; n < STEPS && enabled("Zoom out"); n++) check_anchor(LETTER, 0, 0, FALSE, x, y, -1, FALSE);
    }
    start(R_WHEEL_ZOOM, "touchpad", LETTER, BPC_OFF);
    if (!zoom_to(100)) return;
    send_smooth(view.preview, 200, 100, -1, GDK_CONTROL_MASK);
    check(percent() > 100, "a whole step up zooms in");
    int now = percent();
    send_smooth(view.preview, 200, 100, 1, GDK_CONTROL_MASK);
    check(percent() < now, "a whole step down zooms out");
}

typedef struct {
    const char *name;
    guint key;
    int across, down; /* Direction in which the page moves on screen. */
} MoveKey;

static void check_move_keys(void) {
    static const MoveKey keys[] = {
        {"Down", GDK_KEY_Down, 0, -1}, {"Up", GDK_KEY_Up, 0, 1}, {"Right", GDK_KEY_Right, -1, 0},
        {"Left", GDK_KEY_Left, 1, 0}, {"Page Down", GDK_KEY_Page_Down, 0, -1}, {"Page Up", GDK_KEY_Page_Up, 0, 1}};
    gboolean reached = FALSE;
    stage = "keyboard";
    gtk_widget_grab_focus(ui.buttons[CMD_ADD]);
    for (int i = 0; i < 40 && !reached; i++) {
        type_key(GDK_KEY_Tab, 0);
        reached = gtk_widget_has_focus(view.preview);
    }
    check(reached, "Tab reaches a page that can move");
    GdkRectangle box = pane_box(0, FALSE);
    gtk_widget_grab_focus(view.strip);
    click_at(box.x + box.width / 2.0, box.y + box.height / 2.0);
    for (guint i = 0; i < G_N_ELEMENTS(keys); i++) {
        stage = keys[i].name;
        Seen old = see(LETTER);
        type_key(keys[i].key, 0);
        moved(old, see(LETTER), keys[i].across, keys[i].down, "the key moves the page after a click on it");
    }
    check(g_queue_is_empty(&ui.queue), "the keys send no page edit");
    stage = "keyboard after Fit";
    click("Fit page");
    GtkWidget *focus = gtk_window_get_focus(GTK_WINDOW(ui.window));
    check(focus && gtk_widget_is_sensitive(focus) && gtk_widget_has_focus(focus), "the keyboard is not stranded");
}

static void check_bar(GtkOrientation orientation, GtkPositionType begin, GtkPositionType end) {
    GtkWidget *bar = page_bar(orientation);
    gboolean across = orientation == GTK_ORIENTATION_HORIZONTAL;
    stage = across ? "horizontal scroll bar" : "vertical scroll bar";
    if (!check(bar != NULL, "a page larger than its pane has a scroll bar")) return;
    GtkAdjustment *adjust = gtk_range_get_adjustment(GTK_RANGE(bar));
    double low = gtk_adjustment_get_lower(adjust), high = gtk_adjustment_get_upper(adjust) - gtk_adjustment_get_page_size(adjust);
    gtk_adjustment_set_value(adjust, (low + high) / 2);
    settle();
    int from = 0, to = 0;
    GdkRectangle box = box_of(bar);
    gtk_range_get_slider_range(GTK_RANGE(bar), &from, &to);
    double middle = (from + to) / 2.0;
    Seen old = see(LETTER);
    drag_by(ui.window, across ? box.x + middle : box.x + box.width / 2.0, across ? box.y + box.height / 2.0 : box.y + middle,
            across ? 25 : 0, across ? 0 : 25);
    moved(old, see(LETTER), across ? -1 : 0, across ? 0 : -1, "dragging the slider moves the page");
    gtk_adjustment_set_value(adjust, high);
    settle();
    check(at_edge(see(LETTER), LETTER, end), "the end of the bar shows the end of the page");
    gtk_adjustment_set_value(adjust, low);
    settle();
    check(at_edge(see(LETTER), LETTER, begin), "the start of the bar shows the start of the page");
}

/* Goes far beyond each edge with the wheel. */
static void check_reach(GdkModifierType mods, GtkPositionType begin, GtkPositionType end) {
    enum { FAR = 400 }; /* One click moves only a few pixels in a short pane. */
    turn_wheel(WHEEL_DOWN, FAR, mods);
    Seen last = see(LETTER);
    check(at_edge(last, LETTER, end), "the wheel reaches the end of the page");
    turn_wheel(WHEEL_DOWN, 2, mods);
    same_place(last, see(LETTER), "the wheel stops at the end");
    turn_wheel(WHEEL_UP, FAR, mods);
    check(at_edge(see(LETTER), LETTER, begin), "the wheel reaches the start of the page");
}

static void check_move(void) {
    start(R_MOVE, "wheel", LETTER, BPC_OFF);
    if (!zoom_to(200)) return;
    GdkRectangle box = pane_box(0, FALSE), shown = box;
    Seen drawn = see(LETTER);
    shown.height = (int)(drawn.bottom - drawn.top); /* A scroll bar can cover the end of a short pane. */
    int zoom = largest_measured(shown);
    if (!zoom_to(zoom)) return;
    double x = box.x + box.width / 2.0, y = box.y + box.height / 2.0;
    Seen first = see(LETTER);
    check(fills_pane(first, box), "a large page fills its pane");
    point_at(ui.window, x, y);
    turn_wheel(WHEEL_DOWN, 1, 0);
    moved(first, see(LETTER), 0, -1, "the wheel moves down the page");
    turn_wheel(WHEEL_UP, 1, 0);
    same_place(first, see(LETTER), "the wheel moves back");
    turn_wheel(WHEEL_DOWN, 1, GDK_SHIFT_MASK);
    moved(first, see(LETTER), -1, 0, "Shift and the wheel move sideways");
    turn_wheel(WHEEL_UP, 1, GDK_SHIFT_MASK);
    same_place(first, see(LETTER), "Shift and the wheel move back");
    send_smooth(view.preview, 200, 60, 0.5, 0);
    moved(first, see(LETTER), 0, -1, "a touchpad moves down the page");
    check(percent() == zoom, "moving keeps the zoom");
    check_reach(0, GTK_POS_TOP, GTK_POS_BOTTOM);
    check_reach(GDK_SHIFT_MASK, GTK_POS_LEFT, GTK_POS_RIGHT);

    stage = "dragging";
    zoom_to(zoom);
    first = see(LETTER);
    drag_by(ui.window, x, y, -70, -45);
    Seen now = see(LETTER);
    near_to(moved_across(first, now), -70, 10, "the page follows the pointer across"); /* A drag may start late. */
    near_to(moved_down(first, now), -45, 10, "the page follows the pointer down");
    point_at(ui.window, x + 50, y + 30);
    settle();
    same_place(now, see(LETTER), "the page stays after the button is released");
    drag_by(ui.window, x, y, 70, 45);
    same_place(first, see(LETTER), "dragging back returns to the same place");

    check_bar(GTK_ORIENTATION_VERTICAL, GTK_POS_TOP, GTK_POS_BOTTOM);
    check_bar(GTK_ORIENTATION_HORIZONTAL, GTK_POS_LEFT, GTK_POS_RIGHT);
    zoom_to(zoom);
    check_move_keys();
}

/* Acts as the caller. An empty queue would block it. */
static void expect(int kind, uint64_t a, uint64_t b, const char *what) {
    if (!check(!g_queue_is_empty(&ui.queue), what)) return;
    int sent = bp_ui_next();
    if (!check(sent == kind && bp_ui_a() == a && bp_ui_b() == b, what))
        fprintf(stderr, "  event %d with %d and %d\n", sent, (int)bp_ui_a(), (int)bp_ui_b());
    check(g_queue_is_empty(&ui.queue), "nothing else is sent");
}

static void check_strip_at(const char *name, int zoomed) {
    enum { LAST = G_N_ELEMENTS(everything) - 1 };
    start(R_STRIP, name, SECOND, BPC_OFF);
    if (zoomed && !zoom_to(zoomed)) return;
    Seen old = see(SECOND);
    gtk_widget_grab_focus(view.strip);
    settle();
    static const struct { guint key; GdkModifierType mods; int kind; uint64_t a, b; } keys[] = {
        {GDK_KEY_Right, 0, BP_SELECT, 2, 0}, {GDK_KEY_Left, 0, BP_SELECT, 0, 0}, {GDK_KEY_End, 0, BP_SELECT, LAST, 0},
        {GDK_KEY_Home, 0, BP_SELECT, 0, 0}, {GDK_KEY_Left, GDK_CONTROL_MASK, BP_MOVE, 1, 0},
        {GDK_KEY_Right, GDK_CONTROL_MASK, BP_MOVE, 1, 2}, {GDK_KEY_Delete, 0, EV_DELETE, 1, 0}};
    for (guint i = 0; i < G_N_ELEMENTS(keys); i++) {
        type_key(keys[i].key, keys[i].mods);
        expect(keys[i].kind, keys[i].a, keys[i].b, "the key of the page strip still works");
    }
    same_place(old, see(SECOND), "the keys of the page strip do not move the page");
    GdkRectangle box = box_of(view.strip);
    double from = gtk_adjustment_get_value(view.adjust);
    gboolean longer = gtk_adjustment_get_upper(view.adjust) > gtk_adjustment_get_page_size(view.adjust);
    point_at(ui.window, box.x + box.width / 2.0, box.y + box.height / 2.0);
    turn_wheel(WHEEL_DOWN, 1, 0);
    check(!longer || gtk_adjustment_get_value(view.adjust) > from, "the wheel still scrolls the page strip");
    same_place(old, see(SECOND), "the wheel over the page strip does not move the page");
    if (!zoomed) return;
    stage = "page keys from the preview";
    box = pane_box(0, FALSE);
    click_at(box.x + box.width / 2.0, box.y + box.height / 2.0);
    type_key(GDK_KEY_Right, GDK_CONTROL_MASK);
    expect(BP_MOVE, 1, 2, "Ctrl+Right still moves the selected page");
    type_key(GDK_KEY_Delete, 0);
    expect(EV_DELETE, 1, 0, "Delete still deletes the selected page");
}

static void check_pair(int number, uint64_t mode, const char *what) {
    int side = mode == BPC_TARGET ? SIDE : 0, apart = pane_box(1, TRUE).x - pane_box(0, TRUE).x;
    Seen a = see_pane(number, 0, 0), b = see_pane(number, 1, side);
    gboolean same = a.found && b.found && fabs(a.scale / b.scale - 1) <= MAX(0.005, a.error + b.error) &&
                    fabs(moved_across(a, b) - apart) <= 1.5 && fabs(moved_down(a, b)) <= 1.5 &&
                    fabs(b.left - a.left - apart) <= 1.5 && fabs(b.right - a.right - apart) <= 1.5 &&
                    fabs(b.top - a.top) <= 1.5 && fabs(b.bottom - a.bottom) <= 1.5;
    if (check(same, what)) return;
    fprintf(stderr, "  the panes are %d apart\n", apart);
    say("Before", a);
    say("After", b);
}

static void check_compare_mode(uint64_t mode, const char *name) {
    int side = mode == BPC_TARGET ? SIDE : 0;
    start(R_COMPARE, name, LETTER, mode);
    check_pair(LETTER, mode, "both sides match at Fit");
    const int zooms[] = {25, 100, 200, largest_measured(pane_box(1, TRUE))};
    for (guint i = 0; i < G_N_ELEMENTS(zooms); i++) {
        if (!zoom_to(zooms[i])) return;
        check_pair(LETTER, mode, "both sides match at the step");
        has_ratio(see_pane(LETTER, 1, side), ratio_of(zooms[i]), "After has the size of the step");
    }
    for (int pane = 0; pane < 2; pane++) {
        GdkRectangle box = pane_box(pane, TRUE);
        double x = box.x + box.width / 2.0, y = box.y + box.height / 2.0;
        zoom_to(largest_measured(pane_box(1, TRUE)));
        Seen old = see_pane(LETTER, pane, pane ? side : 0);
        point_at(ui.window, x, y);
        turn_wheel(WHEEL_DOWN, 2, 0);
        moved(old, see_pane(LETTER, pane, pane ? side : 0), 0, -1, "the wheel moves either side");
        check_pair(LETTER, mode, "both sides match after the wheel");
        turn_wheel(WHEEL_DOWN, 2, GDK_SHIFT_MASK);
        check_pair(LETTER, mode, "both sides match after moving sideways");
        old = see_pane(LETTER, pane, pane ? side : 0);
        drag_by(ui.window, x, y, 50, 30);
        moved(old, see_pane(LETTER, pane, pane ? side : 0), 1, 1, "dragging moves either side");
        check_pair(LETTER, mode, "both sides match after dragging");
        zoom_to(200);
        check_anchor(LETTER, pane, pane ? side : 0, TRUE, box.x + box.width * 0.3, box.y + box.height * 0.6, 1, TRUE);
        check_pair(LETTER, mode, "both sides match after the wheel zoom");
        check_anchor(LETTER, pane, pane ? side : 0, TRUE, box.x + box.width * 0.7, box.y + box.height * 0.4, -1, TRUE);
        check_pair(LETTER, mode, "both sides match after zooming out");
    }
}

/* The size limit can make After differ in size, and it can fail to open. */
static void check_odd_after(void) {
    static const int swapped[] = {TURNED};
    GString *other = sample_pdf(swapped, 1, SIDE);
    start(R_COMPARE, "After of another size", LETTER, BPC_OFF);
    bp_ui_compare(BPC_TARGET, (const uint8_t *)other->str, other->len);
    show_pages(LETTER);
    const int zooms[] = {0, 100, largest_measured(pane_box(1, TRUE))};
    for (guint i = 0; i < G_N_ELEMENTS(zooms); i++) {
        if (zooms[i] && !zoom_to(zooms[i])) break;
        GdkRectangle box = preview_box();
        box.width /= 2;
        Seen a = see_in(box, LETTER, 0);
        box.x += box.width;
        Picture shot = take_picture(ui.window);
        /* The page number is its place in this file, but its color still names the sample. */
        Seen b = find_page(&shot, box, TURNED, SIDE);
        cairo_surface_destroy(shot.surface);
        if (!check(a.found && b.found && fabs(a.scale / b.scale - 1) <= MAX(0.005, a.error + b.error), "both sides have one zoom"))
            say("Before", a), say("After", b);
        GdkRectangle left = pane_box(0, TRUE), right = pane_box(1, TRUE);
        check(a.left >= left.x - 1 && a.right <= left.x + left.width + 1 && b.left >= right.x - 1 &&
              b.right <= right.x + right.width + 1, "each page stays in its pane");
    }
    g_string_free(other, TRUE);
    stage = "After that cannot be opened";
    bp_ui_compare(BPC_TARGET, (const uint8_t *)"broken", 6);
    show_pages(LETTER);
    if (!zoom_to(200)) return;
    has_ratio(see_pane(LETTER, 0, 0), ratio_of(200), "Before still zooms");
}

static void check_compare(void) {
    check_compare_mode(BPC_SAME, "original with itself");
    check_compare_mode(BPC_TARGET, "original with a smaller file");
    check_odd_after();
}

/* The point of the page at the top of its pane. */
static double top_point(Seen seen) { return seen.point_y - (seen.border_y - seen.top) / seen.scale_y; }

static void check_kept(void) {
    start(R_KEPT, "another page", LETTER, BPC_OFF);
    if (!zoom_to(200)) return;
    GdkRectangle box = pane_box(0, FALSE);
    double x = box.x + box.width / 2.0, y = box.y + box.height / 2.0;
    Seen old = see(LETTER);
    check(!at_edge(old, LETTER, GTK_POS_TOP), "the page starts away from its top");
    static const int others[] = {SECOND, A3, LETTER};
    for (guint i = 0; i < G_N_ELEMENTS(others); i++) {
        show_pages(others[i]);
        check(percent() == 200, "the zoom stays when another page is selected");
        Seen now = see(others[i]);
        has_ratio(now, ratio_of(200), "the other page is drawn at that zoom");
        check(at_edge(now, others[i], GTK_POS_TOP), "another page starts at its top");
        point_at(ui.window, x, y);
        turn_wheel(WHEEL_DOWN, 2, 0);
        check(!at_edge(see(others[i]), others[i], GTK_POS_TOP), "the page moves on from its top");
    }

    stage = "same page again";
    old = see(LETTER);
    show_pages(LETTER);
    same_place(old, see(LETTER), "a new status keeps the position");
    reload(LETTER, BPC_OFF);
    check(percent() == 200, "a reload keeps the zoom");
    same_place(old, see(LETTER), "a reload keeps the position");
    turn_wheel(WHEEL_DOWN, 1, GDK_SHIFT_MASK);
    old = see(LETTER);
    reload(LETTER, BPC_OFF);
    same_place(old, see(LETTER), "a reload keeps the sideways position");

    stage = "a comparison appears";
    double top = top_point(old);
    reload(LETTER, BPC_TARGET);
    check(percent() == 200, "the comparison keeps the zoom");
    Seen now = see_pane(LETTER, 0, 0);
    near_to(top_point(now), top, 1, "the comparison keeps the position");
    check_pair(LETTER, BPC_TARGET, "both sides start alike");
    reload(LETTER, BPC_OFF);
    now = see(LETTER);
    near_to(top_point(now), top, 1, "the position stays when the comparison ends");

    stage = "selected page moved in the order";
    static const int moved_right[] = {SECOND, LETTER};
    GString *order = sample_pdf(moved_right, 2, 0);
    old = see(LETTER);
    type_key(GDK_KEY_Right, GDK_CONTROL_MASK);
    expect(BP_MOVE, 0, 1, "Ctrl+Right moves the zoomed page in the order");
    bp_ui_preview((const uint8_t *)order->str, order->len);
    show_pages(1);
    check(percent() == 200, "moving a page in the order keeps the zoom");
    same_place(old, see(LETTER), "the same page keeps its position");
    enqueue(EV_TARGET, 0, 0, ""); /* The next event ends the move. */
    expect(EV_TARGET, 0, 0, "the caller goes on");
    bp_ui_preview((const uint8_t *)order->str, order->len);
    show_pages(0);
    check(at_edge(see(SECOND), SECOND, GTK_POS_TOP), "the other page starts at its top");
    g_string_free(order, TRUE);

    stage = "page turned by an edit";
    static const int turned[] = {TURNED, SECOND};
    GString *other = sample_pdf(turned, 2, 0);
    bp_ui_preview((const uint8_t *)other->str, other->len);
    show_pages(0);
    check(percent() == 200, "an edit keeps the zoom");
    now = see(TURNED);
    has_ratio(now, ratio_of(200), "the edited page is drawn at that zoom");
    check(fills_pane(now, box), "the edited page fills its pane");

    stage = "selected page deleted";
    turn_wheel(WHEEL_DOWN, 1, 0);
    bp_ui_preview((const uint8_t *)before_pdf->str, before_pdf->len);
    bp_ui_update(G_N_ELEMENTS(everything) - 1, LETTER, FLAGS, (const uint8_t *)STATUS, strlen(STATUS));
    settle();
    check(percent() == 200, "a deletion keeps the zoom");
    check(at_edge(see(LETTER), LETTER, GTK_POS_TOP), "the page that takes its place starts at its top");
    g_string_free(other, TRUE);

    stage = "document cleared";
    clear_pages();
    reload(LETTER, BPC_OFF);
    check_fitted(LETTER, 0, BPC_OFF, "the next document starts at Fit");
    near_to(percent(), see(LETTER).scale * 75, 1, "the text shows the percent of Fit");
}

/* Starts an event as the caller sees it. A real one follows a click or key. */
static void begin_event(int kind) {
    enqueue(kind, 0, 0, "unused");
    check(bp_ui_next() == kind, "the caller gets the event");
}

/* Undo and redo can bring another page to the same place without changing the count. */
static void check_replaced(int kind, const char *name) {
    static const int others[] = {SECOND, LETTER};
    GString *other = sample_pdf(others, 2, 0);
    start(R_KEPT, name, LETTER, BPC_OFF);
    bp_ui_update(2, 0, FLAGS | CAN_REDO, NULL, 0);
    if (zoom_to(200)) {
        check(!at_edge(see(LETTER), LETTER, GTK_POS_TOP), "the page starts away from its top");
        begin_event(kind);
        bp_ui_preview((const uint8_t *)other->str, other->len);
        bp_ui_update(2, 0, FLAGS | CAN_REDO, NULL, 0);
        settle();
        check(percent() == 200, "the zoom stays");
        Seen now = see(SECOND);
        check(at_edge(now, SECOND, GTK_POS_TOP) && at_edge(now, SECOND, GTK_POS_LEFT), "the other page starts at its top left");
    }
    begin_event(EV_TARGET);
    g_string_free(other, TRUE);
}

/* The page starts at its top left, drawn at the shown zoom. Works in a pane too short for two borders. */
static gboolean at_corner(int number) {
    Picture shot = take_picture(ui.window);
    GdkRectangle box = pane_box(0, FALSE);
    double across = first_cell(&shot, box, FALSE, number, 0), down = first_cell(&shot, box, TRUE, number, 0);
    double wanted = cell_size(&samples[number]) * ratio_of(percent());
    cairo_surface_destroy(shot.surface);
    return fabs(across - wanted) <= 1.5 && fabs(down - wanted) <= 1.5;
}

/* Moves down, sends the key of an edit and shows the document that the caller makes from it. */
static void edit_by_key(int shown, guint key, GdkModifierType mods, int kind, const GString *pdf, uint64_t flags) {
    GdkRectangle box = pane_box(0, FALSE);
    point_at(ui.window, box.x + box.width / 2.0, box.y + box.height / 2.0);
    turn_wheel(WHEEL_DOWN, 3, 0);
    check(!at_corner(shown), "the page is away from its top left before the key");
    type_key(key, mods);
    if (check(!g_queue_is_empty(&ui.queue), "the key sends the edit")) check(bp_ui_next() == kind, "it is the right edit");
    bp_ui_preview((const uint8_t *)pdf->str, pdf->len);
    bp_ui_compare(BPC_OFF, NULL, 0);
    bp_ui_update(G_N_ELEMENTS(everything), LETTER, flags, (const uint8_t *)STATUS, strlen(STATUS));
    settle();
    check(percent() == 400, "the zoom stays");
}

/* The same page stays selected here. Undo and redo still go to its top left. */
static void check_turn_undone(void) {
    static const int turned[] = {TURNED, SECOND, A3, TURNED, TINY, HUGE_PAGE, STRIPES};
    GString *other = sample_pdf(turned, G_N_ELEMENTS(turned), 0);
    start(R_KEPT, "page turned", LETTER, BPC_OFF);
    if (zoom_to(400)) {
        edit_by_key(LETTER, GDK_KEY_r, GDK_CONTROL_MASK, EV_TURN, other, FLAGS);
        stage = "undo of a turn";
        edit_by_key(TURNED, GDK_KEY_z, GDK_CONTROL_MASK, EV_UNDO, before_pdf, CAN_SAVE | CAN_REDO);
        check(at_corner(LETTER), "the page starts at its top left");
        stage = "redo of a turn";
        edit_by_key(LETTER, GDK_KEY_z, GDK_CONTROL_MASK | GDK_SHIFT_MASK, EV_REDO, other, FLAGS);
        check(at_corner(TURNED), "the page starts at its top left");
        begin_event(EV_TARGET);
    }
    g_string_free(other, TRUE);
}

/* The part of a pane that no scroll bar covers. */
static GdkRectangle open_box(int pane, gboolean compared) {
    enum { EDGE = 2 };
    GdkRectangle box = pane_box(pane, compared);
    GtkWidget *across = page_bar(GTK_ORIENTATION_HORIZONTAL), *down = page_bar(GTK_ORIENTATION_VERTICAL);
    if (across) box.height = MIN(box.height, box_of(across).y - box.y);
    if (down) box.width = MIN(box.width, box_of(down).x - box.x);
    return (GdkRectangle){box.x + EDGE, box.y + EDGE, box.width - 2 * EDGE, box.height - 2 * EDGE};
}

static void none(int pixels, const char *what) {
    if (!check(pixels == 0, what)) fprintf(stderr, "  %d pixels at %d%%\n", pixels, percent());
}

/* A drawing left from before the save would be blurred or incomplete, so a new one is made to compare with. */
static void check_shown(uint64_t mode) {
    gboolean compared = mode != BPC_OFF;
    Picture shot = take_picture(ui.window);
    reload(LETTER, mode);
    Picture fresh = take_picture(ui.window);
    for (int pane = 0; pane <= compared; pane++) {
        GdkRectangle box = open_box(pane, compared);
        none(blank_pixels(&shot, box, LETTER, pane && mode == BPC_TARGET ? SIDE : 0), "no part of the page is blank");
        none(different_pixels(&shot, &fresh, box), "the page is drawn as after loading it again");
    }
    cairo_surface_destroy(shot.surface);
    cairo_surface_destroy(fresh.surface);
}

static const char *const zoom_buttons[] = {"Zoom out", "Zoom in", "Fit page"};

static void use_disabled(void) {
    static const guint keys[] = {GDK_KEY_plus, GDK_KEY_equal, GDK_KEY_KP_Add, GDK_KEY_0, GDK_KEY_minus, GDK_KEY_KP_Subtract};
    for (guint i = 0; i < G_N_ELEMENTS(zoom_buttons); i++) click(zoom_buttons[i]);
    for (guint i = 0; i < G_N_ELEMENTS(keys); i++) type_key(keys[i], GDK_CONTROL_MASK);
}

static void use_page(double x, double y) {
    static const guint keys[] = {GDK_KEY_Down, GDK_KEY_Right, GDK_KEY_Page_Down, GDK_KEY_Up, GDK_KEY_Left};
    point_at(ui.window, x, y);
    turn_wheel(WHEEL_DOWN, 3, 0);
    turn_wheel(WHEEL_DOWN, 2, GDK_SHIFT_MASK);
    drag_by(ui.window, x, y, -40, -25);
    for (guint i = 0; i < G_N_ELEMENTS(keys); i++) type_key(keys[i], 0);
}

typedef struct {
    const char *name;
    gboolean blocked; /* All input waits until the caller asks for it, as during a long write. */
    int from;
    unsigned wheel;        /* With Ctrl. The page stays larger than its pane, whether or not this zooms. */
    uint64_t mode, result; /* The comparison before and after the save. */
} SaveCase;

static void check_save(const SaveCase *item) {
    start(R_SAVE, item->name, LETTER, item->mode);
    if (!zoom_to(item->from)) return;
    gboolean compared = item->mode != BPC_OFF;
    GdkRectangle box = pane_box(0, compared);
    double x = box.x + box.width / 2.0, y = box.y + box.height / 2.0;
    click_at(x, y);
    begin_event(EV_SAVE);
    const Event *save = ui.current;
    show_pages(LETTER);
    for (guint i = 0; i < G_N_ELEMENTS(zoom_buttons); i++) check(!enabled(zoom_buttons[i]), "the control is disabled");
    blocked = item->blocked;
    Picture before = take_picture(ui.window);
    use_disabled();
    check(bp_ui_cancel_pending() == 0, "nothing cancels the save");
    Picture after = take_picture(ui.window);
    check(percent() == item->from, "a disabled control does not zoom");
    none(different_pixels(&before, &after, open_box(0, compared)), "a disabled control does not move the page");
    cairo_surface_destroy(before.surface);
    cairo_surface_destroy(after.surface);
    use_page(x, y);
    point_at(ui.window, x, y);
    turn_wheel(item->wheel, 2, GDK_CONTROL_MASK);
    use_page(x, y);
    check(g_queue_is_empty(&ui.queue) && ui.current == save && ui.saving, "the caller hears nothing during the save");
    check(bp_ui_cancel_pending() == 0, "the page still cancels nothing");
    use_page(x, y); /* Arrives with the last drain when the caller blocks. */
    if (item->result != item->mode)
        bp_ui_compare(item->result, (const uint8_t *)after_pdf->str, after_pdf->len);
    bp_ui_update(G_N_ELEMENTS(everything), LETTER, FLAGS, (const uint8_t *)STATUS, strlen(STATUS));
    check(g_queue_is_empty(&ui.queue), "no event waits after the save");
    begin_event(EV_TARGET);
    check(g_queue_is_empty(&ui.queue) && !ui.saving, "the save is over and sent nothing else");
    blocked = FALSE;
    settle();
    check(percent() >= 200, "the page is still zoomed");
    check(enabled("Fit page") && (enabled("Zoom in") || enabled("Zoom out")), "the controls are available again");
    check_shown(item->result);

    gboolean both = item->result != BPC_OFF;
    zoom_to(200);
    has_ratio(both ? see_pane(LETTER, 0, 0) : see(LETTER), ratio_of(200), "the buttons zoom after the save");
    type_key(GDK_KEY_plus, GDK_CONTROL_MASK);
    check(percent() == 300, "the keys zoom after the save");
    point_at(ui.window, x, y);
    turn_wheel(WHEEL_DOWN, 1, GDK_CONTROL_MASK);
    check(percent() == 200, "Ctrl and the wheel zoom after the save");
    Seen old = both ? see_pane(LETTER, 0, 0) : see(LETTER);
    turn_wheel(WHEEL_DOWN, 1, 0);
    moved(old, both ? see_pane(LETTER, 0, 0) : see(LETTER), 0, -1, "the wheel moves the page after the save");
}

static void check_saves(void) {
    static const SaveCase cases[] = {
        {"input handled at once, zoom in", FALSE, 200, WHEEL_UP, BPC_OFF, BPC_OFF},
        {"input handled at once, zoom out", FALSE, 400, WHEEL_DOWN, BPC_OFF, BPC_OFF},
        {"input held back, zoom in", TRUE, 200, WHEEL_UP, BPC_OFF, BPC_OFF},
        {"input held back, zoom out", TRUE, 400, WHEEL_DOWN, BPC_OFF, BPC_OFF},
        {"with a comparison", TRUE, 200, WHEEL_UP, BPC_TARGET, BPC_TARGET},
        {"comparison made by the save", TRUE, 400, WHEEL_DOWN, BPC_OFF, BPC_TARGET}};
    for (guint i = 0; i < G_N_ELEMENTS(cases); i++) check_save(&cases[i]);
}

/* Input that arrives during an import was aimed at the page before it. */
static void check_late(void) {
    start(R_LATE, "input during an import", LETTER, BPC_OFF);
    if (!zoom_to(200)) return;
    GdkRectangle box = pane_box(0, FALSE);
    double x = box.x + box.width / 2.0, y = box.y + box.height / 2.0;
    click_at(x, y);
    Seen old = see(LETTER);
    ui.painting = TRUE; /* As while the caller works. */
    turn_wheel(WHEEL_DOWN, 2, 0);
    same_place(old, see(LETTER), "the wheel does nothing");
    turn_wheel(WHEEL_DOWN, 2, GDK_SHIFT_MASK);
    same_place(old, see(LETTER), "Shift and the wheel do nothing");
    turn_wheel(WHEEL_UP, 1, GDK_CONTROL_MASK);
    check(percent() == 200, "Ctrl and the wheel do nothing");
    drag_by(ui.window, x, y, 40, 30);
    same_place(old, see(LETTER), "dragging does nothing");
    type_key(GDK_KEY_Page_Down, 0);
    type_key(GDK_KEY_Right, 0);
    same_place(old, see(LETTER), "keys do nothing");
    type_key(GDK_KEY_plus, GDK_CONTROL_MASK);
    click("Zoom out");
    check(percent() == 200, "zoom keys and buttons do nothing");
    for (int i = 0; i < 2; i++) {
        GtkWidget *bar = page_bar(i ? GTK_ORIENTATION_HORIZONTAL : GTK_ORIENTATION_VERTICAL);
        if (!check(bar != NULL, "the scroll bar is shown")) continue;
        GtkAdjustment *adjust = gtk_range_get_adjustment(GTK_RANGE(bar));
        double value = gtk_adjustment_get_value(adjust);
        gtk_adjustment_set_value(adjust, value + 50);
        settle();
        near_to(gtk_adjustment_get_value(adjust), value, 1, "the scroll bar goes back");
    }
    same_place(old, see(LETTER), "the scroll bars do nothing");
    ui.painting = FALSE;

    stage = "drag held through an import";
    point_at(ui.window, x, y);
    press_button(LEFT_BUTTON, TRUE);
    settle();
    begin_event(EV_ADD);
    reload(SECOND, BPC_OFF);
    begin_event(EV_TARGET);
    old = see(SECOND);
    point_at(ui.window, x - 60, y - 40);
    settle();
    same_place(old, see(SECOND), "the held button does not move the new page");
    press_button(LEFT_BUTTON, FALSE);
    settle();
    drag_by(ui.window, x, y, -60, -40);
    moved(old, see(SECOND), -1, -1, "a new drag moves it");
    old = see(SECOND);
    type_key(GDK_KEY_Page_Down, 0);
    moved(old, see(SECOND), 0, -1, "a new key moves it");

    start(R_LATE, "zoom while the button is down", LETTER, BPC_OFF);
    point_at(ui.window, x + 40, y + 20);
    press_button(LEFT_BUTTON, TRUE);
    settle();
    for (int i = 0; i < STEPS && percent() && percent() < 300; i++) turn_wheel(WHEEL_UP, 1, GDK_CONTROL_MASK);
    check(percent() == 300, "the wheel zooms a pressed page");
    old = see(LETTER);
    point_at(ui.window, x + 41, y + 21);
    settle();
    Seen now = see(LETTER);
    near_to(moved_across(old, now), 1, 1.5, "one pixel of the pointer is one pixel of the page across");
    near_to(moved_down(old, now), 1, 1.5, "one pixel of the pointer is one pixel of the page down");
    press_button(LEFT_BUTTON, FALSE);
    settle();
}

/* Emits the signal itself, because gtk_widget_draw keeps the status to itself and refuses while a layout is due. */
static void check_drawing(const char *what) {
    GdkRectangle box = preview_box();
    cairo_surface_t *surface = cairo_image_surface_create(CAIRO_FORMAT_RGB24, box.width, box.height);
    cairo_t *cr = cairo_create(surface);
    gboolean handled = FALSE;
    g_signal_emit_by_name(view.preview, "draw", cr, &handled);
    if (!check(cairo_status(cr) == CAIRO_STATUS_SUCCESS, what))
        fprintf(stderr, "  %s\n", cairo_status_to_string(cairo_status(cr)));
    cairo_destroy(cr);
    cairo_surface_destroy(surface);
}

static void check_odd_pages(void) {
    static const struct { int number; const char *name; } pages[] = {
        {LONG, "200 inches wide"}, {TALL, "200 inches high"}, {FLAT, "1 point high"}, {THIN, "1 point wide"}};
    for (guint i = 0; i < G_N_ELEMENTS(pages); i++) {
        GString *pdf = sample_pdf(&pages[i].number, 1, 0);
        start(R_ODD, pages[i].name, LETTER, BPC_OFF);
        bp_ui_preview((const uint8_t *)pdf->str, pdf->len);
        bp_ui_update(1, 0, FLAGS, NULL, 0);
        settle();
        if (i < 2) {
            const int zooms[] = {100, 200, 400};
            for (guint n = 0; n < G_N_ELEMENTS(zooms); n++) {
                if (!zoom_to(zooms[n])) break;
                Picture shot = take_picture(ui.window);
                check(black_pixels(&shot, pane_box(0, FALSE)) > 100, "a very long page is drawn");
                cairo_surface_destroy(shot.surface);
            }
        } else {
            click("Fit page"); /* Below 25 percent, where the short side is less than half a pixel. */
            for (int wanted = steps[0]; wanted && wanted <= 100; wanted = next_step(wanted, 1)) {
                type_at_once(ui.window, GDK_KEY_equal, GDK_CONTROL_MASK);
                check_drawing("the first drawing after a step has no error"); /* Before the new rendering. */
                check(percent() == wanted, "the step is reached");
                settle();
                check_drawing("the finished drawing has no error");
            }
        }
        g_string_free(pdf, TRUE);
    }
}

/* Reads a value of /proc/self/status in megabytes. VmHWM is the highest memory use so far. */
static double memory_mb(const char *name) {
    char *text = NULL, *found = NULL;
    double kilobytes = 0;
    if (g_file_get_contents("/proc/self/status", &text, NULL, NULL) && (found = strstr(text, name)))
        kilobytes = g_ascii_strtod(found + strlen(name) + 1, NULL);
    g_free(text);
    return kilobytes / 1024;
}

static int within_memory_limit(double fitted, double peak) {
    return fitted > 0 && peak >= fitted && peak - fitted < MEMORY_LIMIT_MB;
}

static int memory_controls(void) {
    return !within_memory_limit(0, 50) && !within_memory_limit(50, 0) && !within_memory_limit(50, 49)
        && within_memory_limit(50, 50) && within_memory_limit(50, 149) && !within_memory_limit(50, 150);
}

static void check_memory(void) {
    start(R_MEMORY, "A3 with a comparison", A3, BPC_TARGET);
    GdkRectangle box = pane_box(0, TRUE);
    double x = box.x + box.width / 2.0, y = box.y + box.height / 2.0;
    double fitted = memory_mb("VmRSS");
    /* Keep the whole process peak. Resetting VmHWM here can leave it
     * below the Fit reading when Linux updates its resident page counts. */
    for (int i = 0; i < 2; i++) {
        if (!zoom_to(400)) return;
        point_at(ui.window, x, y);
        for (int n = 0; n < 12; n++) turn_wheel(n < 6 ? WHEEL_DOWN : WHEEL_UP, 6, n % 2 ? GDK_SHIFT_MASK : 0);
        Seen drawn = see_in(preview_box(), A3, 0);
        check(drawn.right - drawn.left > x - box.x, "the page is drawn at 400 percent");
        reload(A3, i ? BPC_TARGET : BPC_OFF); /* One wide pane as well. */
    }
    double peak = memory_mb("VmHWM");
    if (fitted <= 0 || peak < fitted) {
        fprintf(stderr, "  Fit %.3f MB, peak %.3f MB\n", fitted, peak);
        check(FALSE, "missing or inconsistent VmRSS or VmHWM reading");
        return;
    }
    printf("linux_zoom: memory: %.0f MB at Fit, %.0f MB peak through 400 percent\n", fitted, peak);
    if (!check(within_memory_limit(fitted, peak), "400 percent stays below the memory limit"))
        fprintf(stderr, "  %.0f MB more than at Fit, the limit is %d MB\n", peak - fitted, MEMORY_LIMIT_MB);
}

static void resize_to(int width, int height) {
    gtk_window_resize(GTK_WINDOW(ui.window), width, height);
    settle();
    settle(); /* The page follows the new size of the window. */
}

static void check_resize(void) {
    GdkRectangle area = style_work_area(ui.window);
    int width = 0, height = 0;
    start(R_RESIZE, "Fit", LETTER, BPC_OFF);
    gtk_window_get_size(GTK_WINDOW(ui.window), &width, &height);
    const int sizes[][2] = {{area.width, area.height}, {900, 700}, {800, 600}, {width, height}};
    for (guint i = 0; i < G_N_ELEMENTS(sizes); i++) {
        if (sizes[i][0] > area.width || sizes[i][1] > area.height) continue;
        resize_to(sizes[i][0], sizes[i][1]);
        check_fitted(LETTER, 0, BPC_OFF, "the page fits the new size");
        near_to(percent(), see(LETTER).scale * 75, 1, "the text follows the new size");
    }
    int now_width = 0, now_height = 0;
    gtk_window_get_size(GTK_WINDOW(ui.window), &now_width, &now_height);
    check(now_width == width && now_height == height, "the window returns to its first size");

    stage = "zoomed";
    if (!zoom_to(300)) return;
    GdkRectangle box = pane_box(0, FALSE);
    point_at(ui.window, box.x + box.width / 2.0, box.y + box.height / 2.0);
    turn_wheel(WHEEL_DOWN, 150, 0);
    turn_wheel(WHEEL_DOWN, 150, GDK_SHIFT_MASK);
    for (guint i = 0; i < G_N_ELEMENTS(sizes); i++) {
        if (sizes[i][0] > area.width || sizes[i][1] > area.height) continue;
        resize_to(sizes[i][0], sizes[i][1]);
        box = pane_box(0, FALSE);
        Seen now = see(LETTER);
        check(percent() == 300, "resizing keeps the zoom");
        has_ratio(now, ratio_of(300), "resizing keeps the drawn size");
        if (!check(fills_pane(now, box), "the page fills its pane"))
            say("page", now), fprintf(stderr, "  the pane is %dx%d at %d,%d\n", box.width, box.height, box.x, box.y);
    }
    gtk_window_get_size(GTK_WINDOW(ui.window), &now_width, &now_height);
    check(now_width == width && now_height == height, "the scroll bars do not enlarge the window");
}

/* Everything the caller could turn into a file, an undo step or a new estimate reaches it through these. */
static void check_effects(void) {
    start(R_EFFECTS, "after every zoom action", SECOND, BPC_TARGET);
    gtk_entry_set_text(GTK_ENTRY(ui.entry), "2MB");
    const Event *current = ui.current;
    GdkRectangle box = pane_box(0, TRUE);
    double x = box.x + box.width / 2.0, y = box.y + box.height / 2.0;
    if (!zoom_to(200)) return;
    point_at(ui.window, x, y);
    turn_wheel(WHEEL_UP, 2, GDK_CONTROL_MASK);
    turn_wheel(WHEEL_DOWN, 2, 0);
    drag_by(ui.window, x, y, 30, 20);
    static const guint keys[] = {GDK_KEY_Down, GDK_KEY_Right, GDK_KEY_Page_Down, GDK_KEY_Page_Up, GDK_KEY_Up, GDK_KEY_Left};
    for (guint i = 0; i < G_N_ELEMENTS(keys); i++) type_key(keys[i], 0);
    type_key(GDK_KEY_minus, GDK_CONTROL_MASK);
    type_key(GDK_KEY_0, GDK_CONTROL_MASK);
    check(g_queue_is_empty(&ui.queue) && ui.current == current,"the caller hears nothing");
    check(view.pages == G_N_ELEMENTS(everything) && view.selected == SECOND, "the pages and the selection stay");
    check(ui.flags == FLAGS, "undo, redo and save stay as they were");
    check(gtk_widget_is_sensitive(ui.buttons[CMD_UNDO]) && !gtk_widget_is_sensitive(ui.buttons[CMD_REDO]) &&
          gtk_widget_is_sensitive(ui.buttons[CMD_SAVE]), "their buttons stay as they were");
    check(strcmp(gtk_label_get_text(GTK_LABEL(ui.status)), STATUS) == 0, "the sizes in the status stay");
    check(strcmp(gtk_entry_get_text(GTK_ENTRY(ui.entry)), "2MB") == 0 && !*ui.applied, "the size limit stays");
    gtk_entry_set_text(GTK_ENTRY(ui.entry), "");
}

static void check_inside_window(GtkWidget *widget, gpointer data) {
    (void)data;
    if (!gtk_widget_get_mapped(widget)) return;
    GdkRectangle box = box_of(widget), all = box_of(ui.window);
    if (!check(box.x >= 0 && box.y >= 0 && box.x + box.width <= all.width && box.y + box.height <= all.height,
               "every control is inside the window"))
        fprintf(stderr, "  %s %dx%d at %d,%d in %dx%d\n", G_OBJECT_TYPE_NAME(widget), box.width, box.height, box.x, box.y,
                all.width, all.height);
    if (GTK_IS_CONTAINER(widget)) gtk_container_foreach(GTK_CONTAINER(widget), check_inside_window, NULL);
}

static void find_label(GtkWidget *widget, gpointer data) {
    GtkWidget **found = data;
    if (GTK_IS_LABEL(widget)) *found = widget;
    else if (GTK_IS_CONTAINER(widget)) gtk_container_forall(GTK_CONTAINER(widget), find_label, data);
}

/* The four zoom controls, in the order on screen. */
static gboolean zoom_controls(GtkWidget *found[4]) {
    found[0] = control("Zoom out"), found[1] = percent_label(), found[2] = control("Zoom in"), found[3] = control("Fit page");
    return found[0] && found[1] && found[2] && found[3];
}

static void check_zoom_layout(void) {
    GdkRectangle area = style_work_area(ui.window), frame;
    GtkWidget *row[4];
    gdk_window_get_frame_extents(gtk_widget_get_window(ui.window), &frame);
    if (!check(frame.width <= area.width && frame.height <= area.height, "the window fits the screen"))
        fprintf(stderr, "  %dx%d on %dx%d\n", frame.width, frame.height, area.width, area.height);
    gtk_container_foreach(GTK_CONTAINER(ui.window), check_inside_window, NULL);
    if (!check(zoom_controls(row), "all four zoom controls are visible")) return;
    for (int i = 0; i < 4; i++) {
        GtkWidget *label = row[i];
        int width = 0, height = 0;
        if (GTK_IS_BUTTON(label)) {
            GdkRectangle box = box_of(label);
            check(box.width >= BP_HIT && box.height >= BP_HIT, "a zoom button keeps its input size");
            find_label(row[i], &label);
        }
        pango_layout_get_pixel_size(gtk_label_get_layout(GTK_LABEL(label)), &width, &height);
        GdkRectangle box = box_of(label);
        if (!check(width <= box.width + 1 && height <= box.height + 1, "the text of a zoom control is not cut off"))
            fprintf(stderr, "  \"%s\" needs %dx%d and has %dx%d\n", gtk_label_get_text(GTK_LABEL(label)), width, height,
                    box.width, box.height);
        check(!pango_layout_is_ellipsized(gtk_label_get_layout(GTK_LABEL(label))), "the text is not shortened");
        for (int j = i + 1; j < 4; j++) {
            GdkRectangle a = box_of(row[i]), b = box_of(row[j]);
            check(!gdk_rectangle_intersect(&a, &b, NULL), "the zoom controls do not overlap");
        }
    }
}

static void check_layout(void) {
    static const int zooms[] = {0, 100, 400};
    static const int pages[] = {LETTER, HUGE_PAGE, TINY};
    GdkRectangle area = style_work_area(ui.window);
    for (guint i = 0; i < G_N_ELEMENTS(zooms); i++) {
        start(R_LAYOUT, "one page", LETTER, BPC_OFF);
        if (!zooms[i] || zoom_to(zooms[i])) check_zoom_layout();
        start(R_LAYOUT, "comparison", LETTER, BPC_SAME);
        if (!zooms[i] || zoom_to(zooms[i])) check_zoom_layout();
    }
    for (guint i = 0; i < G_N_ELEMENTS(pages); i++) {
        start(R_LAYOUT, "Fit of unusual pages", pages[i], BPC_OFF);
        check_zoom_layout();
    }
    stage = "narrow window";
    int width = 0, height = 0, least = 0, without = 0;
    gtk_window_get_size(GTK_WINDOW(ui.window), &width, &height);
    resize_to(800, MIN(600, area.height));
    check_zoom_layout();
    gtk_widget_get_preferred_width(ui.window, &least, NULL);
    GtkWidget *row[4], *preview = view.preview;
    if (zoom_controls(row)) {
        for (int i = 0; i < 4; i++) gtk_widget_hide(row[i]);
        gtk_widget_get_preferred_width(ui.window, &without, NULL);
        for (int i = 0; i < 4; i++) gtk_widget_show(row[i]);
        check(least == without, "the zoom controls do not make the window wider");
    }
    settle();
    int now_width = 0, now_height = 0;
    gtk_window_get_size(GTK_WINDOW(ui.window), &now_width, &now_height);
    printf("linux_zoom: layout: smallest width %d, preview %dx%d in a %dx%d window\n", least,
           gtk_widget_get_allocated_width(preview), gtk_widget_get_allocated_height(preview), now_width, now_height);
    resize_to(width, height);
}

int main(void) {
    static const int after[] = {LETTER, SECOND, A3, TURNED, TINY, HUGE_PAGE, STRIPES};
    int total = 0, failed = 0;
    if (!memory_controls()) {
        fprintf(stderr, "linux_zoom: invalid memory verdict\n");
        return 1;
    }
    setvbuf(stdout, NULL, _IOLBF, 0);
    g_setenv("GTK_IM_MODULE", "gtk-im-context-simple", TRUE); /* Others may handle keys later. */
    before_pdf = sample_pdf(everything, G_N_ELEMENTS(everything), 0);
    after_pdf = sample_pdf(after, G_N_ELEMENTS(after), SIDE);
    if (!check(bp_ui_open() == 1, "the workspace opens")) return 1;
    if (!open_input()) {
        fprintf(stderr, "linux_zoom: the X test extension is missing\n");
        return 2;
    }
    guint limit = g_timeout_add_seconds(LIMIT_SECONDS, expired, NULL);
    settle();
    for (int i = 0; i < 20 && !gtk_window_is_active(GTK_WINDOW(ui.window)); i++) {
        gtk_window_present(GTK_WINDOW(ui.window));
        settle();
    }
    check(gtk_window_is_active(GTK_WINDOW(ui.window)), "the window has the keyboard");
    GdkRectangle area = style_work_area(ui.window), box;
    check_controls();
    box = pane_box(0, FALSE);
    printf("linux_zoom: screen %dx%d at scale %d, space for a page %dx%d\n", area.width, area.height,
           gtk_widget_get_scale_factor(ui.window), box.width, box.height);
    if (box.height * gtk_widget_get_scale_factor(ui.window) >= CELLS * 3 / 2) {
        check_keys();
        check_steps();
        check_size();
        check_fit();
        check_wheel_zoom();
        check_move();
        check_strip_at("at Fit", 0);
        check_strip_at("zoomed", 200);
        check_compare();
        check_kept();
        check_replaced(EV_UNDO, "page replaced by undo");
        check_replaced(EV_REDO, "page replaced by redo");
        check_turn_undone();
        check_late();
        check_saves();
        check_odd_pages();
        check_memory();
        check_resize();
    } else {
        printf("SKIP: the pages are too small to measure here, so only controls, edits and layout are checked\n");
    }
    check_effects();
    check_layout();
    g_source_remove(limit);
    bp_ui_close();
    g_string_free(before_pdf, TRUE);
    g_string_free(after_pdf, TRUE);
    for (int i = 0; i < RULES; i++) {
        if (checks[i]) printf("linux_zoom: %s: %d checks, %d failed\n", rule_names[i], checks[i], failures[i]);
        total += checks[i];
        failed += failures[i];
    }
    printf("linux_zoom: %d checks, %d failed\n", total, failed);
    return failed ? 1 : 0;
}
