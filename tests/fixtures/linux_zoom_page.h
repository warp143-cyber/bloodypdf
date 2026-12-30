/* Test pages for linux_zoom.c, and a camera that reads their size and position from the drawn window.
 * Every cell of a page has its own color, so any visible part tells which part of the page it is. This needs no
 * names from the zoom code. Included once. */
#ifndef BP_LINUX_ZOOM_PAGE_H
#define BP_LINUX_ZOOM_PAGE_H

#include <gtk/gtk.h>
#include <stdlib.h>
#include <string.h>

enum { CELLS = 99, SIDE = 120, MARK = 40 }; /* Red is the column, plus SIDE in After. Green is the row, blue the page. */
enum { LETTER, SECOND, A3, TURNED, TINY, HUGE_PAGE, STRIPES, LONG, TALL, FLAT, THIN, SAMPLES }; /* Striped from STRIPES on. */

typedef struct {
    double width, height; /* As shown, in points. */
    int turn;             /* The /Rotate entry. Such a page also has a crop box away from the origin. */
} Sample;

static const Sample samples[SAMPLES] = {
    [LETTER] = {612, 792, 0}, [SECOND] = {612, 792, 0}, [A3] = {842, 1191, 0}, [TURNED] = {792, 612, 90},
    [TINY] = {30, 30, 0}, [HUGE_PAGE] = {6000, 8000, 0}, [STRIPES] = {612, 792, 0},
    [LONG] = {14400, 36, 0}, [TALL] = {36, 14400, 0}, [FLAT] = {4000, 1, 0}, [THIN] = {1, 4000, 0}};

static double cell_size(const Sample *page) { return MAX(page->width, page->height) / CELLS; }

/* Each cell reaches over its later neighbors, which are painted on top, so smoothed edges never show white paper. */
static void draw_cells(GString *out, const Sample *page, int number, int side) {
    const double up = 0.05; /* Cairo rounds a color down after it multiplies it by 256 / 255. */
    double cell = cell_size(page);
    for (int row = 0; row * cell < page->height - 0.01; row++)
        for (int column = 0; column * cell < page->width - 0.01; column++)
            g_string_append_printf(out, "%.5f %.5f %.5f rg %.3f %.3f %.3f %.3f re f\n", (column + side + up) / 255,
                                   (row + up) / 255, (MARK * (number + 1) + up) / 255, column * cell, row * cell,
                                   cell * 2, cell * 2);
}

static void draw_stripes(GString *out, const Sample *page) {
    for (int x = 0; x < page->width; x += 72) g_string_append_printf(out, "0 g %d 0 36 %.0f re f\n", x, page->height);
}

/* Draws from the top left of the shown page. PDF space has its y axis pointing up. */
static char *page_content(int number, int side, double shift) {
    const Sample *page = &samples[number];
    GString *out = g_string_new(NULL);
    if (page->turn) g_string_append_printf(out, "0 1 1 0 %.0f %.0f cm\n", shift, shift);
    else g_string_append_printf(out, "1 0 0 -1 0 %.0f cm\n", page->height);
    if (number >= STRIPES) draw_stripes(out, page);
    else draw_cells(out, page, number, side);
    return g_string_free(out, FALSE);
}

/* Builds a PDF of the listed sample pages. */
static GString *sample_pdf(const int *numbers, int count, int side) {
    GString *pdf = g_string_new("%PDF-1.4\n");
    GArray *offsets = g_array_new(FALSE, FALSE, sizeof(gsize));
    g_array_append_val(offsets, pdf->len);
    g_string_append(pdf, "1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n");
    g_array_append_val(offsets, pdf->len);
    g_string_append_printf(pdf, "2 0 obj\n<< /Type /Pages /Count %d /Kids [", count);
    for (int i = 0; i < count; i++) g_string_append_printf(pdf, " %d 0 R", 3 + 2 * i);
    g_string_append(pdf, " ] >>\nendobj\n");
    for (int i = 0; i < count; i++) {
        const Sample *page = &samples[numbers[i]];
        double shift = page->turn ? 50 : 0;
        double width = page->turn ? page->height : page->width, height = page->turn ? page->width : page->height;
        char *content = page_content(numbers[i], side, shift);
        g_array_append_val(offsets, pdf->len);
        g_string_append_printf(pdf, "%d 0 obj\n<< /Type /Page /Parent 2 0 R /Resources << >> /Contents %d 0 R /Rotate %d "
                                    "/MediaBox [0 0 %.0f %.0f] /CropBox [%.0f %.0f %.0f %.0f] >>\nendobj\n",
                               3 + 2 * i, 4 + 2 * i, page->turn, width + 2 * shift, height + 2 * shift, shift, shift,
                               width + shift, height + shift);
        g_array_append_val(offsets, pdf->len);
        g_string_append_printf(pdf, "%d 0 obj\n<< /Length %zu >>\nstream\n%s\nendstream\nendobj\n", 4 + 2 * i,
                               strlen(content), content);
        g_free(content);
    }
    gsize start = pdf->len;
    g_string_append_printf(pdf, "xref\n0 %u\n0000000000 65535 f \n", offsets->len + 1);
    for (guint i = 0; i < offsets->len; i++)
        g_string_append_printf(pdf, "%010zu 00000 n \n", g_array_index(offsets, gsize, i));
    g_string_append_printf(pdf, "trailer\n<< /Size %u /Root 1 0 R >>\nstartxref\n%zu\n%%%%EOF\n", offsets->len + 1, start);
    g_array_free(offsets, TRUE);
    return pdf;
}

/* A page as seen in the window. Lengths are logical pixels from the top left of the window. */
typedef struct {
    gboolean found;
    double scale, scale_y;           /* Pixels per point, measured in each direction. */
    double x, y;                     /* Top left of the whole page, even when that is out of view. */
    double left, top, right, bottom; /* The part in view. */
    double error, error_y;           /* Share by which a scale can be wrong. A border is found to about a pixel. */
    double border, border_y;         /* Where one border between two cells lies in the window. */
    double point, point_y;           /* Where that border lies on the page, in points. */
} Seen;

typedef struct {
    cairo_surface_t *surface;
    const unsigned char *data;
    int width, height, stride, scale;
} Picture;

static Picture take_picture(GtkWidget *window) {
    Picture shot = {.scale = gtk_widget_get_scale_factor(window)};
    shot.width = gtk_widget_get_allocated_width(window) * shot.scale;
    shot.height = gtk_widget_get_allocated_height(window) * shot.scale;
    shot.surface = cairo_image_surface_create(CAIRO_FORMAT_RGB24, shot.width, shot.height);
    cairo_surface_set_device_scale(shot.surface, shot.scale, shot.scale);
    cairo_t *cr = cairo_create(shot.surface);
    gtk_widget_draw(window, cr);
    cairo_destroy(cr);
    cairo_surface_flush(shot.surface);
    shot.data = cairo_image_surface_get_data(shot.surface);
    shot.stride = cairo_image_surface_get_stride(shot.surface);
    return shot;
}

static guint32 pixel_at(const Picture *shot, int x, int y) {
    guint32 color;
    memcpy(&color, shot->data + (gsize)y * (gsize)shot->stride + (gsize)x * 4, sizeof color);
    return color & 0xffffff;
}

/* Returns the column or row of a sample page pixel, or -1 for anything else. Smoothing can round a color by one or two. */
static int cell_at(const Picture *shot, int x, int y, int number, int side, gboolean want_row) {
    guint32 color = pixel_at(shot, x, y);
    int red = (int)(color >> 16) - side, green = (int)(color >> 8 & 255), blue = (int)(color & 255);
    if (abs(blue - MARK * (number + 1)) > 3 || red < -1 || red > CELLS || green > CELLS) return -1;
    return want_row ? green : MAX(0, red);
}

typedef struct {
    int from, to;                       /* Pixels of the run, the end excluded. */
    int first_at, first_cell, at, cell; /* First and last border between two cells. */
} Run;

/* Follows the cells from one pixel to the right or down. A small cell can fall between two pixels. Borders are only
 * noted before the given pixel, because the smoothed edge of the page can look like one. */
static Run follow(const Picture *shot, int x, int y, gboolean down, int limit, int borders, int number, int side) {
    enum { JUMP = 3 };
    const Sample *page = &samples[number];
    int start = down ? y : x, previous = -1, last = (int)((down ? page->height : page->width) / cell_size(page) - 0.01);
    Run run = {start, start, -1, 0, -1, 0};
    for (int i = start; i < limit; i++) {
        int cell = down ? cell_at(shot, x, i, number, side, TRUE) : cell_at(shot, i, y, number, side, FALSE);
        if (cell < 0 || (previous >= 0 && (cell < previous - 1 || cell > previous + JUMP))) break;
        cell = MIN(cell, last);     /* The edge of the page mixes with the paper. */
        cell = MAX(cell, previous); /* Rounded down on a smoothed border. */
        if (previous >= 0 && cell != previous && i > start + 1 && i < borders) {
            if (run.first_at < 0) run.first_at = i, run.first_cell = cell;
            run.at = i, run.cell = cell;
        }
        previous = cell;
        run.to = i + 1;
    }
    return run;
}

static gboolean measure_run(const Run *run, double cell, int scale, double *ratio, double *origin) {
    if (run->first_at < 0 || run->cell == run->first_cell) return FALSE;
    *ratio = (double)(run->at - run->first_at) / (run->cell - run->first_cell) / cell / scale;
    *origin = (double)run->first_at / scale - run->first_cell * cell * *ratio;
    return TRUE;
}

/* Returns the next line that does not lie on a smoothed border. Colors along such a border are mixed and rounded, so
 * the borders across it can be missed. Returns the row for down, else the column. */
static int inside_cell(const Picture *shot, int x, int y, gboolean down, int number, int side) {
    for (int i = 0; i < 4; i++) {
        int column = down ? x : x + i, line = down ? y + i : y, across = !down, along = down;
        if (column < 1 || line < 1 || column + 1 >= shot->width || line + 1 >= shot->height) break;
        int cell = cell_at(shot, column, line, number, side, down);
        if (cell >= 0 && cell == cell_at(shot, column - across, line - along, number, side, down) &&
            cell == cell_at(shot, column + across, line + along, number, side, down)) return down ? line : column;
    }
    return down ? y : x;
}

/* Finds a sample page inside a box of the window, given in logical pixels. */
static Seen find_page(const Picture *shot, GdkRectangle box, int number, int side) {
    Seen seen = {0};
    Run best = {0};
    int row = -1, scale = shot->scale;
    int right = MIN(shot->width, (box.x + box.width) * scale), bottom = MIN(shot->height, (box.y + box.height) * scale);
    for (int y = MAX(0, box.y * scale); y < bottom; y += 2)
        for (int x = MAX(0, box.x * scale); x < right;) {
            Run run = follow(shot, x, y, FALSE, right, 0, number, side);
            if (run.to - run.from > best.to - best.from) best = run, row = y;
            x = MAX(run.to, x + 1);
        }
    if (row < 0) return seen;
    int middle = inside_cell(shot, (best.from + best.to) / 2, row, FALSE, number, side), top = row;
    row = inside_cell(shot, middle, row, TRUE, number, side);
    while (top > box.y * scale && cell_at(shot, middle, top - 1, number, side, TRUE) >= 0) top--;
    Run down = follow(shot, middle, top, TRUE, bottom, 0, number, side);
    best = follow(shot, best.from, row, FALSE, right, best.to - 2, number, side);
    down = follow(shot, middle, top, TRUE, bottom, down.to - 2, number, side);
    double cell = cell_size(&samples[number]);
    seen.found = measure_run(&best, cell, scale, &seen.scale, &seen.x) &&
                 measure_run(&down, cell, scale, &seen.scale_y, &seen.y);
    seen.error = 1.5 / MAX(1, best.at - best.first_at);
    seen.error_y = 1.5 / MAX(1, down.at - down.first_at);
    seen.border = (double)best.at / scale;
    seen.border_y = (double)down.at / scale;
    seen.point = best.cell * cell;
    seen.point_y = down.cell * cell;
    seen.left = (double)best.from / scale;
    seen.right = (double)best.to / scale;
    seen.top = (double)down.from / scale;
    seen.bottom = (double)down.to / scale;
    return seen;
}

/* Counts the black pixels in a box. Only the stripes of a page are black. */
static int black_pixels(const Picture *shot, GdkRectangle box) {
    int count = 0;
    for (int y = box.y * shot->scale; y < (box.y + box.height) * shot->scale; y++)
        for (int x = box.x * shot->scale; x < (box.x + box.width) * shot->scale; x++)
            if (pixel_at(shot, x, y) == 0) count++;
    return count;
}

/* Length of the first cell of the page at the top left of the box, in logical pixels, or 0 when it is out of view.
 * Unlike find_page, this needs only one cell in view. */
static double first_cell(const Picture *shot, GdkRectangle box, gboolean down, int number, int side) {
    enum { INSIDE = 10 };
    int scale = shot->scale, x = box.x * scale, y = box.y * scale, count = 0;
    int *at = down ? &y : &x, limit = down ? y + box.height * scale : x + box.width * scale;
    if (down) x += INSIDE * scale;
    else y += INSIDE * scale;
    for (int i = 0; i < INSIDE * scale && cell_at(shot, x, y, number, side, down) < 0; i++) ++*at;
    for (; *at < limit && cell_at(shot, x, y, number, side, down) == 0; ++*at) count++;
    return (double)count / scale;
}

/* Counts the pixels in a box that do not show the page. */
static int blank_pixels(const Picture *shot, GdkRectangle box, int number, int side) {
    int count = 0;
    for (int y = box.y * shot->scale; y < (box.y + box.height) * shot->scale; y++)
        for (int x = box.x * shot->scale; x < (box.x + box.width) * shot->scale; x++)
            if (cell_at(shot, x, y, number, side, FALSE) < 0) count++;
    return count;
}

/* Counts the pixels in a box that differ between two pictures of the same size. */
static int different_pixels(const Picture *a, const Picture *b, GdkRectangle box) {
    int count = 0;
    for (int y = box.y * a->scale; y < (box.y + box.height) * a->scale; y++)
        for (int x = box.x * a->scale; x < (box.x + box.width) * a->scale; x++)
            if (pixel_at(a, x, y) != pixel_at(b, x, y)) count++;
    return count;
}

/* How far the page moved between two views. Both borders are measured, so little depends on the measured scale. */
static double moved_across(Seen from, Seen to) { return to.border - from.border - (to.point - from.point) * to.scale; }
static double moved_down(Seen from, Seen to) { return to.border_y - from.border_y - (to.point_y - from.point_y) * to.scale_y; }

/* Returns the widest smoothed border between the stripes in the middle of the box, in device pixels, or -1. */
static int widest_blur(const Picture *shot, GdkRectangle box) {
    int widest = -1, blur = 0, before = -1, y = (box.y + box.height / 2) * shot->scale;
    for (int x = box.x * shot->scale; x < (box.x + box.width) * shot->scale; x++) {
        int gray = (int)(pixel_at(shot, x, y) & 255), now = gray <= 8 ? 0 : gray >= 247 ? 1 : -1;
        if (now < 0) {
            blur++;
            continue;
        }
        if (before >= 0 && now != before) widest = MAX(widest, blur);
        before = now;
        blur = 0;
    }
    return widest;
}

#endif
