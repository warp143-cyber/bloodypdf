#ifndef BP_LINUX_PDFIUM_H
#define BP_LINUX_PDFIUM_H

#include <cairo.h>
#include <glib.h>
#include <stddef.h>
#include <stdint.h>

/* Preview and image export both run on the GTK main thread. Page indexes start at zero. */
typedef struct BpPdf BpPdf;
#define BP_PDF_MAX_PIXELS 40000000

/* Copies the PDF. On failure, free the optional message with g_free. */
BpPdf *bp_pdf_open(const uint8_t *pdf, size_t length, char **message);
void bp_pdf_close(BpPdf *doc);
int bp_pdf_count(BpPdf *doc);
gboolean bp_pdf_size(BpPdf *doc, int index, double *width, double *height);

/* Returns an owned white-backed Cairo image of width x height device pixels.
 * The full page starts at (x,y) in this image. Only the image is allocated. */
cairo_surface_t *bp_pdf_render(BpPdf *doc, int index, int x, int y,
                               int page_width, int page_height, int width, int height);

#endif
