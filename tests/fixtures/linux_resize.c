/* Checks that narrowing the GTK page strip keeps a visible selected card in view, without undoing the user's own
 * scrolling or moving the pages under a held pointer.
 * The strip is allocated directly, so the result does not depend on the display size or a window manager.
 *
 * Set BLOODYPDF_LINUX_PDFIUM to the application's libpdfium.so. Build from the repository root:
 *   out="$(mktemp -d)"
 *   cp "$BLOODYPDF_LINUX_PDFIUM" "$out/libpdfium.so"
 *   cc -Wall -Wextra tests/fixtures/linux_resize.c -o "$out/linux_resize" \
 *      apps/desktop/linux_pdfium.c $(pkg-config --cflags --libs gtk+-3.0) -lm -ldl
 * Run on a private X display:
 *   GDK_BACKEND=x11 xvfb-run -a -s "-screen 0 1440x960x24" "$out/linux_resize" */
#include <stdio.h>

#include "../../apps/desktop/linux.c"

enum { PAGES = 12, LAST = PAGES - 1, WIDE = 900, NARROW = 400, NARROWEST = 200, STEP = 100, SETTLE_MS = 300 };

static int checks, failures;
static const char *stage = "open";

/* Continues after a failure, so that one run reports every broken case. */
static gboolean check(gboolean passed, const char *what) {
    checks++;
    if (passed) return TRUE;
    failures++;
    fprintf(stderr, "linux_resize: %s: failed: %s\n", stage, what);
    if (view.adjust)
        fprintf(stderr, "  page %d selected, scrolled to %.0f, strip width %d\n", view.selected + 1,
                gtk_adjustment_get_value(view.adjust), gtk_widget_get_allocated_width(view.strip));
    return FALSE;
}

/* Finishes the first layout. No events run after this, so the window cannot reset the strip's width. */
static void settle(void) {
    gint64 end = g_get_monotonic_time() + SETTLE_MS * G_TIME_SPAN_MILLISECOND;
    while (g_get_monotonic_time() < end)
        if (!gtk_main_iteration_do(FALSE)) g_usleep(1000);
}

/* A changed height makes GTK emit size-allocate even when the width stays the same. */
static void allocate(int width, int extra_height) {
    GtkAllocation box;
    gtk_widget_get_preferred_size(view.strip, NULL, NULL); /* GTK expects a size request before an allocation. */
    gtk_widget_get_allocation(view.strip, &box);
    box.width = width;
    box.height = view.strip_height + extra_height;
    gtk_widget_size_allocate(view.strip, &box);
    check(gtk_widget_get_allocated_width(view.strip) == width, "the strip takes the requested width");
    check(gtk_adjustment_get_page_size(view.adjust) == width, "the scroll range follows the strip width");
    check(gtk_adjustment_get_upper(view.adjust) == MAX(view.pages * BPV_CELL, width), "all pages stay reachable");
}

static double scrolled(void) { return gtk_adjustment_get_value(view.adjust); }

static gboolean card_visible(void) {
    double left = view.selected * BPV_CELL - scrolled();
    return left >= 0 && left + BPV_CELL <= gtk_widget_get_allocated_width(view.strip);
}

/* Starts each case from a wide strip that shows the selected card. */
static void start(const char *name, int selected) {
    stage = name;
    bpv_end_drag();
    allocate(WIDE, 0);
    gtk_adjustment_set_value(view.adjust, 0);
    bp_ui_update(PAGES, (uint64_t)selected, 0, NULL, 0);
    check(view.selected == selected && card_visible(), "the selected card starts in view");
}

static void check_shrink(void) {
    start("last page, one step", LAST);
    allocate(NARROW, 0);
    check(card_visible(), "the selected card stays in view");

    start("last page, live resize", LAST);
    for (int width = WIDE - STEP; width >= NARROWEST; width -= STEP) {
        allocate(width, 0);
        check(card_visible(), "the selected card stays in view at every width");
    }

    start("middle page", 5);
    allocate(NARROW, 0);
    check(card_visible(), "the selected card stays in view");

    start("card that still fits", 1);
    allocate(NARROW, 0);
    check(card_visible() && scrolled() == 0, "the strip does not scroll without need");
}

static void check_user_scroll(void) {
    start("scrolled left of the selection", LAST);
    gtk_adjustment_set_value(view.adjust, 0);
    check(!card_visible(), "the selected card starts out of view");
    allocate(NARROW, 0);
    check(scrolled() == 0, "narrowing keeps the user's scroll position");

    start("scrolled right of the selection", 0);
    gtk_adjustment_set_value(view.adjust, PAGES * BPV_CELL - WIDE);
    double before = scrolled();
    check(before > BPV_CELL, "the selected card starts out of view");
    allocate(NARROW, 0);
    check(scrolled() == before, "narrowing keeps the user's scroll position");
}

/* Navigation restores a scrolled-away card even when it was already the selected page. */
static void check_boundary_keys(void) {
    const guint keys[] = {GDK_KEY_Home, GDK_KEY_KP_Left, GDK_KEY_End, GDK_KEY_KP_Right};
    for (size_t i = 0; i < G_N_ELEMENTS(keys); i++) {
        gboolean first = i < 2;
        start(first ? "first page key" : "last page key", first ? 0 : LAST);
        gtk_adjustment_set_value(view.adjust, first ? PAGES * BPV_CELL - WIDE : 0);
        check(!card_visible(), "the selected card starts out of view");
        GdkEventKey event = {.type = GDK_KEY_PRESS, .keyval = keys[i]};
        check(bpv_key(view.strip, &event, NULL), "the boundary key is handled");
        check(card_visible(), "the key brings the selected card fully into view");
        check(g_queue_is_empty(&ui.queue), "revealing the current selection queues no edit");
    }
}

/* Uses the real handlers. The pointer stays on the selected card, so no selection event is queued. */
static void check_held_pointer(gboolean drag) {
    start(drag ? "live drag" : "live press", LAST);
    double before = scrolled();
    GdkEventButton press = {.type = GDK_BUTTON_PRESS, .button = GDK_BUTTON_PRIMARY,
                            .x = LAST * BPV_CELL - before + 20, .y = 20};
    check(bpv_press(view.strip, &press, NULL) && view.pressed, "the press is accepted");
    if (drag) {
        GdkEventMotion motion = {.type = GDK_MOTION_NOTIFY, .x = press.x + 80, .y = press.y};
        bpv_motion(view.strip, &motion, NULL);
    }
    check(bpv_drag_live() == drag, "the drag state matches the case");
    allocate(NARROW, 0);
    check(view.pressed && bpv_drag_live() == drag, "narrowing keeps the pointer action");
    check(scrolled() == before, "the pages do not move under the pointer");
    bpv_end_drag();
}

/* A partly scrolled card must not snap into view when the strip did not get narrower. */
static void check_no_shrink(void) {
    start("no shrink", 2);
    double before = 2 * BPV_CELL + 40;
    gtk_adjustment_set_value(view.adjust, before);
    check(scrolled() == before && !card_visible(), "the selected card starts partly out of view");
    allocate(WIDE, 1);
    check(scrolled() == before, "the same width keeps the scroll position");
    allocate(WIDE + STEP, 0);
    check(scrolled() == before, "a wider strip keeps the scroll position");
}

int main(void) {
    if (!check(bp_ui_open() == 1, "the workspace opens")) return 1;
    settle();
    check_shrink();
    check_user_scroll();
    check_held_pointer(FALSE);
    check_held_pointer(TRUE);
    check_no_shrink();
    check_boundary_keys();
    bp_ui_close();
    printf("linux_resize: %d checks, %d failed\n", checks, failures);
    return failures ? 1 : 0;
}
