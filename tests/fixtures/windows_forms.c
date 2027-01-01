/* Checks that AcroForm widget appearances reach bitmaps and exported images. */

#define COBJMACROS
#include "../../apps/desktop/windows_render.h"
#include <objbase.h>
#include <wincodec.h>

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PAGE_SIZE 100
#define OBJECT_COUNT 6

typedef struct {
    char data[2048];
    size_t length;
    size_t offsets[OBJECT_COUNT];
    int objects;
    int overflow;
} Pdf;

static void append(Pdf *pdf, const char *format, ...)
{
    size_t room = sizeof pdf->data - pdf->length;
    va_list args;
    va_start(args, format);
    int written = vsnprintf(pdf->data + pdf->length, room, format, args);
    va_end(args);
    if (written < 0 || (size_t)written >= room) {
        pdf->overflow = 1;
        return;
    }
    pdf->length += (size_t)written;
}

static void add_object(Pdf *pdf, const char *body)
{
    pdf->offsets[pdf->objects++] = pdf->length;
    append(pdf, "%d 0 obj\n%s\nendobj\n", pdf->objects, body);
}

static void add_stream(Pdf *pdf, const char *entries, const char *content)
{
    pdf->offsets[pdf->objects++] = pdf->length;
    append(pdf, "%d 0 obj\n<< %s /Length %u >>\nstream\n%s\nendstream\nendobj\n",
           pdf->objects, entries, (unsigned)strlen(content), content);
}

/* The two variants differ only in the gray level of the widget appearance. */
static int build_pdf(Pdf *pdf, int filled)
{
    memset(pdf, 0, sizeof *pdf);
    append(pdf, "%%PDF-1.7\n");
    add_object(pdf, "<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [5 0 R]"
                    " /DA (/Helv 0 Tf 0 g) /DR << /Font << /Helv << /Type /Font"
                    " /Subtype /Type1 /BaseFont /Helvetica >> >> >> >> >>");
    add_object(pdf, "<< /Type /Pages /Kids [3 0 R] /Count 1 >>");
    add_object(pdf, "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100]"
                    " /Resources << >> /Contents 4 0 R /Annots [5 0 R] >>");
    add_stream(pdf, "", "0 g 0 0 10 10 re f");
    add_object(pdf, "<< /Type /Annot /Subtype /Widget /FT /Tx /T (field) /F 4"
                    " /Rect [20 20 80 80] /P 3 0 R /AP << /N 6 0 R >> >>");
    add_stream(pdf, "/Type /XObject /Subtype /Form /BBox [0 0 60 60]"
                    " /Matrix [1 0 0 1 0 0] /Resources << >>",
               filled ? "0 g 0 0 60 60 re f" : "1 g 0 0 60 60 re f");

    unsigned xref = (unsigned)pdf->length;
    append(pdf, "xref\n0 %d\n0000000000 65535 f \n", pdf->objects + 1);
    for (int i = 0; i < pdf->objects; i++) {
        append(pdf, "%010u 00000 n \n", (unsigned)pdf->offsets[i]);
    }
    append(pdf, "trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%u\n%%%%EOF\n",
           pdf->objects + 1, xref);
    if (pdf->overflow) {
        fprintf(stderr, "PDF buffer is too small\n");
    }
    return !pdf->overflow;
}

static int expect_pixel(HDC dc, const char *label, int x, int y, int dark)
{
    COLORREF color = GetPixel(dc, x, y);
    if (color == CLR_INVALID) {
        fprintf(stderr, "%s pixel could not be read\n", label);
        return 0;
    }
    int level = (GetRValue(color) + GetGValue(color) + GetBValue(color)) / 3;
    if (dark ? level < 32 : level > 223) {
        return 1;
    }
    fprintf(stderr, "%s pixel should be %s but has level %d\n", label,
            dark ? "dark" : "light", level);
    return 0;
}

static int check_bitmap(const Pdf *pdf, int filled)
{
    HBITMAP bitmap = bp_render_page((const uint8_t *)pdf->data, pdf->length, 0,
                                    PAGE_SIZE, PAGE_SIZE);
    HDC dc = CreateCompatibleDC(NULL);
    HGDIOBJ previous = bitmap && dc ? SelectObject(dc, bitmap) : NULL;
    int ok = 0;
    if (previous == NULL) {
        fprintf(stderr, "page did not render to a selectable bitmap\n");
    } else {
        ok = expect_pixel(dc, "page mark", 5, PAGE_SIZE - 6, 1);
        ok &= expect_pixel(dc, "empty margin", PAGE_SIZE - 6, 5, 0);
        ok &= expect_pixel(dc, filled ? "filled widget" : "blank widget",
                           PAGE_SIZE / 2, PAGE_SIZE / 2, filled);
        SelectObject(dc, previous);
    }
    if (dc != NULL) {
        DeleteDC(dc);
    }
    if (bitmap != NULL) {
        DeleteObject(bitmap);
    }
    return ok;
}

static uint8_t *export_image(const Pdf *pdf, uint64_t format, size_t *size)
{
    static const uint8_t jpeg[] = {0xFF, 0xD8, 0xFF};
    static const uint8_t png[] = {0x89, 'P', 'N', 'G'};
    const uint8_t *magic = format == BP_IMAGE_JPEG ? jpeg : png;
    size_t magic_size = format == BP_IMAGE_JPEG ? sizeof jpeg : sizeof png;

    *size = (size_t)bp_image_start((const uint8_t *)pdf->data, pdf->length, 0,
                                   format);
    /* Zeroed memory exposes a copy that left the buffer untouched. */
    uint8_t *image = *size > magic_size ? calloc(1, *size) : NULL;
    if (image == NULL) {
        return NULL;
    }
    bp_image_copy(image, *size);
    if (memcmp(image, magic, magic_size) != 0) {
        free(image);
        return NULL;
    }
    return image;
}

/* Read the exported pixels independently of the preview bitmap. The export is
 * two pixels per point with a top-left origin. */
static int export_pixel(IWICFormatConverter *rgb, int x, int y, int dark)
{
    WICRect point = {x, y, 1, 1};
    BYTE bgr[3];
    if (FAILED(IWICFormatConverter_CopyPixels(rgb, &point, 3, 3, bgr))) return 0;
    for (int i = 0; i < 3; i++) {
        if (dark ? bgr[i] >= 32 : bgr[i] <= 223) return 0;
    }
    return 1;
}

static int matches_widget(uint8_t *bytes, size_t len, int filled)
{
    IWICImagingFactory *factory = NULL;
    IWICStream *stream = NULL;
    IWICBitmapDecoder *decoder = NULL;
    IWICBitmapFrameDecode *frame = NULL;
    IWICFormatConverter *rgb = NULL;
    UINT width = 0, height = 0;
    if (len > UINT32_MAX) return 0;
    int ok = SUCCEEDED(CoCreateInstance(&CLSID_WICImagingFactory, NULL, CLSCTX_INPROC_SERVER,
                                         &IID_IWICImagingFactory, (void **)&factory)) &&
             SUCCEEDED(IWICImagingFactory_CreateStream(factory, &stream)) &&
             SUCCEEDED(IWICStream_InitializeFromMemory(stream, bytes, (DWORD)len)) &&
             SUCCEEDED(IWICImagingFactory_CreateDecoderFromStream(
                 factory, (IStream *)stream, NULL, WICDecodeMetadataCacheOnLoad, &decoder)) &&
             SUCCEEDED(IWICBitmapDecoder_GetFrame(decoder, 0, &frame)) &&
             SUCCEEDED(IWICBitmapFrameDecode_GetSize(frame, &width, &height)) &&
             width == 2 * PAGE_SIZE && height == 2 * PAGE_SIZE &&
             SUCCEEDED(IWICImagingFactory_CreateFormatConverter(factory, &rgb)) &&
             SUCCEEDED(IWICFormatConverter_Initialize(
                 rgb, (IWICBitmapSource *)frame, &GUID_WICPixelFormat24bppBGR,
                 WICBitmapDitherTypeNone, NULL, 0, WICBitmapPaletteTypeCustom)) &&
             export_pixel(rgb, 10, 189, 1) && export_pixel(rgb, 189, 10, 0) &&
             export_pixel(rgb, 100, 100, filled);
    if (rgb) IWICFormatConverter_Release(rgb);
    if (frame) IWICBitmapFrameDecode_Release(frame);
    if (decoder) IWICBitmapDecoder_Release(decoder);
    if (stream) IWICStream_Release(stream);
    if (factory) IWICImagingFactory_Release(factory);
    return ok;
}

/* Swapping the same exports is a negative control: different bytes alone cannot
 * distinguish a missing widget from the correct dark and light appearances. */
static int pair_matches(uint8_t *filled, size_t filled_size, uint8_t *blank, size_t blank_size)
{
    return matches_widget(filled, filled_size, 1) && matches_widget(blank, blank_size, 0);
}

static int check_export(const Pdf *filled, const Pdf *blank, uint64_t format)
{
    const char *name = format == BP_IMAGE_JPEG ? "JPEG" : "PNG";
    size_t filled_size;
    size_t blank_size;
    uint8_t *first = export_image(filled, format, &filled_size);
    uint8_t *second = export_image(blank, format, &blank_size);
    int ok = 0;
    if (first == NULL || second == NULL) {
        fprintf(stderr, "%s export failed\n", name);
    } else if (!pair_matches(first, filled_size, second, blank_size)) {
        fprintf(stderr, "%s export does not show the widget\n", name);
    } else if (pair_matches(second, blank_size, first, filled_size)) {
        fprintf(stderr, "%s widget check accepted swapped images\n", name);
    } else {
        ok = 1;
    }
    free(first);
    free(second);
    return ok;
}

int main(void)
{
    Pdf filled;
    Pdf blank;
    if (!build_pdf(&filled, 1) || !build_pdf(&blank, 0)) {
        return EXIT_FAILURE;
    }
    if (FAILED(CoInitializeEx(NULL, COINIT_APARTMENTTHREADED))) return EXIT_FAILURE;
    int ok = 1;
    /* The second pass proves that rendering works again after cleanup. */
    for (int pass = 1; pass <= 2 && ok; pass++) {
        ok = check_bitmap(&filled, 1);
        ok &= check_bitmap(&blank, 0);
        ok &= check_export(&filled, &blank, BP_IMAGE_PNG);
        ok &= check_export(&filled, &blank, BP_IMAGE_JPEG);
        bp_render_cleanup();
        if (!ok) {
            fprintf(stderr, "form rendering failed on pass %d\n", pass);
        }
    }
    CoUninitialize();
    if (ok) {
        puts("form rendering passed");
    }
    return ok ? EXIT_SUCCESS : EXIT_FAILURE;
}
