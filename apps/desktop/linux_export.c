/* Linux page image export: PDFium draws the page on white, then Cairo encodes PNG
 * or libjpeg encodes JPEG in memory. The GTK main thread owns the pending result. */

#include "linux_pdfium.h"

#include <limits.h>
#include <math.h>
#include <setjmp.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h> /* jpeglib.h needs FILE and size_t declared first. */
#include <stdlib.h>
#include <string.h>

#include <jpeglib.h>

#define BP_IMAGE_JPEG 1
#define BP_IMAGE_PNG 2
#define BP_PIXELS_PER_POINT 2.0
#define BP_JPEG_QUALITY 92
#define BP_PNG_FIRST_CAPACITY 65536

uint64_t bp_image_start(const uint8_t *pdf, size_t length, uint64_t index, uint64_t format);
void bp_image_copy(uint8_t *dest, size_t size);

/* Allocated with malloc, as jpeg_mem_dest requires. */
static unsigned char *pending_bytes;
static size_t pending_size;

static void clear_pending(void) {
    free(pending_bytes);
    pending_bytes = NULL;
    pending_size = 0;
}

/* Takes ownership of bytes and returns any unused capacity. */
static void set_pending(unsigned char *bytes, size_t size) {
    unsigned char *trimmed = realloc(bytes, size);
    pending_bytes = trimmed != NULL ? trimmed : bytes;
    pending_size = size;
}

static cairo_surface_t *render_page(BpPdf *doc, int index) {
    double width, height;
    if (!bp_pdf_size(doc, index, &width, &height)) return NULL;
    double columns = floor(width * BP_PIXELS_PER_POINT + 0.5);
    double rows = floor(height * BP_PIXELS_PER_POINT + 0.5);
    if (columns < 1 || rows < 1 || columns * rows > BP_PDF_MAX_PIXELS) return NULL;
    int w = (int)columns, h = (int)rows;
    return bp_pdf_render(doc, index, 0, 0, w, h, w, h);
}

typedef struct {
    unsigned char *bytes;
    size_t size;
    size_t capacity;
} PngOutput;

static cairo_status_t append_png(void *closure, const unsigned char *data, unsigned int length) {
    PngOutput *output = closure;
    if (length > output->capacity - output->size) {
        if (length > SIZE_MAX / 2 - output->size) {
            return CAIRO_STATUS_NO_MEMORY;
        }
        size_t needed = output->size + length;
        size_t capacity = output->capacity > 0 ? output->capacity : BP_PNG_FIRST_CAPACITY;
        while (capacity < needed) {
            capacity *= 2;
        }
        unsigned char *grown = realloc(output->bytes, capacity);
        if (grown == NULL) {
            return CAIRO_STATUS_NO_MEMORY;
        }
        output->bytes = grown;
        output->capacity = capacity;
    }
    if (length > 0) {
        memcpy(output->bytes + output->size, data, length);
        output->size += length;
    }
    return CAIRO_STATUS_SUCCESS;
}

static gboolean encode_png(cairo_surface_t *surface) {
    PngOutput output = {NULL, 0, 0};
    cairo_status_t status = cairo_surface_write_to_png_stream(surface, append_png, &output);
    if (status != CAIRO_STATUS_SUCCESS || output.size == 0) {
        free(output.bytes);
        return FALSE;
    }
    set_pending(output.bytes, output.size);
    return TRUE;
}

/* Lives in the caller of the setjmp frame, so its fields stay valid after longjmp. */
typedef struct {
    struct jpeg_error_mgr errors; /* First member: fail_jpeg casts back from it. */
    jmp_buf recover;
    struct jpeg_compress_struct compress;
    unsigned char *output;
    unsigned long size;
    JSAMPLE *row;
} JpegJob;

/* The libjpeg default exits the process. */
static void fail_jpeg(j_common_ptr common) {
    JpegJob *job = (JpegJob *)common->err;
    longjmp(job->recover, 1);
}

/* The libjpeg default prints to standard error. */
static void ignore_jpeg_message(j_common_ptr common) {
    (void)common;
}

/* Cairo stores each RGB24 pixel as a native-endian 0x00RRGGBB word. */
static void convert_row(const unsigned char *source, JSAMPLE *row, size_t columns) {
    for (size_t column = 0; column < columns; column++) {
        uint32_t pixel;
        memcpy(&pixel, source + column * sizeof pixel, sizeof pixel);
        row[column * 3] = (JSAMPLE)((pixel >> 16) & 0xff);
        row[column * 3 + 1] = (JSAMPLE)((pixel >> 8) & 0xff);
        row[column * 3 + 2] = (JSAMPLE)(pixel & 0xff);
    }
}

static gboolean compress_jpeg(JpegJob *job, cairo_surface_t *surface) {
    struct jpeg_compress_struct *compress = &job->compress;
    compress->err = jpeg_std_error(&job->errors);
    job->errors.error_exit = fail_jpeg;
    job->errors.output_message = ignore_jpeg_message;
    if (setjmp(job->recover) != 0) {
        jpeg_destroy_compress(&job->compress);
        return FALSE;
    }

    jpeg_create_compress(compress);
    jpeg_mem_dest(compress, &job->output, &job->size);
    compress->image_width = (JDIMENSION)cairo_image_surface_get_width(surface);
    compress->image_height = (JDIMENSION)cairo_image_surface_get_height(surface);
    compress->input_components = 3;
    compress->in_color_space = JCS_RGB;
    jpeg_set_defaults(compress);
    jpeg_set_quality(compress, BP_JPEG_QUALITY, TRUE);
    jpeg_start_compress(compress, TRUE);

    const unsigned char *pixels = cairo_image_surface_get_data(surface);
    size_t stride = (size_t)cairo_image_surface_get_stride(surface);
    while (compress->next_scanline < compress->image_height) {
        convert_row(pixels + compress->next_scanline * stride, job->row, compress->image_width);
        jpeg_write_scanlines(compress, &job->row, 1);
    }
    jpeg_finish_compress(compress);
    jpeg_destroy_compress(compress);
    return TRUE;
}

static gboolean encode_jpeg(cairo_surface_t *surface) {
    size_t columns = (size_t)cairo_image_surface_get_width(surface);
    size_t rows = (size_t)cairo_image_surface_get_height(surface);
    /* Worst case for the default 4:2:0 sampling: three bytes per pixel, padded to whole
     * 16 pixel blocks, plus headers. If jpeg_mem_dest had to grow its buffer, a later
     * error would leak the grown copy. */
    size_t capacity = ((columns + 15) / 16 * 16) * ((rows + 15) / 16 * 16) * 3 + 2048;
    unsigned char *buffer = malloc(capacity);
    JpegJob job;
    memset(&job, 0, sizeof job);
    job.output = buffer;
    job.size = (unsigned long)capacity;
    job.row = malloc(columns * 3);

    gboolean saved = buffer != NULL && job.row != NULL && compress_jpeg(&job, surface);
    free(job.row);
    if (!saved || job.output != buffer) {
        free(buffer);
    }
    if (saved) {
        set_pending(job.output, (size_t)job.size);
    }
    return saved;
}

static gboolean encode_surface(cairo_surface_t *surface, uint64_t format) {
    return format == BP_IMAGE_JPEG ? encode_jpeg(surface) : encode_png(surface);
}

/* Encodes the page at a zero based index. Returns the byte count, or 0 on failure. */
uint64_t bp_image_start(const uint8_t *pdf, size_t length, uint64_t index, uint64_t format) {
    clear_pending();
    if (pdf == NULL || length == 0 || index > INT_MAX || (format != BP_IMAGE_JPEG && format != BP_IMAGE_PNG)) {
        return 0;
    }
    BpPdf *doc = bp_pdf_open(pdf, length, NULL);
    if (!doc) return 0;
    cairo_surface_t *surface = render_page(doc, (int)index);
    bp_pdf_close(doc);
    if (surface == NULL) {
        return 0;
    }
    if (!encode_surface(surface, format)) {
        clear_pending();
    }
    cairo_surface_destroy(surface);
    return (uint64_t)pending_size;
}

/* Copies only into a buffer of the exact size. Always releases the pending result. */
void bp_image_copy(uint8_t *dest, size_t size) {
    if (dest != NULL && pending_bytes != NULL && size == pending_size) {
        memcpy(dest, pending_bytes, size);
    }
    clear_pending();
}
