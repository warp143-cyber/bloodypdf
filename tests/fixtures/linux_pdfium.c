/* Exercise the adapter in a real executable so /proc/self/exe resolves normally. */
#include "linux_pdfium.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

uint64_t bp_image_start(const uint8_t *pdf, size_t length, uint64_t index, uint64_t format);
void bp_image_copy(uint8_t *dest, size_t size);

static unsigned rgb(cairo_surface_t *surface, int x, int y) {
    assert(surface);
    cairo_surface_flush(surface);
    uint8_t *row = cairo_image_surface_get_data(surface) + y * cairo_image_surface_get_stride(surface);
    return ((uint32_t *)row)[x] & 0xffffff;
}

int main(void) {
    char *data = NULL, *error = NULL;
    size_t len;
    assert(g_file_get_contents("sample.pdf", &data, &len, NULL));
    uint8_t *bytes = (uint8_t *)data;
    BpPdf *doc = bp_pdf_open(bytes, len, &error);
    if (!doc) {
        fprintf(stderr, "%s\n", error);
        g_free(error);
        g_free(data);
        return 1;
    }
    assert(!error && bp_pdf_count(doc) == 3);
    assert(!bp_pdf_open(bytes, 0, NULL));
    assert(!bp_pdf_open((const uint8_t *)"invalid", 7, NULL));
    assert(!bp_image_start(bytes, len, 2, 2)); /* Too many pixels. */
    assert(!bp_image_start(bytes, len, UINT64_MAX, 2));
    for (int format = 1; format <= 2; format++) {
        size_t n = bp_image_start(bytes, len, 0, format);
        assert(n > 0);
        char *copy = g_malloc(n);
        bp_image_copy((uint8_t *)copy, n);
        assert(g_file_set_contents(format == 1 ? "sample.jpg" : "sample.png", copy, n, NULL));
        g_free(copy);
    }
    /* Preview must own its input independently of the caller and image export. */
    memset(data, 0, len);
    g_free(data);
    double w, h;
    assert(bp_pdf_size(doc, 1, &w, &h) && w == 100 && h == 180);
    assert(!bp_pdf_size(doc, -1, &w, &h) && !bp_pdf_size(doc, 3, &w, &h));
    assert(!bp_pdf_render(doc, 0, 0, 0, 100, 100, 20000, 20000));
    cairo_surface_t *tile = bp_pdf_render(doc, 0, -200, -120, 400, 240, 40, 40);
    assert(rgb(tile, 10, 10) == 0x0000ff);
    cairo_surface_destroy(tile);
    tile = bp_pdf_render(doc, 0, 20, 30, 400, 240, 60, 70);
    assert(rgb(tile, 10, 10) == 0xffffff && rgb(tile, 30, 40) == 0xff0000);
    cairo_surface_destroy(tile);
    tile = bp_pdf_render(doc, 1, 0, 0, 100, 180, 100, 180);
    assert(rgb(tile, 80, 20) == 0xff0000 && rgb(tile, 20, 160) == 0x0000ff);
    cairo_surface_destroy(tile);
    bp_pdf_close(doc);
    return 0;
}
