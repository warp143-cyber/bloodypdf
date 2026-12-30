/* Zoom and position of the main preview. This is a view setting only, so the caller never hears of it.
 * A zoomed page is rendered around the part in view, never as a whole large page. Included once, by linux_compare.h. */
#ifndef BP_LINUX_ZOOM_H
#define BP_LINUX_ZOOM_H

/* 100 percent is the real page size at 96 pixels per inch. A page of up to BPZ_WHOLE device pixels is kept
 * whole, so that moving it needs no new rendering. No side of a Cairo image may be longer than BPZ_SIDE. */
enum { BPZ_POINTS = 72, BPZ_DPI = 96, BPZ_WHOLE = 4000000, BPZ_SIDE = 32767, BPZ_BAR = BPV_PADDING };
static const int bpz_steps[] = {25, 33, 50, 67, 75, 100, 125, 150, 200, 300, 400};

typedef struct {
    int percent; /* One of the steps, or 0 to fit the page. */
    double x, y; /* Position the user chose, in pixels of the zoomed page. Drawing limits it to the page. */
    double wheel, drag_x, drag_y; /* Unused part of a wheel step, and the last pointer position of a drag. */
    gboolean dragging; /* The button went down here, and no import has replaced the page since. */
    GtkAdjustment *across, *down;
    GtkWidget *bar_across, *bar_down, *text;
    gboolean syncing; /* The scroll bars follow the page now, not the user. */
    guint idle;
} BpZoom;

static BpZoom zoom;

static void refresh_controls(void); /* In linux.c. */
static gboolean bpz_blocked(void); /* In linux_actions.h. TRUE for input aimed at the page before an import. */

/* Logical pixels per point at which the key shows its page, or 0 when no page has a usable size. */
static double bpz_ratio(const BpPageKey *key, double *width, double *height) {
    *width = *height = 0;
    if (view.pages == 0 || key->width < 1 || key->height < 1) return 0;
    bpc_extent(view.doc, key->index, width, height);
    bpc_extent(bpc.doc, key->index, width, height);
    if (!(*width > 0 && *height > 0)) return 0;
    if (zoom.percent) return zoom.percent * (double)BPZ_DPI / BPZ_POINTS / 100;
    return key->zoom > 0 ? key->zoom : MIN(key->width / *width, key->height / *height);
}

/* Adds the full page size. A chosen zoom also sets the part in view and leaves room for the scroll bar. */
static void bpz_place(BpPageKey *key) {
    double w = 0, h = 0;
    if (zoom.percent) key->height -= BPZ_BAR - bpc_padding_y();
    double ratio = bpz_ratio(key, &w, &h);
    if (ratio <= 0) return;
    key->full_width = MAX(1, (int)(w * ratio + 0.5));
    key->full_height = MAX(1, (int)(h * ratio + 0.5));
    if (!zoom.percent) return;
    key->zoom = ratio;
    key->part.width = MIN(key->full_width, key->width);
    key->part.height = MIN(key->full_height, key->height);
    key->part.x = (int)CLAMP(zoom.x, 0, key->full_width - key->part.width);
    key->part.y = (int)CLAMP(zoom.y, 0, key->full_height - key->part.height);
}

/* What to render for the part in view: all of a small page, otherwise a margin for the next moves. */
static BpPageKey bpz_grow(const BpPageKey *want) {
    BpPageKey key = *want;
    GdkRectangle full = {0, 0, key.full_width, key.full_height}, *part = &key.part;
    if (part->width < 1) return key;
    if ((double)full.width * full.height * key.scale * key.scale <= BPZ_WHOLE &&
        MAX(full.width, full.height) <= BPZ_SIDE / key.scale) {
        *part = full;
        return key;
    }
    int dx = part->width / 4, dy = part->height / 2;
    GdkRectangle wide = {part->x - dx, part->y - dy, part->width + 2 * dx, part->height + 2 * dy};
    gdk_rectangle_intersect(&wide, &full, part);
    return key;
}

/* TRUE when the rendering lacks something that is in view, or only one of the two is fitted. */
static gboolean bpz_lacks(const GdkRectangle *have, const GdkRectangle *want) {
    if (have->width < 1 || want->width < 1) return have->width != want->width;
    return want->x < have->x || want->y < have->y || want->x + want->width > have->x + have->width ||
           want->y + want->height > have->y + have->height;
}

/* Where the whole page lies when its visible part is centered in the box. */
static GdkRectangle bpz_frame(const BpPageKey *key, GdkRectangle box) {
    gboolean fitted = key->part.width < 1;
    int w = fitted ? key->full_width : key->part.width, h = fitted ? key->full_height : key->part.height;
    return (GdkRectangle){box.x + (box.width - w) / 2 - key->part.x, box.y + (box.height - h) / 2 - key->part.y,
                          key->full_width, key->full_height};
}

/* Paints the part in view, stretched until its new rendering is ready. What is not rendered yet stays white. */
static void bpz_paint(cairo_t *cr, BpPdf *doc, cairo_surface_t *surface, const BpPageKey *have,
                      const BpPageKey *want, GdkRectangle box) {
    GdkRectangle frame = bpz_frame(want, box);
    double w = 0, h = 0, ratio = bpz_ratio(want, &w, &h);
    w = h = 0;
    bpc_extent(doc, want->index, &w, &h); /* This page can be smaller than the other one. */
    w = MAX(1, (int)(w * ratio + 0.5)), h = MAX(1, (int)(h * ratio + 0.5));
    double x = frame.x + bpv_inset(frame.width, w), y = frame.y + bpv_inset(frame.height, h);
    cairo_save(cr);
    cairo_rectangle(cr, box.x - 1, box.y - 1, box.width + 2, box.height + 2); /* Keeps the border of a full box. */
    cairo_clip(cr);
    cairo_rectangle(cr, x, y, w, h);
    cairo_set_source_rgb(cr, 1, 1, 1);
    cairo_fill_preserve(cr);
    cairo_save(cr);
    cairo_clip(cr);
    if (have->part.width > 0) {
        double stretch = (double)want->full_width / have->full_width;
        cairo_translate(cr, frame.x + have->part.x * stretch, frame.y + have->part.y * stretch);
        cairo_scale(cr, stretch, stretch);
    } else {
        double sx = 1, sy = 1;
        cairo_surface_get_device_scale(surface, &sx, &sy);
        cairo_translate(cr, x, y);
        cairo_scale(cr, w * sx / cairo_image_surface_get_width(surface),
                    h * sy / cairo_image_surface_get_height(surface));
    }
    cairo_set_source_surface(cr, surface, 0, 0);
    cairo_paint(cr);
    cairo_restore(cr);
    bpv_color(cr, BP_BORDER_HEX);
    cairo_set_line_width(cr, 1);
    cairo_rectangle(cr, x - 0.5, y - 0.5, w + 1, h + 1);
    cairo_stroke(cr);
    cairo_restore(cr);
}

/* The zoom now shown, also for a fitted page, or 0 when no page is shown. */
static double bpz_percent(void) {
    BpPageKey key = bpv_wanted_page();
    double w = 0, h = 0;
    return bpz_ratio(&key, &w, &h) * 100 * BPZ_POINTS / BPZ_DPI;
}

/* The next step up or down, or 0 at the limit. Half a percent keeps the shown number from repeating. */
static int bpz_next(int direction) {
    double now = bpz_percent();
    int found = 0;
    if (now <= 0) return 0;
    for (guint i = 0; i < G_N_ELEMENTS(bpz_steps); i++) {
        if (direction > 0 && bpz_steps[i] > now + 0.5) return bpz_steps[i];
        if (direction < 0 && bpz_steps[i] < now - 0.5) found = bpz_steps[i];
    }
    return found;
}

/* The page box under x. In a comparison that can be the After box. */
static GdkRectangle bpz_box(const BpPageKey *key, double x) {
    GdkRectangle box = {BPV_PADDING, bpc_padding_y(), key->width, key->height};
    if (bpc.mode == BPC_OFF) return box;
    box.y += BPC_LABEL;
    if (x >= box.x + box.width + BPV_PADDING / 2) box.x += box.width + BPV_PADDING;
    return box;
}

/* Changes the zoom and keeps the page point under (x, y) in place. */
static void bpz_set(int percent, double x, double y) {
    BpPageKey key = bpv_wanted_page();
    GdkRectangle box = bpz_box(&key, x), frame = bpz_frame(&key, box);
    double part_x = CLAMP((x - frame.x) / MAX(1, frame.width), 0, 1);
    double part_y = CLAMP((y - frame.y) / MAX(1, frame.height), 0, 1);
    zoom.percent = percent;
    zoom.x = zoom.y = 0;
    if (percent) {
        key = bpv_wanted_page();
        box = bpz_box(&key, x);
        zoom.x = CLAMP(part_x * key.full_width - (x - box.x), 0, key.full_width - key.part.width);
        zoom.y = CLAMP(part_y * key.full_height - (y - box.y), 0, key.full_height - key.part.height);
    }
    refresh_controls();
    gtk_widget_queue_draw(view.preview);
}

/* Zooms one step in or out. */
static void bpz_step(int direction, double x, double y) {
    int percent = bpz_next(direction);
    if (percent && !bpz_blocked()) bpz_set(percent, x, y);
}

/* For buttons and keys. Keeps the middle of the pane in place. Direction 0 fits the page. */
static void bpz_command(int direction) {
    BpPageKey key = bpv_wanted_page();
    GdkRectangle box = bpz_box(&key, 0);
    double x = box.x + box.width / 2.0, y = box.y + box.height / 2.0;
    if (direction) bpz_step(direction, x, y);
    else bpz_set(0, x, y);
}

static void bpz_sync_bar(GtkAdjustment *adjust, GtkWidget *bar, int at, int part, int full) {
    gtk_adjustment_configure(adjust, at, 0, full, MAX(1, part / 6), MAX(1, part * 0.9), part);
    gtk_widget_set_visible(bar, part < full);
}

/* Brings the scroll bars, the shown percent and the pointer in line with the page. */
static void bpz_sync(void) {
    BpPageKey key = bpv_wanted_page();
    double percent = bpz_percent();
    char *text = percent > 0 ? g_strdup_printf("%.0f%%", MAX(1, percent)) : g_strdup("");
    char *name = g_strdup_printf("Zoom %s", text);
    gboolean fitted = key.part.width < 1;
    gboolean moves = !fitted && (key.part.width < key.full_width || key.part.height < key.full_height);
    zoom.syncing = TRUE;
    bpz_sync_bar(zoom.across, zoom.bar_across, key.part.x, key.part.width, moves ? key.full_width : key.part.width);
    bpz_sync_bar(zoom.down, zoom.bar_down, key.part.y, key.part.height, moves ? key.full_height : key.part.height);
    zoom.syncing = FALSE;
    gtk_label_set_text(GTK_LABEL(zoom.text), text);
    atk_object_set_name(gtk_widget_get_accessible(zoom.text), g_strchomp(name));
    g_free(text);
    g_free(name);
    gtk_widget_set_can_focus(view.preview, moves);
    if (!gtk_widget_get_realized(view.preview)) return;
    GdkCursor *hand = moves ? gdk_cursor_new_from_name(gtk_widget_get_display(view.preview), "grab") : NULL;
    gdk_window_set_cursor(gtk_widget_get_window(view.preview), hand);
    g_clear_object(&hand);
}

/* The scroll bars, wheel, keys and dragging all move the page through the adjustments. */
static void bpz_moved(GtkAdjustment *adjust, gpointer data) {
    if (zoom.syncing) return;
    if (bpz_blocked()) bpz_sync(); /* Puts the scroll bar back. */
    else *(double *)data = gtk_adjustment_get_value(adjust);
    gtk_widget_queue_draw(view.preview);
}

static void bpz_move(GtkAdjustment *adjust, double by) {
    gtk_adjustment_set_value(adjust, gtk_adjustment_get_value(adjust) + by);
}

static gboolean bpz_resized(gpointer data) {
    (void)data;
    zoom.idle = 0;
    refresh_controls();
    return G_SOURCE_REMOVE;
}

/* GTK drops size requests made during an allocation, so the controls follow just after it. */
static void bpz_allocated(GtkWidget *widget, GdkRectangle *box, gpointer data) {
    (void)widget, (void)box, (void)data;
    if (!zoom.idle) zoom.idle = g_idle_add_full(G_PRIORITY_HIGH_IDLE, bpz_resized, NULL, NULL);
}

static gboolean bpz_scroll(GtkWidget *widget, GdkEventScroll *event, gpointer data) {
    (void)widget, (void)data;
    double dx = 0, dy = 0;
    if (!gdk_event_get_scroll_deltas((GdkEvent *)event, &dx, &dy)) {
        dx = event->direction == GDK_SCROLL_LEFT ? -1 : event->direction == GDK_SCROLL_RIGHT ? 1 : 0;
        dy = event->direction == GDK_SCROLL_UP ? -1 : event->direction == GDK_SCROLL_DOWN ? 1 : 0;
    }
    if (event->state & GDK_CONTROL_MASK) {
        zoom.wheel += dy; /* A touchpad sends small parts of a step. */
        if (fabs(zoom.wheel) < 1) return TRUE;
        bpz_step(zoom.wheel < 0 ? 1 : -1, event->x, event->y);
        zoom.wheel = 0;
        return TRUE;
    }
    zoom.wheel = 0;
    if ((event->state & GDK_SHIFT_MASK) && dx == 0) dx = dy, dy = 0;
    bpz_move(zoom.across, dx * gtk_adjustment_get_step_increment(zoom.across));
    bpz_move(zoom.down, dy * gtk_adjustment_get_step_increment(zoom.down));
    return TRUE;
}

static gboolean bpz_press(GtkWidget *widget, GdkEventButton *event, gpointer data) {
    (void)data;
    if (event->button != GDK_BUTTON_PRIMARY) return FALSE;
    zoom.dragging = TRUE; /* Also on a fitted page, which can be zoomed while the button is down. */
    zoom.drag_x = event->x;
    zoom.drag_y = event->y;
    if (!gtk_widget_get_can_focus(widget)) return FALSE;
    gtk_widget_grab_focus(widget);
    return TRUE;
}

/* The preview only receives motion while the first button is held. */
static gboolean bpz_drag(GtkWidget *widget, GdkEventMotion *event, gpointer data) {
    (void)widget, (void)data;
    if (!zoom.dragging) return FALSE;
    bpz_move(zoom.across, zoom.drag_x - event->x);
    bpz_move(zoom.down, zoom.drag_y - event->y);
    zoom.drag_x = event->x;
    zoom.drag_y = event->y;
    return TRUE;
}

static gboolean bpz_key(GtkWidget *widget, GdkEventKey *event, gpointer data) {
    (void)widget, (void)data;
    double across = gtk_adjustment_get_step_increment(zoom.across);
    double down = gtk_adjustment_get_step_increment(zoom.down);
    double page = gtk_adjustment_get_page_increment(zoom.down), all = gtk_adjustment_get_upper(zoom.down);
    if (event->state & gtk_accelerator_get_default_mod_mask()) return FALSE;
    switch (event->keyval) {
    case GDK_KEY_Left: case GDK_KEY_KP_Left: bpz_move(zoom.across, -across); break;
    case GDK_KEY_Right: case GDK_KEY_KP_Right: bpz_move(zoom.across, across); break;
    case GDK_KEY_Up: case GDK_KEY_KP_Up: bpz_move(zoom.down, -down); break;
    case GDK_KEY_Down: case GDK_KEY_KP_Down: bpz_move(zoom.down, down); break;
    case GDK_KEY_Page_Up: case GDK_KEY_KP_Page_Up: bpz_move(zoom.down, -page); break;
    case GDK_KEY_Page_Down: case GDK_KEY_KP_Page_Down: bpz_move(zoom.down, page); break;
    case GDK_KEY_Home: case GDK_KEY_KP_Home: bpz_move(zoom.down, -all); break;
    case GDK_KEY_End: case GDK_KEY_KP_End: bpz_move(zoom.down, all); break;
    default: return FALSE;
    }
    return TRUE;
}

/* Lays the scroll bars over the empty margin of the preview, so that they never change its size. */
static GtkWidget *bpz_build(void) {
    GtkWidget *overlay = gtk_overlay_new();
    zoom.across = gtk_adjustment_new(0, 0, 0, 0, 0, 0);
    zoom.down = gtk_adjustment_new(0, 0, 0, 0, 0, 0);
    zoom.bar_across = gtk_scrollbar_new(GTK_ORIENTATION_HORIZONTAL, zoom.across);
    zoom.bar_down = gtk_scrollbar_new(GTK_ORIENTATION_VERTICAL, zoom.down);
    zoom.text = gtk_label_new(NULL);
    g_object_set(zoom.bar_across, "valign", GTK_ALIGN_END, "margin-end", BPZ_BAR, "no-show-all", TRUE, NULL);
    g_object_set(zoom.bar_down, "halign", GTK_ALIGN_END, "margin-bottom", BPZ_BAR, "no-show-all", TRUE, NULL);
    gtk_container_add(GTK_CONTAINER(overlay), view.preview);
    gtk_overlay_add_overlay(GTK_OVERLAY(overlay), zoom.bar_across);
    gtk_overlay_add_overlay(GTK_OVERLAY(overlay), zoom.bar_down);
    atk_object_set_name(gtk_widget_get_accessible(zoom.bar_across), "Move page sideways");
    atk_object_set_name(gtk_widget_get_accessible(zoom.bar_down), "Move page up or down");
    g_signal_connect(zoom.across, "value-changed", G_CALLBACK(bpz_moved), &zoom.x);
    g_signal_connect(zoom.down, "value-changed", G_CALLBACK(bpz_moved), &zoom.y);
    gtk_widget_add_events(view.preview, GDK_BUTTON_PRESS_MASK | GDK_BUTTON1_MOTION_MASK | GDK_KEY_PRESS_MASK |
                                            GDK_SCROLL_MASK | GDK_SMOOTH_SCROLL_MASK);
    g_object_connect(view.preview, "signal::size-allocate", bpz_allocated, NULL, "signal::scroll-event", bpz_scroll,
                     NULL, "signal::button-press-event", bpz_press, NULL, "signal::motion-notify-event", bpz_drag,
                     NULL, "signal::key-press-event", bpz_key, NULL, NULL);
    return overlay;
}

#endif
