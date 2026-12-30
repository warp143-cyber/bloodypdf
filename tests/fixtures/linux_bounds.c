/* Checks that the GTK workspace fits short displays with up to three lines of status, that thumbnails follow
 * the display scale, that a failed comparison stays inside its page box, and that the photo warning and the
 * Crop page dialog fit.
 * The arguments are the expected logical work area, so a run on the wrong display fails.
 *
 * Set BLOODYPDF_LINUX_PDFIUM to the application's libpdfium.so. Build from the repository root:
 *   out="$(mktemp -d)"
 *   cp "$BLOODYPDF_LINUX_PDFIUM" "$out/libpdfium.so"
 *   cc -Wall -Wextra tests/fixtures/linux_bounds.c -o "$out/linux_bounds" \
 *      apps/desktop/linux_pdfium.c $(pkg-config --cflags --libs gtk+-3.0) -lm -ldl
 * Run each size on its own private X display, without a window manager or panel:
 *   GDK_BACKEND=x11 GDK_SCALE=2 xvfb-run -a -s "-screen 0 1920x1024x24" "$out/linux_bounds" 960 512
 *   GDK_BACKEND=x11 GDK_SCALE=2 xvfb-run -a -s "-screen 0 1920x960x24" "$out/linux_bounds" 960 480
 *   GDK_BACKEND=x11 GDK_SCALE=2 xvfb-run -a -s "-screen 0 1600x900x24" "$out/linux_bounds" 800 450
 *   GDK_BACKEND=x11 GDK_SCALE=2 GDK_DPI_SCALE=1.50 \
 *      xvfb-run -a -s "-screen 0 1600x900x24" "$out/linux_bounds" 800 450
 *   GDK_BACKEND=x11 GDK_SCALE=1 xvfb-run -a -s "-screen 0 1440x960x24" "$out/linux_bounds" 1440 960
 * Repeat the run at text size 1.50 with a wide font. Put these lines in gtk-3.0/settings.ini in an empty folder
 * and set XDG_CONFIG_HOME to that folder:
 *   [Settings]
 *   gtk-font-name=DejaVu Sans 10 */
#include <cairo-pdf.h>
#include <stdio.h>
#include <stdlib.h>

#include "../../apps/desktop/linux.c"

enum { PAGES = 12, SETTLE_MS = 300, RENDER_MS = 3000, LIMIT_SECONDS = 30 };
/* Smallest drawn page height, without the preview padding. Displays of NORMAL_HEIGHT and up need more. */
enum { SHORT_PAGE = 32, NORMAL_PAGE = 120, NORMAL_HEIGHT = 768 };
enum { TOGGLES = 4, BASE_DPI = 96 };

static int checks, failures;
static const char *stage = "open";

/* Continues after a failure, so that one run reports every part that does not fit. */
static gboolean check(gboolean passed, const char *what) {
    checks++;
    if (passed) return TRUE;
    failures++;
    fprintf(stderr, "linux_bounds: %s: failed: %s\n", stage, what);
    return FALSE;
}

static gboolean expired(gpointer data) {
    (void)data;
    fprintf(stderr, "linux_bounds: %s: timed out\n", stage);
    exit(1);
    return G_SOURCE_REMOVE;
}

static gboolean rendered(void) {
    return view.page && view.thumbs && view.thumbs[view.selected].tried && !view.idle;
}

/* Lets resizing finish, then waits a limited time for the page and thumbnail. */
static void settle(void) {
    gint64 start = g_get_monotonic_time();
    gint64 least = start + SETTLE_MS * G_TIME_SPAN_MILLISECOND, most = start + RENDER_MS * G_TIME_SPAN_MILLISECOND;
    while (g_get_monotonic_time() < least || (!rendered() && g_get_monotonic_time() < most))
        if (!gtk_main_iteration_do(FALSE)) g_usleep(1000);
}

static gboolean inside(GdkRectangle inner, GdkRectangle outer, int slack) {
    return inner.x >= outer.x - slack && inner.y >= outer.y - slack &&
           inner.x + inner.width <= outer.x + outer.width + slack &&
           inner.y + inner.height <= outer.y + outer.height + slack;
}

static void check_inside(GdkRectangle inner, GdkRectangle outer, int slack, const char *what) {
    if (check(inside(inner, outer, slack), what)) return;
    fprintf(stderr, "  %dx%d at %d,%d is not inside %dx%d at %d,%d\n", inner.width, inner.height, inner.x, inner.y,
            outer.width, outer.height, outer.x, outer.y);
}

static GdkRectangle own_box(GtkWidget *widget) {
    return (GdkRectangle){0, 0, gtk_widget_get_allocated_width(widget), gtk_widget_get_allocated_height(widget)};
}

/* Covers every visible widget, including the title, the scrollbar and the labels inside buttons. */
static void check_tree(GtkWidget *widget, gpointer data) {
    if (!gtk_widget_get_mapped(widget)) return;
    GdkRectangle box = own_box(widget);
    const char *type = G_OBJECT_TYPE_NAME(widget);
    const char *text = GTK_IS_LABEL(widget) ? gtk_label_get_text(GTK_LABEL(widget)) : "";
    char *what = g_strdup_printf("%s \"%.40s\" fits the window", type, text);
    if (check(gtk_widget_translate_coordinates(widget, ui.window, 0, 0, &box.x, &box.y), what))
        check_inside(box, own_box(ui.window), 0, what);
    g_free(what);
    if (GTK_IS_CONTAINER(widget)) gtk_container_foreach(GTK_CONTAINER(widget), check_tree, data);
}

static void check_window(void) {
    GdkRectangle frame;
    gdk_window_get_frame_extents(gtk_widget_get_window(ui.window), &frame);
    check_inside(frame, style_work_area(ui.window), 0, "the window fits the work area");
    gtk_container_foreach(GTK_CONTAINER(ui.window), check_tree, NULL);
}

static int measured_lines(GtkWidget *label, const char *what);

/* A narrow row may split a button label over two lines, but must not cut it off. */
static void check_label(GtkWidget *widget, gpointer data) {
    if (GTK_IS_LABEL(widget)) check(measured_lines(widget, data) <= 2, data);
    else if (GTK_IS_CONTAINER(widget)) gtk_container_foreach(GTK_CONTAINER(widget), check_label, data);
}

/* Hiding or shrinking a control must not count as making it fit. */
static void check_controls(void) {
    for (int i = 0; i < CMD_BUTTONS; i++) {
        check(gtk_widget_get_mapped(ui.buttons[i]), commands[i].label);
        check(gtk_widget_get_allocated_height(ui.buttons[i]) >= BP_HIT, "a button keeps its input height");
        check_label(ui.buttons[i], (gpointer)commands[i].label);
    }
    check(gtk_widget_get_mapped(ui.entry), "the target size field is shown");
    check(gtk_widget_get_allocated_height(ui.entry) >= BP_HIT, "the target size field keeps its input height");
}

/* Compares the text as GTK draws it with the space the label received. */
static void check_text(GtkWidget *label, int lines, const char *what) {
    PangoLayout *layout = gtk_label_get_layout(GTK_LABEL(label));
    GtkAllocation place;
    PangoRectangle logical;
    int x = 0, y = 0;
    check(gtk_widget_get_mapped(label), what);
    gtk_widget_get_allocation(label, &place);
    gtk_label_get_layout_offsets(GTK_LABEL(label), &x, &y); /* Same origin as the allocation. */
    pango_layout_get_pixel_extents(layout, NULL, &logical);
    GdkRectangle text = {logical.x + x - place.x, logical.y + y - place.y, logical.width, logical.height};
    check(text.width > 0 && text.height > 0, what);
    check_inside(text, own_box(label), 1, what); /* Pango rounds outward to whole pixels. */
    if (!check(pango_layout_get_line_count(layout) == lines, what))
        fprintf(stderr, "  %d lines instead of %d\n", pango_layout_get_line_count(layout), lines);
    check(!pango_layout_is_ellipsized(layout), what);
}

/* Lays the text out again at the width the label received, and returns the lines it needs there. */
static int measured_lines(GtkWidget *label, const char *what) {
    PangoLayout *layout = gtk_widget_create_pango_layout(label, gtk_label_get_text(GTK_LABEL(label)));
    GdkRectangle need = {0}, box = own_box(label);
    if (gtk_label_get_line_wrap(GTK_LABEL(label))) {
        pango_layout_set_width(layout, box.width * PANGO_SCALE);
        pango_layout_set_wrap(layout, gtk_label_get_line_wrap_mode(GTK_LABEL(label)));
    }
    pango_layout_get_pixel_size(layout, &need.width, &need.height);
    check_inside(need, box, 1, what);
    int lines = pango_layout_get_line_count(layout);
    g_object_unref(layout);
    return lines;
}

static void check_preview(void) {
    int least = style_work_area(ui.window).height < NORMAL_HEIGHT ? SHORT_PAGE : NORMAL_PAGE;
    BpPageKey want = bpv_wanted_page();
    check(gtk_widget_get_mapped(view.preview), "the preview is shown");
    if (bpc.mode != BPC_OFF) {
        int room = gtk_widget_get_allocated_height(view.preview) - BPC_LABEL - 2 * BPC_PADDING_MIN;
        check(want.height >= MIN(room, 96), "the comparison grows before its margins");
    }
    if (!check(want.height >= least, "the preview has a usable height"))
        fprintf(stderr, "  %d pixels for the page, at least %d needed\n", want.height, least);
    check(view.page && !bpv_page_stale(&view.page_key, &want), "the page is rendered at the current size");
}

static void check_strip(void) {
    int left = (int)(view.selected * BPV_CELL - gtk_adjustment_get_value(view.adjust));
    GdkRectangle cell = {left, 0, BPV_CELL, view.strip_height};
    check(gtk_widget_get_mapped(view.strip), "the page strip is shown");
    check_inside(cell, own_box(view.strip), 1, "the selected thumbnail is fully visible");
    check(view.thumbs && view.thumbs[view.selected].surface, "the selected thumbnail is rendered");
}

/* The width of a line depends on the installed font, so measure it instead of assuming a length. */
static char *status_text(const char *start, int lines) {
    GString *text = g_string_new(start);
    PangoLayout *layout = gtk_widget_create_pango_layout(ui.status, text->str);
    int room = gtk_widget_get_allocated_width(ui.status), width = 0;
    pango_layout_get_pixel_size(layout, &width, NULL);
    while (lines == 2 && width < room + room / 10) {
        g_string_append(text, " Check the size limit.");
        pango_layout_set_text(layout, text->str, -1);
        pango_layout_get_pixel_size(layout, &width, NULL);
    }
    g_object_unref(layout);
    return g_string_free(text, FALSE);
}

static void check_fit(int lines) {
    check_window();
    check_controls();
    check_text(ui.status, lines, "the status text is not clipped");
    check_text(ui.position, 1, "the position text is not clipped");
    check_preview();
    check_strip();
}

static void check_message(const char *start, int lines, int selected) {
    char *text = status_text(start, lines);
    bp_ui_update(PAGES, (uint64_t)selected, CAN_SAVE | CAN_UNDO | CAN_REDO, (const uint8_t *)text, strlen(text));
    settle();
    check(strcmp(gtk_label_get_text(GTK_LABEL(ui.status)), text) == 0, "the whole message is set");
    g_free(text);
    check_fit(lines);
}

#include "linux_errors.h"

static void check_layout(int lines, int selected) {
    stage = lines > 1 ? "two line status" : "one line status";
    check_message("The copy was saved.", lines, selected);
}

static cairo_status_t append_pdf(void *bytes, const unsigned char *data, unsigned int length) {
    g_byte_array_append(bytes, data, length);
    return CAIRO_STATUS_SUCCESS;
}

static void load_pages(void) {
    GByteArray *pdf = g_byte_array_new();
    cairo_surface_t *surface = cairo_pdf_surface_create_for_stream(append_pdf, pdf, 595, 842);
    for (int i = 0; i < PAGES; i++) cairo_surface_show_page(surface);
    cairo_surface_destroy(surface);
    bp_ui_update(PAGES, 0, CAN_SAVE, NULL, 0);
    bp_ui_preview(pdf->data, pdf->len);
    g_byte_array_unref(pdf);
    check(view.doc_pages == PAGES, "the preview document loads");
    settle();
}

static int held_thumbs(void) {
    int held = 0;
    for (int i = 0; i < view.doc_pages; i++) held += view.thumbs[i].surface != NULL;
    return held;
}

static gboolean has_scale(cairo_surface_t *surface, int scale) {
    double x = 0, y = 0;
    if (!surface) return FALSE;
    cairo_surface_get_device_scale(surface, &x, &y);
    return x == scale && y == scale;
}

/* Swaps in a thumbnail made for another display scale, as after moving the window between displays. */
static void check_stale_thumb(void) {
    BpThumb *thumb = view.thumbs ? &view.thumbs[view.selected] : NULL;
    int scale = gtk_widget_get_scale_factor(view.strip), other = scale == 1 ? 2 : 1;
    stage = "thumbnail scale";
    if (!check(thumb && has_scale(thumb->surface, scale), "the thumbnail starts at the display scale")) return;
    check(thumb->scale == scale, "the cache records the display scale");
    int width = cairo_image_surface_get_width(thumb->surface);
    BpPageKey key = {view.generation, view.selected, BPV_THUMB_W, view.thumb_height, other, 0, {0}, 0, 0};
    cairo_surface_destroy(thumb->surface);
    thumb->surface = bpv_render(view.doc, &key);
    thumb->scale = other;
    check(has_scale(thumb->surface, other), "the stale thumbnail has the other scale");
    gtk_widget_queue_draw(view.strip);
    settle();
    check(thumb->scale == scale, "a redraw restores the recorded scale");
    if (check(has_scale(thumb->surface, scale), "a redraw renders the thumbnail at the display scale"))
        check(cairo_image_surface_get_width(thumb->surface) == width, "the thumbnail regains its pixel width");
    if (!check(view.cached == held_thumbs(), "the cache count matches the thumbnails held"))
        fprintf(stderr, "  %d counted, %d held\n", view.cached, held_thumbs());
}

/* Draws the preview into memory, so that nothing else on the display is measured. */
static cairo_surface_t *draw_preview(void) {
    GdkRectangle area = own_box(view.preview);
    int scale = gtk_widget_get_scale_factor(view.preview);
    cairo_surface_t *surface = cairo_image_surface_create(CAIRO_FORMAT_RGB24, area.width * scale, area.height * scale);
    cairo_surface_set_device_scale(surface, scale, scale);
    cairo_t *cr = cairo_create(surface);
    bpv_draw_preview(view.preview, cr, NULL);
    check(cairo_status(cr) == CAIRO_STATUS_SUCCESS, "the preview draws into memory");
    cairo_destroy(cr);
    cairo_surface_flush(surface);
    return surface;
}

static uint32_t pixel(cairo_surface_t *surface, int x, int y) {
    const unsigned char *row = cairo_image_surface_get_data(surface) + y * cairo_image_surface_get_stride(surface);
    return ((const uint32_t *)(const void *)row)[x] & 0xffffff;
}

/* The After page box as bpc_draw places it, in logical pixels. */
static GdkRectangle after_box(void) {
    BpPageKey want = bpv_wanted_page();
    return (GdkRectangle){2 * BPV_PADDING + want.width, bpc_padding_y() + BPC_LABEL, want.width, want.height};
}

/* Comparing the original with itself draws the same labels and Before page, but no error. So ink that
 * is missing from that drawing belongs to the error. */
static void check_error_ink(const char *size) {
    GdkRectangle box = after_box();
    int scale = gtk_widget_get_scale_factor(view.preview), within = 0, outside = 0;
    cairo_surface_t *shown = draw_preview();
    bpc.mode = BPC_SAME;
    cairo_surface_t *plain = draw_preview();
    bpc.mode = BPC_TARGET;
    uint32_t background = pixel(shown, 0, 0);
    for (int y = 0; y < cairo_image_surface_get_height(shown); y++) {
        for (int x = 0; x < cairo_image_surface_get_width(shown); x++) {
            uint32_t ink = pixel(shown, x, y);
            if (ink == background) continue;
            if (inside((GdkRectangle){x / scale, y / scale, 1, 1}, box, 0)) within++;
            else if (ink != pixel(plain, x, y)) outside++;
        }
    }
    cairo_surface_destroy(shown);
    cairo_surface_destroy(plain);
    gboolean visible = check(within > 0, "the comparison error is visible");
    if (!check(outside == 0, "the comparison error stays inside the After page box") || !visible)
        fprintf(stderr, "  %s: %d error pixels outside %dx%d at %d,%d, %d ink pixels inside\n", size, outside,
                box.width, box.height, box.x, box.y, within);
}

/* A comparison that cannot be opened must leave the original page usable. */
static void check_failed_compare(void) {
    static const char broken[] = "This is not a PDF file.";
    GtkAllocation full, small;
    bp_ui_compare(BPC_TARGET, (const uint8_t *)broken, sizeof broken - 1);
    check_layout(2, 0);
    stage = "failed comparison";
    check(bpc.mode == BPC_TARGET && !bpc.doc && !bpc.page, "no After page is held");
    check(bpc.error && *bpc.error, "the reason is kept");
    check(view.doc && !view.error, "the original document stays open");
    check_error_ink("current size");
    /* No events run before the size is restored, so the window never shows the smallest preview. */
    gtk_widget_get_allocation(view.preview, &full);
    small = full;
    small.height = SHORT_PREVIEW_MIN;
    gtk_widget_size_allocate(view.preview, &small);
    if (check(gtk_widget_get_allocated_height(view.preview) == SHORT_PREVIEW_MIN, "the preview takes its smallest height"))
        check_error_ink("smallest height");
    gtk_widget_size_allocate(view.preview, &full);
    bp_ui_compare(BPC_OFF, NULL, 0);
    settle();
    check(bpc.mode == BPC_OFF && !bpc.error, "closing the comparison clears the error");
    check_preview();
}

/* Shows and hides the real photo warning beside a long refusal. The window must keep its size each time,
 * because GTK does not shrink a window that a wider row has stretched. */
static void check_photo_notice(void) {
    int width = 0, height = 0, now_width = 0, now_height = 0;
    stage = "size refusal";
    check(!gtk_widget_get_visible(ui.notice), "the photo warning starts hidden");
    check(strcmp(gtk_label_get_text(GTK_LABEL(ui.notice)), PHOTO_LOSSY_NOTICE) == 0, "the photo warning has its text");
    check_message("Nothing was saved. The copy is 123,456,789 B. The limit is 100,000,000 B.", 2, PAGES - 1);
    gtk_window_get_size(GTK_WINDOW(ui.window), &width, &height);
    for (int i = 0; i < 2 * TOGGLES; i++) {
        gboolean shown = i % 2 == 0;
        stage = shown ? "photo warning shown" : "photo warning hidden";
        gtk_widget_set_visible(ui.notice, shown);
        settle();
        check(gtk_widget_get_mapped(ui.notice) == shown, "the photo warning follows its setting");
        if (shown)
            check_text(ui.notice, measured_lines(ui.notice, "the photo warning has room"),
                       "the photo warning is not clipped");
        check_fit(measured_lines(ui.status, "the status text has room"));
        gtk_window_get_size(GTK_WINDOW(ui.window), &now_width, &now_height);
        if (!check(now_width == width && now_height == height, "the window keeps its size"))
            fprintf(stderr, "  change %d: %dx%d became %dx%d\n", i + 1, width, height, now_width, now_height);
    }
}

static void check_dialog_tree(GtkWidget *widget, gpointer data) {
    GtkWidget *dialog = data;
    const char *type = G_OBJECT_TYPE_NAME(widget);
    GdkRectangle box = own_box(widget);
    if (!gtk_widget_get_mapped(widget)) return;
    if (check(gtk_widget_translate_coordinates(widget, dialog, 0, 0, &box.x, &box.y), type))
        check_inside(box, own_box(dialog), 0, type);
    if (GTK_IS_LABEL(widget)) measured_lines(widget, gtk_label_get_text(GTK_LABEL(widget)));
    if (GTK_IS_BUTTON(widget) || GTK_IS_ENTRY(widget)) check(box.height >= BP_HIT, "a dialog control keeps its height");
    if (GTK_IS_CONTAINER(widget)) gtk_container_foreach(GTK_CONTAINER(widget), check_dialog_tree, dialog);
}

static void check_crop_dialog(void) {
    enum { TITLE_BAR = 26 }; /* A window manager adds this above the dialog. */
    GdkRectangle area = style_work_area(ui.window);
    int width = 0, height = 0;
    stage = "crop dialog";
    for (int i = 0; i < CMD_BUTTONS; i++)
        if (strcmp(commands[i].label, "Crop") == 0) gtk_button_clicked(GTK_BUTTON(ui.buttons[i]));
    settle();
    if (!check(ui.photo && gtk_widget_get_mapped(ui.photo), "the Crop button opens the dialog")) return;
    gtk_window_get_size(GTK_WINDOW(ui.photo), &width, &height);
    if (!check(width <= area.width && height + TITLE_BAR <= area.height, "the dialog fits the work area"))
        fprintf(stderr, "  the dialog is %dx%d\n", width, height);
    gtk_container_foreach(GTK_CONTAINER(ui.photo), check_dialog_tree, ui.photo);
    close_dialog();
    settle();
}

/* Without this, a run whose text scale was ignored would pass as a large text run. */
static void check_text_scale(void) {
    const char *scale = g_getenv("GDK_DPI_SCALE");
    double dpi = gdk_screen_get_resolution(gtk_widget_get_screen(ui.window));
    if (!scale || g_ascii_strtod(scale, NULL) <= 1) return;
    if (!check(dpi > BASE_DPI, "GDK_DPI_SCALE enlarges the text")) fprintf(stderr, "  the text uses %.1f DPI\n", dpi);
}

#include "linux_warning.h"

int main(int argc, char **argv) {
    if (argc != 3) {
        fprintf(stderr, "usage: linux_bounds LOGICAL_WIDTH LOGICAL_HEIGHT\n");
        return 2;
    }
    if (!check(bp_ui_open() == 1, "the workspace opens")) return 1;
    guint limit = g_timeout_add_seconds(LIMIT_SECONDS, expired, NULL);
    GdkRectangle area = style_work_area(ui.window);
    if (!check(area.width == atoi(argv[1]) && area.height == atoi(argv[2]), "the display has the expected size")) {
        fprintf(stderr, "  the work area is %dx%d\n", area.width, area.height);
        return 1;
    }
    check_text_scale();
    load_pages();
    check_layout(1, 0);
    check_stale_thumb();
    check_layout(2, PAGES - 1);
    bp_ui_compare(BPC_SAME, NULL, 0);
    check_layout(2, 0);
    stage = "three line status";
    check_message("Limit exceeded.\nBest 123,456,789 B, limit 100,000,000 B.\nLower photo DPI or raise the limit.",
                  3, PAGES - 1);
    check_import_errors();
    check_failed_compare();
    check_photo_notice();
    check_single_warning();
    check_crop_dialog();
    g_source_remove(limit);
    bp_ui_close();
    printf("linux_bounds: %dx%d: %d checks, %d failed\n", area.width, area.height, checks, failures);
    return failures ? 1 : 0;
}
