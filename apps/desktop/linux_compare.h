/* Main preview: one page, or Before and After at one zoom. Included once, by linux_view.h. */
#ifndef BP_LINUX_COMPARE_H
#define BP_LINUX_COMPARE_H

enum { BPC_OFF = 0, BPC_SAME = 1, BPC_TARGET = 2 }; /* ABI modes of bp_ui_compare. */
enum { BPC_LABEL = 24, BPC_PAGE_MIN = 32, BPC_PAGE_GOAL = 96, BPC_PADDING_MIN = 4 };

typedef struct {
    uint64_t mode;
    BpPdf *doc; /* After, for BPC_TARGET only. NULL when it could not be opened. */
    char *error;
    uint64_t generation; /* Bumped on every change, and never reset. */
    cairo_surface_t *page;
    BpPageKey key;
} BpCompare;

static BpCompare bpc;

static void bpc_clear(void) {
    g_clear_pointer(&bpc.page, cairo_surface_destroy);
    g_clear_pointer(&bpc.error, g_free);
    g_clear_pointer(&bpc.doc, bp_pdf_close);
    bpc.mode = BPC_OFF;
    bpc.generation++;
}

/* Give the page the first 96 pixels below its label before expanding the margins. */
static int bpc_padding_y(void) {
    int spare = gtk_widget_get_allocated_height(view.preview) - BPC_LABEL - BPC_PAGE_GOAL;
    return CLAMP(spare / 2, BPC_PADDING_MIN, BPV_PADDING);
}

/* Grows the extent to include one page, when that page has a usable size. */
static void bpc_extent(BpPdf *doc, int index, double *width, double *height) {
    double w = 0, h = 0;
    if (!bp_pdf_size(doc, index, &w, &h) || w >= 1e7 || h >= 1e7) return;
    *width = MAX(*width, w);
    *height = MAX(*height, h);
}

/* Narrows the full preview area to one pane and picks the zoom at which both pages fit. */
static void bpc_fit(BpPageKey *key) {
    double w = 0, h = 0;
    if (bpc.mode == BPC_OFF || view.pages == 0) return;
    key->width = (key->width - BPV_PADDING) / 2;
    key->height -= BPC_LABEL;
    if (key->width < 1 || key->height < 1) return;
    bpc_extent(view.doc, key->index, &w, &h);
    bpc_extent(bpc.doc, key->index, &w, &h);
    if (w > 0 && h > 0) key->zoom = MIN(key->width / w, key->height / h);
}

static BpPageKey bpc_wanted(const BpPageKey *before) {
    BpPageKey key = *before;
    key.generation = bpc.generation;
    return key;
}

/* Renders the After page if needed. Returns TRUE when it used this idle turn. */
static gboolean bpc_step(const BpPageKey *before) {
    BpPageKey want = bpc_wanted(before);
    if (!bpc.doc || !bpv_page_stale(&bpc.key, &want)) return FALSE;
    g_clear_pointer(&bpc.page, cairo_surface_destroy);
    bpc.key = bpz_grow(&want);
    bpc.page = bpv_render(bpc.doc, &bpc.key);
    gtk_widget_queue_draw(view.preview);
    return TRUE;
}

#include "linux_zoom.h" /* Here because it reads bpc. */

static gboolean bpc_text_fits(PangoLayout *layout, const char *text, int room) {
    int height = 0;
    pango_layout_set_text(layout, text, -1);
    pango_layout_get_pixel_size(layout, NULL, &height);
    return height <= room;
}

/* Centers a message inside the box. When the measured text is too tall, it drops the blank line, then
 * the detail, then keeps the title on one line. Only a font taller than the box is drawn smaller. */
static void bpc_message(GtkWidget *widget, cairo_t *cr, const char *title, const char *detail,
                        GdkRectangle box) {
    static const char *const gaps[] = {"\n\n", "\n"};
    if (box.width < 1 || box.height < 1) return;
    PangoLayout *layout = gtk_widget_create_pango_layout(widget, NULL);
    gboolean fits = FALSE;
    int height = 0;
    pango_layout_set_width(layout, box.width * PANGO_SCALE);
    pango_layout_set_wrap(layout, PANGO_WRAP_WORD_CHAR);
    pango_layout_set_alignment(layout, PANGO_ALIGN_CENTER);
    for (guint i = 0; detail && *detail && !fits && i < G_N_ELEMENTS(gaps); i++) {
        char *text = g_strconcat(title, gaps[i], detail, NULL);
        fits = bpc_text_fits(layout, text, box.height);
        g_free(text);
    }
    if (!fits && !bpc_text_fits(layout, title, box.height))
        pango_layout_set_ellipsize(layout, PANGO_ELLIPSIZE_END);
    pango_layout_get_pixel_size(layout, NULL, &height);
    double ratio = height > box.height ? (double)box.height / height : 1;
    cairo_save(cr);
    bpv_color(cr, "#3e4c59");
    cairo_translate(cr, box.x + box.width * (1 - ratio) / 2, box.y + (int)((box.height - height * ratio) / 2));
    cairo_scale(cr, ratio, ratio);
    cairo_move_to(cr, 0, 0);
    pango_cairo_show_layout(cr, layout);
    cairo_restore(cr);
    g_object_unref(layout);
}

/* Paints a cached page, stretched to the wanted zoom until its new rendering is ready. */
static void bpc_page(GtkWidget *widget, cairo_t *cr, BpPdf *doc, cairo_surface_t *page,
                     const BpPageKey *have, const BpPageKey *want, GdkRectangle box) {
    gboolean stale = bpv_page_stale(have, want);
    if (page && have->generation == want->generation && have->index == want->index) {
        gboolean fitted = have->part.width < 1 && want->part.width < 1;
        if (fitted) bpv_paint(cr, page, box, have->zoom > 0 && want->zoom > 0 ? want->zoom / have->zoom : 0);
        else bpz_paint(cr, doc, page, have, want, box);
    } else {
        bpc_message(widget, cr, stale ? "Loading page…" : "This page cannot be shown.", NULL, box);
    }
    if (stale) bpv_schedule();
}

static void bpc_draw(GtkWidget *widget, cairo_t *cr, const BpPageKey *want) {
    int top = bpc_padding_y();
    GdkRectangle label = {BPV_PADDING, top / 2, want->width, BPC_LABEL};
    GdkRectangle box = {BPV_PADDING, top + BPC_LABEL, want->width, want->height};
    BpPageKey after = bpc_wanted(want);
    bpv_text(widget, cr, "Before", label);
    bpc_page(widget, cr, view.doc, view.page, &view.page_key, want, box);
    label.x = box.x += want->width + BPV_PADDING;
    bpv_text(widget, cr, "After", label);
    if (bpc.mode == BPC_SAME) {
        bpc_page(widget, cr, view.doc, view.page, &view.page_key, want, box);
    } else if (bpc.doc) {
        bpc_page(widget, cr, bpc.doc, bpc.page, &bpc.key, &after, box);
    } else {
        bpc_message(widget, cr, "Comparison unavailable", bpc.error, box);
    }
}

static gboolean bpv_draw_preview(GtkWidget *widget, cairo_t *cr, gpointer data) {
    (void)data;
    BpPageKey want = bpv_wanted_page();
    GdkRectangle box = {BPV_PADDING, bpc_padding_y(), want.width, want.height};
    bpv_color(cr, "#e4e7eb");
    cairo_paint(cr);
    if (view.pages == 0) {
        bpc_message(widget, cr, "Add files to start", "PDF files and photos stay on this computer.", box);
    } else if (!view.doc) {
        bpc_message(widget, cr, "Preview unavailable", view.error, box);
    } else if (bpc.mode != BPC_OFF) {
        bpc_draw(widget, cr, &want);
    } else {
        bpc_page(widget, cr, view.doc, view.page, &view.page_key, &want, box);
    }
    if (gtk_widget_has_focus(widget)) {
        bpv_color(cr, BP_FOCUS);
        cairo_set_line_width(cr, 4); /* The outer half lies outside the widget. */
        cairo_rectangle(cr, 0, 0, gtk_widget_get_allocated_width(widget), gtk_widget_get_allocated_height(widget));
        cairo_stroke(cr);
    }
    return TRUE;
}

/* Call after bp_ui_preview and before bp_ui_update. The bytes are borrowed for this call only.
 * Mode 0 shows one page, 1 compares the original with itself, 2 shows the bytes as After. */
void bp_ui_compare(uint64_t mode, const uint8_t *pdf, size_t n) {
    if (!view.preview) return;
    bpc_clear(); /* Frees the old After first, so at most two documents are held. */
    if (view.doc && (mode == BPC_SAME || mode == BPC_TARGET)) bpc.mode = mode;
    if (bpc.mode == BPC_TARGET && pdf && n) bpc.doc = bp_pdf_open(pdf, n, &bpc.error);
    gtk_widget_queue_draw(view.preview);
}

#endif
