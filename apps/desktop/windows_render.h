#ifndef BP_WINDOWS_RENDER_H
#define BP_WINDOWS_RENDER_H

#include <stddef.h>
#include <stdint.h>
#include <windows.h>

/*
 * PDF page rendering through the pdfium.dll beside the executable.
 * Calls are serialized internally. Page indexes start at zero.
 * The PDF bytes only need to stay valid until each call returns.
 */

#define BP_IMAGE_JPEG 1u
#define BP_IMAGE_PNG 2u
#define BP_MAX_PIXELS 40000000

/*
 * Renders a page on white, fitted to the box without changing its aspect and
 * limited to 40 megapixels. Returns NULL on failure.
 * The caller owns the bitmap and releases it with DeleteObject.
 */
HBITMAP bp_render_page(const uint8_t *pdf, size_t length, uint64_t index,
                       int max_width, int max_height);

/*
 * Renders one part of a page on white. The whole page would be width by height pixels,
 * and part is a rectangle inside it of at most 40 megapixels. Returns NULL on failure.
 * The caller owns the bitmap and releases it with DeleteObject.
 *
 * The page stays open, because decoding a scan again takes most of the time. PDFium keeps
 * the decoded images, so a page that holds more than 128 MB is closed again. Two documents
 * can have a page open each. The PDF bytes must stay valid until bp_render_forget or
 * bp_render_cleanup.
 */
HBITMAP bp_render_part(const uint8_t *pdf, size_t length, uint64_t index,
                       int width, int height, const RECT *part);

/* Closes the page that bp_render_part keeps open for these bytes, if any. */
void bp_render_forget(const uint8_t *pdf);

/* Reads the size of a page in points without drawing it. Returns 0 on failure. */
int bp_page_size(const uint8_t *pdf, size_t length, uint64_t index,
                 double *width, double *height);

/*
 * Encodes a page at two pixels per point and returns the encoded byte count.
 * Returns 0 on failure, including pages that would exceed 40 megapixels.
 * Any earlier pending image is released first, even when the call fails.
 */
uint64_t bp_image_start(const uint8_t *pdf, size_t length, uint64_t index,
                        uint64_t format);

/*
 * Copies the pending image if size equals the count from bp_image_start.
 * Otherwise dest is left untouched. The pending image is always released.
 */
void bp_image_copy(uint8_t *dest, size_t size);

/*
 * Returns 1 if the pdfium.dll beside the executable can be used, else 0.
 * It stays loaded until bp_render_cleanup.
 */
int bp_render_ready(void);

/*
 * Releases the pending image and unloads PDFium. Call once at shutdown, never
 * from DllMain. A later render call loads PDFium again.
 */
void bp_render_cleanup(void);

#endif
