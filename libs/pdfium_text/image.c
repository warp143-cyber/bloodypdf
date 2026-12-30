#include "objects.h"
#include "runtime.h"

#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

enum {
    IMAGE_OK = 0,
    IMAGE_NO_RUNTIME = -1,
    IMAGE_BAD_DOCUMENT = -2,
    IMAGE_LIMIT = -3,
    IMAGE_FAILED = -4,
    IMAGE_MISSING = -5,
    IMAGE_BAD_PAGE = -6
};

enum {
    /* A file of up to 128 MiB plus the update that marks hidden layers. */
    MAX_INPUT_BYTES = 192 * 1024 * 1024,
    MAX_PAGES = 10000,
    MAX_IMAGES = 100000,
    MAX_PIXELS = 40000000,
    MAX_MILLIPOINTS = 100000000,
    RGBA_BYTES = 4
};

/* FPDFBitmap_GetFormat values. Any other format is rejected. */
enum { FORMAT_GRAY = 1, FORMAT_BGR = 2, FORMAT_BGRX = 3, FORMAT_BGRA = 4 };

typedef struct {
    int page;    /* One-based. */
    int ordinal; /* One-based among the visible images of the page. */
    uint8_t *out;
    size_t cap; /* Zero to query the size only. */
} Request;

typedef struct {
    unsigned int width;
    unsigned int height;
} Size;

/* Rounds as bp_read_facts does, so both see the same images on a page. */
static int to_millipoints(double points, int *out)
{
    if (!isfinite(points) || points < 0.0)
        return IMAGE_FAILED;
    double scaled = points * 1000.0 + 0.5;
    if (scaled >= (double)MAX_MILLIPOINTS + 1.0)
        return IMAGE_LIMIT;
    *out = (int)scaled;
    return *out > 0 ? IMAGE_OK : IMAGE_FAILED;
}

/* The page keeps ownership of the image object. */
static int find_image(BpApi *api, void *page, int ordinal, void **image)
{
    int width, height;
    int status = to_millipoints(api->FPDF_GetPageWidthF(page), &width);

    if (status == IMAGE_OK)
        status = to_millipoints(api->FPDF_GetPageHeightF(page), &height);
    if (status != IMAGE_OK)
        return status;

    *image = NULL;
    int count = bp_objects(api, page, width, height, NULL, image, ordinal);
    if (count < 0)
        return count == IMAGE_LIMIT ? IMAGE_LIMIT : IMAGE_FAILED;
    if (ordinal > count)
        return IMAGE_MISSING;
    return *image ? IMAGE_OK : IMAGE_FAILED;
}

/* Reads the declared size without decoding and bounds the pixel count. */
static int read_size(const BpApi *api, void *image, Size *size)
{
    if (!api->FPDFImageObj_GetImagePixelSize(image, &size->width,
                                             &size->height))
        return IMAGE_FAILED;
    if (size->width == 0 || size->height == 0)
        return IMAGE_FAILED;
    if (size->width > MAX_PIXELS / size->height)
        return IMAGE_LIMIT;
    return IMAGE_OK;
}

static size_t bytes_per_pixel(int format)
{
    switch (format) {
    case FORMAT_GRAY:
        return 1;
    case FORMAT_BGR:
        return 3;
    case FORMAT_BGRX:
    case FORMAT_BGRA:
        return 4;
    default:
        return 0;
    }
}

static void convert_row(const uint8_t *in, uint8_t *out, size_t width,
                        int format, size_t step)
{
    for (size_t x = 0; x < width; x++, in += step, out += RGBA_BYTES) {
        if (format == FORMAT_GRAY) {
            out[0] = out[1] = out[2] = in[0];
        } else {
            out[0] = in[2];
            out[1] = in[1];
            out[2] = in[0];
        }
        /* The fourth byte of BGRx is undefined, so only BGRA carries alpha. */
        out[3] = format == FORMAT_BGRA ? in[3] : 0xFF;
    }
}

/* Writes nothing to out unless the whole bitmap can be converted. */
static int convert_bitmap(const BpApi *api, void *bitmap, const Size *size,
                          uint8_t *out)
{
    int width = api->FPDFBitmap_GetWidth(bitmap);
    int height = api->FPDFBitmap_GetHeight(bitmap);
    int stride = api->FPDFBitmap_GetStride(bitmap);
    int format = api->FPDFBitmap_GetFormat(bitmap);
    size_t step = bytes_per_pixel(format);

    /* The output was sized from the declared size, so both must agree. */
    if (width <= 0 || height <= 0 || (unsigned int)width != size->width ||
        (unsigned int)height != size->height)
        return IMAGE_FAILED;
    if (step == 0 || stride <= 0 || (size_t)stride < (size_t)width * step)
        return IMAGE_FAILED;

    const uint8_t *pixels = api->FPDFBitmap_GetBuffer(bitmap);
    if (!pixels)
        return IMAGE_FAILED;

    size_t out_stride = (size_t)width * RGBA_BYTES;
    for (size_t y = 0; y < (size_t)height; y++)
        convert_row(pixels + y * (size_t)stride, out + y * out_stride,
                    (size_t)width, format, step);
    return IMAGE_OK;
}

/*
 * FPDFImageObj_GetBitmap decodes the embedded source and leaves out the page
 * transform, clip and separate transparency mask.
 */
static int read_pixels(const BpApi *api, void *image, const Size *size,
                       const Request *request)
{
    if (request->cap != (size_t)size->width * size->height * RGBA_BYTES)
        return IMAGE_FAILED;

    void *bitmap = api->FPDFImageObj_GetBitmap(image);
    if (!bitmap)
        return IMAGE_FAILED;
    int status = convert_bitmap(api, bitmap, size, request->out);
    api->FPDFBitmap_Destroy(bitmap);
    return status;
}

static int read_page_image(BpApi *api, void *page, const Request *request,
                           Size *size)
{
    void *image;
    int status = find_image(api, page, request->ordinal, &image);

    if (status == IMAGE_OK)
        status = read_size(api, image, size);
    if (status == IMAGE_OK && request->cap > 0)
        status = read_pixels(api, image, size, request);
    return status;
}

static int read_document_image(BpApi *api, void *document,
                               const Request *request, Size *size)
{
    int count = api->FPDF_GetPageCount(document);

    if (count < 1)
        return IMAGE_BAD_DOCUMENT;
    if (count > MAX_PAGES)
        return IMAGE_LIMIT;
    if (request->page > count)
        return IMAGE_BAD_PAGE;

    void *page = api->FPDF_LoadPage(document, request->page - 1);
    if (!page)
        return IMAGE_FAILED;
    int status = read_page_image(api, page, request, size);
    api->FPDF_ClosePage(page);
    return status;
}

/* The caller must hold the library lock. */
static int read_with_runtime(const uint8_t *data, size_t len,
                             const uint8_t *hidden, size_t hidden_len,
                             const Request *request, Size *size)
{
    BpApi api;

    memset(&api, 0, sizeof api);
    if (bp_open(&api) <= 0)
        return IMAGE_NO_RUNTIME;
    api.hidden = hidden;
    api.hidden_len = hidden_len;

    int status = IMAGE_BAD_DOCUMENT;
    api.FPDF_InitLibrary();
    void *document = api.FPDF_LoadMemDocument64(data, len, NULL);
    if (document) {
        status = read_document_image(&api, document, request, size);
        api.FPDF_CloseDocument(document);
    }
    api.FPDF_DestroyLibrary();
    bp_close(&api);
    return status;
}

/*
 * Reads the embedded pixels of a visible image as tightly packed RGBA8 rows
 * from top to bottom. They can include areas that the page crops or hides.
 *
 * Images on layers with the hidden name are not counted, as in bp_read_facts.
 *
 * page and ordinal are one-based. A cap of zero queries the size without
 * decoding. Any other cap must be exactly width * height * 4 bytes.
 *
 * Returns (width << 32) | height, or a negative status.
 */
int64_t bp_read_image(const uint8_t *data, size_t len, const uint8_t *hidden,
                      size_t hidden_len, uint64_t page, uint64_t ordinal,
                      uint8_t *out, size_t cap)
{
    if (!data || len == 0)
        return IMAGE_BAD_DOCUMENT;
    if (len > MAX_INPUT_BYTES)
        return IMAGE_LIMIT;
    if (page < 1 || page > MAX_PAGES)
        return IMAGE_BAD_PAGE;
    if (ordinal < 1 || ordinal > MAX_IMAGES)
        return IMAGE_MISSING;
    if (!out && cap > 0)
        return IMAGE_FAILED;
    if (hidden_len > BP_HIDDEN_NAME_MAX || (!hidden && hidden_len > 0))
        return IMAGE_FAILED;

    const Request request = {
        .page = (int)page,
        .ordinal = (int)ordinal,
        .out = out,
        .cap = cap,
    };
    Size size = {0};

    if (!bp_lock_library())
        return IMAGE_FAILED;
    int status = read_with_runtime(data, len, hidden, hidden_len, &request, &size);
    bp_unlock_library();

    if (status != IMAGE_OK)
        return status;
    return ((int64_t)size.width << 32) | (int64_t)size.height;
}
