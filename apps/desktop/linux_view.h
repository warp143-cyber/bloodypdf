/* Page preview and thumbnail strip for the GTK workspace. Included once, by linux.c. */
#ifndef BP_LINUX_VIEW_H
#define BP_LINUX_VIEW_H

#include <gtk/gtk.h>
#include <math.h>
#include <stddef.h>
#include <stdint.h>

#include "linux_pdfium.h"

/* The one focus and accent color, shared by the stylesheet and Cairo drawing. */
#include "ui_tokens.h"
#define BP_FOCUS BP_FOCUS_HEX
enum { BPV_CELL = 132, BPV_THUMB_W = 108, BPV_PADDING = 24, BPV_CACHE_LIMIT = 96, BPV_EDGE = 40 };
enum { BP_MOVE = 3, BP_SELECT = 8 };
typedef void (*BpViewAction)(int kind, uint64_t a, uint64_t b, const char *text);

typedef struct {
    cairo_surface_t *surface;
    gboolean tried;
    int scale; /* Display scale of the last try. */
} BpThumb;

typedef struct {
    uint64_t generation;
    int index, width, height, scale;
    double zoom; /* Pixels per point, or 0 to fit the page to the box. */
    GdkRectangle part; /* Visible or rendered part of a zoomed page. Empty when the page is fitted. */
    int full_width, full_height; /* The whole page at this zoom, or the larger one of a comparison. */
} BpPageKey;

typedef struct {
    GtkWidget *preview, *strip;
    GtkAdjustment *adjust;
    BpViewAction action;
    BpPdf *doc;
    char *error;
    BpThumb *thumbs;
    int doc_pages, cached;
    int thumb_height, strip_height;
    uint64_t generation; /* Bumped on every content change. */
    int pages, selected;
    cairo_surface_t *page;
    BpPageKey page_key;
    guint idle, drag_timer;
    gboolean paused; /* A write is pending, so bpv_schedule must not start idle rendering. */
    gboolean pressed, dragging;
    int drag_from;
    uint64_t drag_generation;
    double press_x, press_y, pointer_x;
} BpView;

static BpView view;

/* In linux_compare.h. */
static void bpc_clear(void);
static int bpc_padding_y(void);
static void bpc_fit(BpPageKey *key);
static gboolean bpc_step(const BpPageKey *before);
static void bpc_extent(BpPdf *doc, int index, double *width, double *height);

/* In linux_zoom.h. */
static void bpz_place(BpPageKey *key);
static BpPageKey bpz_grow(const BpPageKey *want);
static gboolean bpz_lacks(const GdkRectangle *have, const GdkRectangle *want);

static void bpv_color(cairo_t *cr, const char *hex) {
    GdkRGBA color = {0, 0, 0, 1};
    gdk_rgba_parse(&color, hex);
    gdk_cairo_set_source_rgba(cr, &color);
}

static void bpv_redraw(void) {
    gtk_widget_queue_draw(view.preview);
    gtk_widget_queue_draw(view.strip);
}

static void bpv_clear(void) {
    bpc_clear();
    for (int i = 0; i < view.doc_pages; i++) g_clear_pointer(&view.thumbs[i].surface, cairo_surface_destroy);
    g_clear_pointer(&view.thumbs, g_free);
    g_clear_pointer(&view.page, cairo_surface_destroy);
    g_clear_pointer(&view.error, g_free);
    g_clear_pointer(&view.doc, bp_pdf_close);
    view.doc_pages = view.cached = 0;
    view.generation++;
}

static void bpv_load(const uint8_t *pdf, size_t n) {
    view.doc = bp_pdf_open(pdf, n, &view.error);
    view.doc_pages = bp_pdf_count(view.doc);
    view.thumbs = g_new0(BpThumb, view.doc_pages);
}

/* Whole pixels before a page of this size that is centered in a larger space. */
static int bpv_inset(int space, double size) {
    return (space - MAX(1, (int)(size + 0.5))) / 2;
}

/* Renders one page, or a part of it, at the zoom or box in the key. Returns NULL when it cannot be shown. */
static cairo_surface_t *bpv_render(BpPdf *doc, const BpPageKey *key) {
    double pw, ph;
    if (!bp_pdf_size(doc, key->index, &pw, &ph) || pw >= 1e7 || ph >= 1e7) return NULL;
    int scale = key->scale;
    double ratio = key->zoom > 0 ? key->zoom : MIN(key->width / pw, key->height / ph);
    double w = pw * ratio, h = ph * ratio;
    if (scale < 1 || !(w * scale < G_MAXINT && h * scale < G_MAXINT)) return NULL;
    int page_width = MAX(1, (int)(w * scale + 0.5));
    int page_height = MAX(1, (int)(h * scale + 0.5));
    int x = 0, y = 0, width = page_width, height = page_height;
    if (key->part.width > 0) {
        if (MAX(key->full_width, key->full_height) > G_MAXINT / scale) return NULL;
        x = (bpv_inset(key->full_width, w) - key->part.x) * scale;
        y = (bpv_inset(key->full_height, h) - key->part.y) * scale;
        width = key->part.width * scale;
        height = key->part.height * scale;
    }
    cairo_surface_t *surface = bp_pdf_render(doc, key->index, x, y, page_width, page_height, width, height);
    if (surface) cairo_surface_set_device_scale(surface, scale, scale);
    return surface;
}

static void bpv_visible(int *first, int *last) {
    double offset = gtk_adjustment_get_value(view.adjust);
    int width = gtk_widget_get_allocated_width(view.strip);
    *first = MAX(0, (int)(offset / BPV_CELL));
    *last = MIN(view.pages - 1, (int)((offset + width) / BPV_CELL));
}

static BpPageKey bpv_wanted_page(void) {
    BpPageKey key = {view.generation, view.selected,
                     gtk_widget_get_allocated_width(view.preview) - 2 * BPV_PADDING,
                     gtk_widget_get_allocated_height(view.preview) - 2 * bpc_padding_y(),
                     gtk_widget_get_scale_factor(view.preview), 0, {0}, 0, 0};
    bpc_fit(&key);
    bpz_place(&key);
    return key;
}

static gboolean bpv_page_stale(const BpPageKey *have, const BpPageKey *want) {
    if (!view.doc || view.pages == 0 || want->width < 1 || want->height < 1) return FALSE;
    return have->generation != want->generation || have->index != want->index ||
           have->width != want->width || have->height != want->height ||
           have->scale != want->scale || have->zoom != want->zoom || bpz_lacks(&have->part, &want->part);
}

static void bpv_trim_cache(int first, int last) {
    if (view.cached <= BPV_CACHE_LIMIT) return;
    for (int i = 0; i < view.doc_pages; i++) {
        BpThumb *thumb = &view.thumbs[i];
        if ((i >= first && i <= last) || !thumb->surface) continue;
        g_clear_pointer(&thumb->surface, cairo_surface_destroy);
        thumb->tried = FALSE;
        view.cached--;
    }
}

/* Renders one item per turn so that input stays responsive with large photos. */
static gboolean bpv_idle(gpointer data) {
    (void)data;
    BpPageKey want = bpv_wanted_page();
    if (bpv_page_stale(&view.page_key, &want)) {
        g_clear_pointer(&view.page, cairo_surface_destroy);
        view.page_key = bpz_grow(&want);
        view.page = bpv_render(view.doc, &view.page_key);
        gtk_widget_queue_draw(view.preview);
        return G_SOURCE_CONTINUE;
    }
    if (bpc_step(&want)) return G_SOURCE_CONTINUE;
    int first, last, scale = gtk_widget_get_scale_factor(view.strip);
    bpv_visible(&first, &last);
    for (int i = first; i <= last && i < view.doc_pages; i++) {
        BpThumb *thumb = &view.thumbs[i];
        if (thumb->tried && thumb->scale == scale) continue;
        if (thumb->surface) view.cached--; /* Rendered for another display scale. */
        g_clear_pointer(&thumb->surface, cairo_surface_destroy);
        thumb->tried = TRUE;
        thumb->scale = scale;
        BpPageKey key = {view.generation, i, BPV_THUMB_W, view.thumb_height, scale, 0, {0}, 0, 0};
        thumb->surface = bpv_render(view.doc, &key);
        if (thumb->surface) view.cached++;
        bpv_trim_cache(first, last);
        gtk_widget_queue_draw(view.strip);
        return G_SOURCE_CONTINUE;
    }
    view.idle = 0;
    return G_SOURCE_REMOVE;
}

static void bpv_schedule(void) {
    if (view.doc && !view.idle && !view.paused) view.idle = g_idle_add(bpv_idle, NULL);
}

/* Centers the surface in the box, scaled by ratio, or to fit the box when ratio is 0. */
static void bpv_paint(cairo_t *cr, cairo_surface_t *surface, GdkRectangle box, double ratio) {
    double sx = 1, sy = 1;
    cairo_surface_get_device_scale(surface, &sx, &sy);
    double w = cairo_image_surface_get_width(surface) / sx;
    double h = cairo_image_surface_get_height(surface) / sy;
    if (ratio <= 0) ratio = MIN(box.width / w, box.height / h);
    if (ratio > 0.98 && ratio < 1.02) ratio = 1; /* Keep rounded sizes pixel sharp. */
    int x = box.x + (int)((box.width - w * ratio) / 2);
    int y = box.y + (int)((box.height - h * ratio) / 2);
    cairo_save(cr);
    cairo_translate(cr, x, y);
    cairo_scale(cr, ratio, ratio);
    cairo_set_source_surface(cr, surface, 0, 0);
    cairo_paint(cr);
    cairo_restore(cr);
    bpv_color(cr, BP_BORDER_HEX);
    cairo_set_line_width(cr, 1);
    cairo_rectangle(cr, x - 0.5, y - 0.5, w * ratio + 1, h * ratio + 1);
    cairo_stroke(cr);
}

static void bpv_text(GtkWidget *widget, cairo_t *cr, const char *text, GdkRectangle box) {
    PangoLayout *layout = gtk_widget_create_pango_layout(widget, text);
    int height = 0;
    pango_layout_set_width(layout, MAX(1, box.width) * PANGO_SCALE);
    pango_layout_set_wrap(layout, PANGO_WRAP_WORD_CHAR);
    pango_layout_set_alignment(layout, PANGO_ALIGN_CENTER);
    pango_layout_get_pixel_size(layout, NULL, &height);
    bpv_color(cr, "#3e4c59");
    cairo_move_to(cr, box.x, box.y + (box.height - height) / 2);
    pango_cairo_show_layout(cr, layout);
    g_object_unref(layout);
}

/* Draws the preview with the helpers above, and defines bp_ui_compare. */
#include "linux_compare.h"

static gboolean bpv_drag_live(void) {
    return view.dragging && view.drag_generation == view.generation;
}

/* Insertion gap from 0 to pages under the pointer. */
static int bpv_gap(double x) {
    double position = x + gtk_adjustment_get_value(view.adjust) + BPV_CELL / 2.0;
    return position <= 0 ? 0 : (int)MIN((double)view.pages, position / BPV_CELL);
}

static void bpv_draw_cell(GtkWidget *widget, cairo_t *cr, int index, int x) {
    GdkRectangle box = {x + (BPV_CELL - BPV_THUMB_W) / 2, 12, BPV_THUMB_W, view.thumb_height};
    GdkRectangle label = {x, 12 + view.thumb_height, BPV_CELL, view.strip_height - view.thumb_height - 16};
    BpThumb *thumb = index < view.doc_pages ? &view.thumbs[index] : NULL;
    if (index == view.selected) {
        cairo_rectangle(cr, x + 4, 4, BPV_CELL - 8, view.strip_height - 8);
        bpv_color(cr, "#dbe7f7");
        cairo_fill_preserve(cr);
        bpv_color(cr, BP_FOCUS);
        /* Even widths on integer edges fill whole pixels. A 1px stroke would blend to half contrast. */
        cairo_set_line_width(cr, gtk_widget_has_focus(widget) ? 4 : 2);
        cairo_stroke(cr);
    }
    if (thumb && thumb->surface) {
        bpv_paint(cr, thumb->surface, box, 0);
    } else {
        bpv_text(widget, cr, thumb && !thumb->tried ? "Loading…" : "No preview", box);
    }
    char *number = g_strdup_printf("%d", index + 1);
    bpv_text(widget, cr, number, label);
    g_free(number);
}

static gboolean bpv_draw_strip(GtkWidget *widget, cairo_t *cr, gpointer data) {
    (void)data;
    double offset = gtk_adjustment_get_value(view.adjust);
    int first, last;
    bpv_visible(&first, &last);
    bpv_color(cr, "#ffffff");
    cairo_paint(cr);
    for (int i = first; i <= last; i++)
        bpv_draw_cell(widget, cr, i, (int)((double)i * BPV_CELL - offset));
    if (bpv_drag_live()) {
        double x = (double)bpv_gap(view.pointer_x) * BPV_CELL - offset;
        bpv_color(cr, BP_FOCUS);
        cairo_rectangle(cr, MAX(0, x - 2), 4, 4, view.strip_height - 8);
        cairo_fill(cr);
    }
    bpv_schedule();
    return TRUE;
}

static void bpv_sync_scroll(void) {
    double width = gtk_widget_get_allocated_width(view.strip);
    double upper = MAX((double)view.pages * BPV_CELL, width);
    double value = MIN(gtk_adjustment_get_value(view.adjust), upper - width);
    gtk_adjustment_configure(view.adjust, value, 0, upper, BPV_CELL, width * 0.9, width);
}

/* Narrowing keeps a fully visible selected page in view. A page scrolled away stays where it is. */
static void bpv_allocated(GtkWidget *widget, GdkRectangle *box, gpointer data) {
    (void)widget, (void)box, (void)data;
    double left = (double)view.selected * BPV_CELL, right = left + BPV_CELL;
    double offset = gtk_adjustment_get_value(view.adjust), page = gtk_adjustment_get_page_size(view.adjust);
    gboolean keep = view.pages > 0 && !view.pressed && offset <= left && right <= offset + page;
    bpv_sync_scroll();
    if (keep && gtk_adjustment_get_page_size(view.adjust) < page)
        gtk_adjustment_clamp_page(view.adjust, left, right);
}

static void bpv_end_drag(void) {
    view.pressed = view.dragging = FALSE;
    if (view.drag_timer) g_source_remove(view.drag_timer);
    view.drag_timer = 0;
    gtk_widget_queue_draw(view.strip);
}

static gboolean bpv_edge_scroll(gpointer data) {
    (void)data;
    if (!bpv_drag_live()) {
        view.drag_timer = 0;
        return G_SOURCE_REMOVE;
    }
    int width = gtk_widget_get_allocated_width(view.strip);
    double step = view.pointer_x < BPV_EDGE ? -16 : view.pointer_x > width - BPV_EDGE ? 16 : 0;
    if (step != 0)
        gtk_adjustment_set_value(view.adjust, gtk_adjustment_get_value(view.adjust) + step);
    return G_SOURCE_CONTINUE;
}

static gboolean bpv_press(GtkWidget *widget, GdkEventButton *event, gpointer data) {
    (void)data;
    if (event->button != GDK_BUTTON_PRIMARY || event->type != GDK_BUTTON_PRESS) return FALSE;
    double cell = (event->x + gtk_adjustment_get_value(view.adjust)) / BPV_CELL;
    if (cell < 0 || cell >= view.pages) return FALSE;
    gtk_widget_grab_focus(widget);
    view.pressed = TRUE;
    view.dragging = FALSE;
    view.drag_from = (int)cell;
    view.drag_generation = view.generation;
    view.press_x = view.pointer_x = event->x;
    view.press_y = event->y;
    if (view.drag_from != view.selected) view.action(BP_SELECT, (uint64_t)view.drag_from, 0, NULL);
    return TRUE;
}

static gboolean bpv_motion(GtkWidget *widget, GdkEventMotion *event, gpointer data) {
    (void)data;
    if (!view.pressed) return FALSE;
    view.pointer_x = event->x;
    if (!view.dragging && gtk_drag_check_threshold(widget, (int)view.press_x, (int)view.press_y,
                                                   (int)event->x, (int)event->y)) {
        view.dragging = TRUE;
        if (!view.drag_timer) view.drag_timer = g_timeout_add(30, bpv_edge_scroll, NULL);
    }
    gtk_widget_queue_draw(widget);
    return TRUE;
}

static gboolean bpv_release(GtkWidget *widget, GdkEventButton *event, gpointer data) {
    (void)widget, (void)data;
    if (event->button != GDK_BUTTON_PRIMARY || !view.pressed) return FALSE;
    int gap = bpv_gap(event->x);
    int target = gap > view.drag_from ? gap - 1 : gap;
    gboolean move = bpv_drag_live() && target != view.drag_from;
    bpv_end_drag();
    if (move) view.action(BP_MOVE, (uint64_t)view.drag_from, (uint64_t)target, NULL);
    return TRUE;
}

static gboolean bpv_grab_broken(GtkWidget *widget, GdkEvent *event, gpointer data) {
    (void)widget, (void)event, (void)data;
    bpv_end_drag();
    return FALSE;
}

static gboolean bpv_scroll(GtkWidget *widget, GdkEventScroll *event, gpointer data) {
    (void)widget, (void)data;
    double dx = 0, dy = 0;
    if (!gdk_event_get_scroll_deltas((GdkEvent *)event, &dx, &dy))
        dx = event->direction == GDK_SCROLL_UP || event->direction == GDK_SCROLL_LEFT ? -1 : 1;
    double value = gtk_adjustment_get_value(view.adjust) + (dx + dy) * BPV_CELL / 2;
    gtk_adjustment_set_value(view.adjust, value);
    return TRUE;
}

static gboolean bpv_key(GtkWidget *widget, GdkEventKey *event, gpointer data) {
    (void)widget, (void)data;
    int target = view.selected;
    if (view.pages == 0 || (event->state & gtk_accelerator_get_default_mod_mask())) return FALSE;
    switch (event->keyval) {
    case GDK_KEY_Escape: bpv_end_drag(); return TRUE;
    case GDK_KEY_Left: case GDK_KEY_KP_Left: target--; break;
    case GDK_KEY_Right: case GDK_KEY_KP_Right: target++; break;
    case GDK_KEY_Home: case GDK_KEY_KP_Home: target = 0; break;
    case GDK_KEY_End: case GDK_KEY_KP_End: target = view.pages - 1; break;
    default: return FALSE;
    }
    target = CLAMP(target, 0, view.pages - 1);
    if (target != view.selected) view.action(BP_SELECT, (uint64_t)target, 0, NULL);
    else if (!view.pressed) gtk_adjustment_clamp_page(view.adjust, (double)target * BPV_CELL, (target + 1.0) * BPV_CELL);
    return TRUE;
}

#endif
