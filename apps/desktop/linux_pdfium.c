/* A single PDFium runtime for the GTK preview, comparison and image export. */
#include "linux_pdfium.h"

#include <dlfcn.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

/* Version 2 of FPDF_FORMFILLINFO, as in windows_render.c. No interactive callbacks or JavaScript. */
typedef struct {
    int version;
    void *callbacks[16];
    int xfa_disabled;
    void *xfa_callbacks[17];
} FormInfo;

_Static_assert(offsetof(FormInfo, xfa_disabled) == 136 && sizeof(FormInfo) == 280, "64-bit PDFium form ABI");
_Static_assert(sizeof(void (*)(void)) == sizeof(void *), "dlsym function pointer size");
_Static_assert(G_BYTE_ORDER == G_LITTLE_ENDIAN, "Cairo RGB24 must store BGR bytes first");

/* PDFium borrows both the bytes and the form callbacks until the document closes. */
struct BpPdf {
    void *handle;
    void *form;
    FormInfo info;
    int pages;
    uint8_t bytes[];
};

#define PDFIUM_FUNCTIONS(X) \
    X(void, FPDF_InitLibrary, (void)) \
    X(void, FPDF_DestroyLibrary, (void)) \
    X(void *, FPDF_LoadMemDocument64, (const void *, size_t, const char *)) \
    X(void, FPDF_CloseDocument, (void *)) \
    X(int, FPDF_GetPageCount, (void *)) \
    X(int, FPDF_GetPageSizeByIndex, (void *, int, double *, double *)) \
    X(void *, FPDF_LoadPage, (void *, int)) \
    X(void, FPDF_ClosePage, (void *)) \
    X(void *, FPDFBitmap_CreateEx, (int, int, int, void *, int)) \
    X(void, FPDFBitmap_Destroy, (void *)) \
    X(void, FPDF_RenderPageBitmap, (void *, void *, int, int, int, int, int, int)) \
    X(void *, FPDFDOC_InitFormFillEnvironment, (void *, FormInfo *)) \
    X(void, FPDFDOC_ExitFormFillEnvironment, (void *)) \
    X(void, FORM_OnAfterLoadPage, (void *, void *)) \
    X(void, FORM_OnBeforeClosePage, (void *, void *)) \
    X(void, FPDF_FFLDraw, (void *, void *, void *, int, int, int, int, int, int))

static struct {
    void *library;
#define DECLARE(result, name, args) result (*name) args;
    PDFIUM_FUNCTIONS(DECLARE)
#undef DECLARE
} api;

static void *load_library(void) {
    char *exe = g_file_read_link("/proc/self/exe", NULL);
    if (!exe || !g_path_is_absolute(exe)) {
        g_free(exe);
        return NULL;
    }
    char *dir = g_path_get_dirname(exe);
    char *path;
    if (g_str_has_suffix(exe, "/usr/bin/bloodypdf-desktop")) {
        char *usr = g_path_get_dirname(dir);
        path = g_build_filename(usr, "lib", "bloodypdf-desktop", "libpdfium.so", NULL);
        g_free(usr);
    } else {
        path = g_build_filename(dir, "libpdfium.so", NULL);
    }
    void *library = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    g_free(path);
    g_free(dir);
    g_free(exe);
    return library;
}

static void shutdown_pdfium(void) {
    api.FPDF_DestroyLibrary();
    dlclose(api.library);
}

static gboolean ensure_pdfium(void) {
    if (api.library) return TRUE;
    void *library = load_library();
    if (!library) return FALSE;
    const struct { const char *name; void *slot; } symbols[] = {
#define BIND(result, name, args) {#name, &api.name},
        PDFIUM_FUNCTIONS(BIND)
#undef BIND
    };
    for (size_t i = 0; i < G_N_ELEMENTS(symbols); i++) {
        void *address = dlsym(library, symbols[i].name);
        if (!address) {
            dlclose(library);
            return FALSE;
        }
        memcpy(symbols[i].slot, &address, sizeof address);
    }
    api.FPDF_InitLibrary();
    api.library = library;
    if (atexit(shutdown_pdfium) != 0) {
        shutdown_pdfium();
        api.library = NULL;
        return FALSE;
    }
    return TRUE;
}

void bp_pdf_close(BpPdf *doc) {
    if (!doc) return;
    if (doc->form) api.FPDFDOC_ExitFormFillEnvironment(doc->form);
    if (doc->handle) api.FPDF_CloseDocument(doc->handle);
    g_free(doc);
}

BpPdf *bp_pdf_open(const uint8_t *pdf, size_t length, char **message) {
    if (message) *message = NULL;
    if (!pdf || !length || length > SIZE_MAX - sizeof(BpPdf)) {
        if (message) *message = g_strdup("Invalid PDF data.");
        return NULL;
    }
    if (!ensure_pdfium()) {
        if (message) *message = g_strdup("The PDFium library (libpdfium.so) is missing or incompatible. "
                                         "Reinstall BloodyPDF to restore previews and image export.");
        return NULL;
    }
    BpPdf *doc = g_try_malloc(sizeof *doc + length);
    if (!doc) {
        if (message) *message = g_strdup("Not enough memory to open the PDF.");
        return NULL;
    }
    *doc = (BpPdf){.info = {.version = 2, .xfa_disabled = 1}};
    memcpy(doc->bytes, pdf, length);
    doc->handle = api.FPDF_LoadMemDocument64(doc->bytes, length, NULL);
    if (doc->handle) {
        doc->pages = api.FPDF_GetPageCount(doc->handle);
        doc->form = api.FPDFDOC_InitFormFillEnvironment(doc->handle, &doc->info);
    }
    if (!doc->form || doc->pages < 1) {
        if (message) *message = g_strdup("PDFium could not open this document.");
        bp_pdf_close(doc);
        return NULL;
    }
    return doc;
}

int bp_pdf_count(BpPdf *doc) {
    return doc ? doc->pages : 0;
}

gboolean bp_pdf_size(BpPdf *doc, int index, double *width, double *height) {
    return index >= 0 && index < bp_pdf_count(doc) && width && height &&
           api.FPDF_GetPageSizeByIndex(doc->handle, index, width, height) &&
           isfinite(*width) && isfinite(*height) && *width > 0 && *height > 0;
}

cairo_surface_t *bp_pdf_render(BpPdf *doc, int index, int x, int y,
                               int page_width, int page_height, int width, int height) {
    enum { FPDF_BGRA = 4, FPDF_ANNOT = 1 };
    if (index < 0 || index >= bp_pdf_count(doc) || page_width < 1 || page_height < 1 ||
        x > G_MAXINT - page_width || y > G_MAXINT - page_height ||
        width < 1 || height < 1 || (int64_t)width * height > BP_PDF_MAX_PIXELS) return NULL;

    cairo_surface_t *surface = cairo_image_surface_create(CAIRO_FORMAT_RGB24, width, height);
    if (cairo_surface_status(surface) != CAIRO_STATUS_SUCCESS) {
        cairo_surface_destroy(surface);
        return NULL;
    }
    cairo_surface_flush(surface);
    int stride = cairo_image_surface_get_stride(surface);
    unsigned char *pixels = cairo_image_surface_get_data(surface);
    memset(pixels, 255, (size_t)stride * (size_t)height);
    void *bitmap = api.FPDFBitmap_CreateEx(width, height, FPDF_BGRA, pixels, stride);
    void *page = bitmap ? api.FPDF_LoadPage(doc->handle, index) : NULL;
    if (!page) {
        if (bitmap) api.FPDFBitmap_Destroy(bitmap);
        cairo_surface_destroy(surface);
        return NULL;
    }

    api.FORM_OnAfterLoadPage(page, doc->form);
    /* The page already includes its intrinsic rotation. Widgets need a separate draw pass. */
    api.FPDF_RenderPageBitmap(bitmap, page, x, y, page_width, page_height, 0, FPDF_ANNOT);
    api.FPDF_FFLDraw(doc->form, bitmap, page, x, y, page_width, page_height, 0, 0);
    api.FORM_OnBeforeClosePage(page, doc->form);
    api.FPDF_ClosePage(page);
    api.FPDFBitmap_Destroy(bitmap);
    cairo_surface_mark_dirty(surface);
    return surface;
}
