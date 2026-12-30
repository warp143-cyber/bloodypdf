/* Link with gdi32 and ole32. PDFium is loaded at run time. */

#if !defined(_WIN32_WINNT) || _WIN32_WINNT < 0x0602
#undef _WIN32_WINNT
#define _WIN32_WINNT 0x0602
#endif
#define COBJMACROS

#include "windows_render.h"

#include <math.h>
#include <objbase.h>
#include <psapi.h> /* Calls kernel32 from Windows 7 on. */
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

/* Defines the imaging GUIDs in this file so no GUID library is needed. */
#include <initguid.h>
#include <wincodec.h>

#define BP_PATH_CAPACITY 32768u
#define BP_EXPORT_SCALE 2.0
#define BP_EXPORT_DPI 144.0
#define BP_FORMAT_BGRA 4
#define BP_PDFIUM_CALL __stdcall
#define BP_FORM_INFO_VERSION 2
#define BP_KEPT_PAGES 2 /* Before and After. */
#define BP_KEPT_BYTES (128 << 20) /* An A4 page in color at 600 DPI needs 100 MB. */

/*
 * Mirrors version 2 of FPDF_FORMFILLINFO in PDFium public/fpdf_formfill.h.
 * Every callback and the JavaScript platform stay NULL because pages are only
 * drawn, never edited or scripted.
 */
typedef struct {
    int version;
    void *callbacks[16]; /* Release through m_pJsPlatform. */
    int xfa_disabled;
    void *xfa_callbacks[17];
} PdfiumFormInfo;

_Static_assert(offsetof(PdfiumFormInfo, version) == 0, "form info version");
_Static_assert(offsetof(PdfiumFormInfo, callbacks) == 8, "form info callbacks");
_Static_assert(offsetof(PdfiumFormInfo, xfa_disabled) == 136,
               "form info XFA switch");
_Static_assert(offsetof(PdfiumFormInfo, xfa_callbacks) == 144,
               "form info XFA callbacks");
_Static_assert(sizeof(PdfiumFormInfo) == 280, "form info size");

typedef struct {
    HMODULE module;
    void(BP_PDFIUM_CALL *init_library)(void);
    void(BP_PDFIUM_CALL *destroy_library)(void);
    void *(BP_PDFIUM_CALL *load_document)(const void *, size_t, const char *);
    void(BP_PDFIUM_CALL *close_document)(void *);
    int(BP_PDFIUM_CALL *page_count)(void *);
    int(BP_PDFIUM_CALL *page_size)(void *, int, double *, double *);
    void *(BP_PDFIUM_CALL *load_page)(void *, int);
    void(BP_PDFIUM_CALL *close_page)(void *);
    double(BP_PDFIUM_CALL *page_width)(void *);
    double(BP_PDFIUM_CALL *page_height)(void *);
    void *(BP_PDFIUM_CALL *create_bitmap)(int, int, int, void *, int);
    void(BP_PDFIUM_CALL *destroy_bitmap)(void *);
    void(BP_PDFIUM_CALL *render)(void *, void *, int, int, int, int, int, int);
    void *(BP_PDFIUM_CALL *init_form)(void *, PdfiumFormInfo *);
    void(BP_PDFIUM_CALL *exit_form)(void *);
    void(BP_PDFIUM_CALL *form_page_loaded)(void *, void *);
    void(BP_PDFIUM_CALL *form_page_closing)(void *, void *);
    void(BP_PDFIUM_CALL *draw_form)(void *, void *, void *, int, int, int, int,
                                    int, int);
} PdfiumApi;

/* PDFium keeps a pointer to form_info, so an open page must not be copied. */
typedef struct {
    void *document;
    void *form;
    void *page;
    double width;
    double height;
    PdfiumFormInfo form_info;
} OpenPage;

/* A slot is empty while pdf is NULL. bytes is what drawing the page added to the process. */
typedef struct {
    const uint8_t *pdf;
    uint64_t index;
    int64_t bytes;
    OpenPage open;
} KeptPage;

/* PDFium is not thread safe, so one lock covers it, the kept pages and the pending image. */
static SRWLOCK render_lock = SRWLOCK_INIT;
static KeptPage kept[BP_KEPT_PAGES];
static PdfiumApi pdfium;
static uint8_t *pending_image;
static size_t pending_size;

static HMODULE load_bundled_library(void)
{
    static const wchar_t name[] = L"pdfium.dll";
    static wchar_t path[BP_PATH_CAPACITY + sizeof name / sizeof name[0]];
    DWORD length = GetModuleFileNameW(NULL, path, BP_PATH_CAPACITY);
    if (length < 3 || length >= BP_PATH_CAPACITY) {
        return NULL;
    }
    int absolute = path[1] == L':' || (path[0] == L'\\' && path[1] == L'\\');
    wchar_t *slash = wcsrchr(path, L'\\');
    if (!absolute || slash == NULL) {
        return NULL;
    }
    memcpy(slash + 1, name, sizeof name);
    /* Dependencies resolve beside the DLL or in System32 only. */
    return LoadLibraryExW(
        path, NULL,
        LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
}

static int bind_symbols(PdfiumApi *api)
{
    const struct {
        const char *name;
        void *slot;
    } symbols[] = {
        {"FPDF_InitLibrary", &api->init_library},
        {"FPDF_DestroyLibrary", &api->destroy_library},
        {"FPDF_LoadMemDocument64", &api->load_document},
        {"FPDF_CloseDocument", &api->close_document},
        {"FPDF_GetPageCount", &api->page_count},
        {"FPDF_GetPageSizeByIndex", &api->page_size},
        {"FPDF_LoadPage", &api->load_page},
        {"FPDF_ClosePage", &api->close_page},
        {"FPDF_GetPageWidth", &api->page_width},
        {"FPDF_GetPageHeight", &api->page_height},
        {"FPDFBitmap_CreateEx", &api->create_bitmap},
        {"FPDFBitmap_Destroy", &api->destroy_bitmap},
        {"FPDF_RenderPageBitmap", &api->render},
        {"FPDFDOC_InitFormFillEnvironment", &api->init_form},
        {"FPDFDOC_ExitFormFillEnvironment", &api->exit_form},
        {"FORM_OnAfterLoadPage", &api->form_page_loaded},
        {"FORM_OnBeforeClosePage", &api->form_page_closing},
        {"FPDF_FFLDraw", &api->draw_form},
    };
    for (size_t i = 0; i < sizeof symbols / sizeof symbols[0]; i++) {
        FARPROC address = GetProcAddress(api->module, symbols[i].name);
        if (address == NULL) {
            return 0;
        }
        memcpy(symbols[i].slot, &address, sizeof address);
    }
    return 1;
}

static int ensure_pdfium(void)
{
    if (pdfium.module != NULL) {
        return 1;
    }
    PdfiumApi api = {0};
    api.module = load_bundled_library();
    if (api.module == NULL || !bind_symbols(&api)) {
        if (api.module != NULL) {
            FreeLibrary(api.module);
        }
        return 0;
    }
    api.init_library();
    pdfium = api;
    return 1;
}

static void close_page(OpenPage *open)
{
    if (open->page != NULL) {
        pdfium.form_page_closing(open->page, open->form);
        pdfium.close_page(open->page);
    }
    if (open->form != NULL) {
        pdfium.exit_form(open->form);
    }
    if (open->document != NULL) {
        pdfium.close_document(open->document);
    }
    memset(open, 0, sizeof *open);
}

static int open_page(const uint8_t *pdf, size_t length, uint64_t index,
                     OpenPage *open)
{
    memset(open, 0, sizeof *open);
    if (pdf == NULL || length == 0 || !ensure_pdfium()) {
        return 0;
    }
    open->document = pdfium.load_document(pdf, length, NULL);
    if (open->document == NULL) {
        return 0;
    }
    open->form_info.version = BP_FORM_INFO_VERSION;
    open->form_info.xfa_disabled = 1;
    open->form = pdfium.init_form(open->document, &open->form_info);
    if (open->form == NULL) {
        /* Failing is safer than showing a form without its answers. */
        close_page(open);
        return 0;
    }
    int count = pdfium.page_count(open->document);
    if (count > 0 && index < (uint64_t)count) {
        open->page = pdfium.load_page(open->document, (int)index);
    }
    if (open->page != NULL) {
        pdfium.form_page_loaded(open->page, open->form);
        open->width = pdfium.page_width(open->page);
        open->height = pdfium.page_height(open->page);
        if (isfinite(open->width) && isfinite(open->height) &&
            open->width > 0.0 && open->height > 0.0) {
            return 1;
        }
    }
    close_page(open);
    return 0;
}

static void drop_page(KeptPage *keep)
{
    if (keep->pdf != NULL) {
        close_page(&keep->open);
        keep->pdf = NULL;
    }
}

/* Returns the open page, or NULL when it cannot be opened. A document has one page here. */
static KeptPage *keep_page(const uint8_t *pdf, size_t length, uint64_t index)
{
    KeptPage *keep = kept[1].pdf == pdf ||
                             (kept[0].pdf != pdf && kept[0].pdf != NULL)
                         ? &kept[1]
                         : &kept[0];
    if (keep->pdf == pdf && pdf != NULL && keep->index == index) {
        return keep;
    }
    drop_page(keep);
    if (!open_page(pdf, length, index, &keep->open)) {
        return NULL;
    }
    keep->pdf = pdf;
    keep->index = index;
    keep->bytes = 0;
    return keep;
}

static int64_t private_bytes(void)
{
    PROCESS_MEMORY_COUNTERS_EX memory = {.cb = sizeof memory};
    GetProcessMemoryInfo(GetCurrentProcess(),
                         (PROCESS_MEMORY_COUNTERS *)&memory, sizeof memory);
    return (int64_t)memory.PrivateUsage;
}

/* Draws the part of a page of width by height pixels. */
static int draw_part(const OpenPage *open, void *pixels, int width, int height,
                     const RECT *part)
{
    int columns = part->right - part->left;
    int rows = part->bottom - part->top;
    int stride = columns * 4;
    memset(pixels, 255, (size_t)stride * (size_t)rows);
    void *bitmap = pdfium.create_bitmap(columns, rows, BP_FORMAT_BGRA, pixels,
                                        stride);
    if (bitmap == NULL) {
        return 0;
    }
    pdfium.render(bitmap, open->page, -part->left, -part->top, width, height, 0,
                  1 /* FPDF_ANNOT */);
    /* FPDF_ANNOT leaves out form widgets, so they are drawn on top. */
    pdfium.draw_form(open->form, bitmap, open->page, -part->left, -part->top,
                     width, height, 0, 0);
    pdfium.destroy_bitmap(bitmap);
    return 1;
}

static int draw_page(const OpenPage *open, void *pixels, int width, int height)
{
    RECT whole = {0, 0, width, height};
    return draw_part(open, pixels, width, height, &whole);
}

/* Rounds to the nearest pixel, ties upward. The value must fit in an int. */
static int round_pixels(double value)
{
    double rounded = floor(value + 0.5);
    return rounded < 1.0 ? 1 : (int)rounded;
}

static void fit_page(const OpenPage *open, int max_width, int max_height,
                     int *width, int *height)
{
    double scale = fmin(max_width / open->width, max_height / open->height);
    double cap = sqrt(BP_MAX_PIXELS / (open->width * open->height));
    scale = fmin(scale, cap);
    /* A very thin page can hold one side at a pixel, so bound both again. */
    *width = round_pixels(fmin(open->width * scale, max_width));
    *height = round_pixels(fmin(open->height * scale, max_height));
    if ((int64_t)*width * *height > BP_MAX_PIXELS) {
        int *longer = *width > *height ? width : height;
        int shorter = *width > *height ? *height : *width;
        *longer = BP_MAX_PIXELS / shorter;
    }
}

/* Adds to bytes what PDFium still holds after drawing. The bitmap is not part of it. */
static HBITMAP render_bitmap(const OpenPage *open, int width, int height,
                             const RECT *part, int64_t *bytes)
{
    /* A negative height puts the top row first. */
    BITMAPINFO info = {.bmiHeader = {.biSize = sizeof(BITMAPINFOHEADER),
                                     .biWidth = part->right - part->left,
                                     .biHeight = part->top - part->bottom,
                                     .biPlanes = 1,
                                     .biBitCount = 32,
                                     .biCompression = BI_RGB}};
    void *pixels = NULL;
    HBITMAP result =
        CreateDIBSection(NULL, &info, DIB_RGB_COLORS, &pixels, NULL, 0);
    if (result == NULL) {
        return NULL;
    }
    *bytes -= private_bytes();
    int drawn = pixels != NULL && draw_part(open, pixels, width, height, part);
    *bytes += private_bytes();
    if (!drawn) {
        DeleteObject(result);
        return NULL;
    }
    return result;
}

HBITMAP bp_render_page(const uint8_t *pdf, size_t length, uint64_t index,
                       int max_width, int max_height)
{
    if (max_width <= 0 || max_height <= 0) {
        return NULL;
    }
    HBITMAP result = NULL;
    OpenPage open;
    AcquireSRWLockExclusive(&render_lock);
    if (open_page(pdf, length, index, &open)) {
        RECT whole = {0};
        int width;
        int height;
        int64_t bytes = 0;
        fit_page(&open, max_width, max_height, &width, &height);
        SetRect(&whole, 0, 0, width, height);
        result = render_bitmap(&open, width, height, &whole, &bytes);
        close_page(&open);
    }
    ReleaseSRWLockExclusive(&render_lock);
    return result;
}

HBITMAP bp_render_part(const uint8_t *pdf, size_t length, uint64_t index,
                       int width, int height, const RECT *part)
{
    if (part->left < 0 || part->top < 0 || part->right > width ||
        part->bottom > height || part->left >= part->right ||
        part->top >= part->bottom ||
        (int64_t)(part->right - part->left) * (part->bottom - part->top) >
            BP_MAX_PIXELS) {
        return NULL;
    }
    HBITMAP result = NULL;
    AcquireSRWLockExclusive(&render_lock);
    KeptPage *keep = keep_page(pdf, length, index);
    if (keep != NULL) {
        result = render_bitmap(&keep->open, width, height, part, &keep->bytes);
        if (keep->bytes > BP_KEPT_BYTES) {
            drop_page(keep);
        }
    }
    ReleaseSRWLockExclusive(&render_lock);
    return result;
}

void bp_render_forget(const uint8_t *pdf)
{
    AcquireSRWLockExclusive(&render_lock);
    for (size_t i = 0; i < BP_KEPT_PAGES; i++) {
        if (kept[i].pdf != NULL && kept[i].pdf == pdf) {
            drop_page(&kept[i]);
        }
    }
    ReleaseSRWLockExclusive(&render_lock);
}

int bp_page_size(const uint8_t *pdf, size_t length, uint64_t index,
                 double *width, double *height)
{
    int known = 0;
    AcquireSRWLockExclusive(&render_lock);
    void *document = pdf != NULL && length > 0 && ensure_pdfium()
                         ? pdfium.load_document(pdf, length, NULL)
                         : NULL;
    if (document != NULL) {
        known = index <= INT32_MAX &&
                pdfium.page_size(document, (int)index, width, height) &&
                isfinite(*width) && isfinite(*height) && *width > 0.0 &&
                *height > 0.0;
        pdfium.close_document(document);
    }
    ReleaseSRWLockExclusive(&render_lock);
    return known;
}

static void release_pending(void)
{
    free(pending_image);
    pending_image = NULL;
    pending_size = 0;
}

static int write_frame(IWICBitmapEncoder *encoder, uint8_t *pixels, UINT width,
                       UINT height)
{
    IWICBitmapFrameEncode *frame = NULL;
    WICPixelFormatGUID format = GUID_WICPixelFormat24bppBGR;
    if (FAILED(IWICBitmapEncoder_CreateNewFrame(encoder, &frame, NULL))) {
        return 0;
    }
    /* The encoder may substitute a format that does not match the buffer. */
    int ok =
        SUCCEEDED(IWICBitmapFrameEncode_Initialize(frame, NULL)) &&
        SUCCEEDED(IWICBitmapFrameEncode_SetSize(frame, width, height)) &&
        SUCCEEDED(IWICBitmapFrameEncode_SetResolution(frame, BP_EXPORT_DPI,
                                                      BP_EXPORT_DPI)) &&
        SUCCEEDED(IWICBitmapFrameEncode_SetPixelFormat(frame, &format)) &&
        IsEqualGUID(&format, &GUID_WICPixelFormat24bppBGR) &&
        SUCCEEDED(IWICBitmapFrameEncode_WritePixels(
            frame, height, width * 3, width * 3 * height, pixels)) &&
        SUCCEEDED(IWICBitmapFrameEncode_Commit(frame));
    IWICBitmapFrameEncode_Release(frame);
    return ok;
}

static int encode_to_stream(IStream *stream, const GUID *container,
                            uint8_t *pixels, UINT width, UINT height)
{
    IWICImagingFactory *factory = NULL;
    IWICBitmapEncoder *encoder = NULL;
    int ok = 0;
    if (FAILED(CoCreateInstance(&CLSID_WICImagingFactory, NULL,
                                CLSCTX_INPROC_SERVER, &IID_IWICImagingFactory,
                                (void **)&factory))) {
        return 0;
    }
    if (SUCCEEDED(IWICImagingFactory_CreateEncoder(factory, container, NULL,
                                                   &encoder))) {
        ok = SUCCEEDED(IWICBitmapEncoder_Initialize(encoder, stream,
                                                    WICBitmapEncoderNoCache)) &&
             write_frame(encoder, pixels, width, height) &&
             SUCCEEDED(IWICBitmapEncoder_Commit(encoder));
        IWICBitmapEncoder_Release(encoder);
    }
    IWICImagingFactory_Release(factory);
    return ok;
}

static void keep_stream(IStream *stream)
{
    STATSTG stat = {0};
    LARGE_INTEGER start = {0};
    ULONG received = 0;
    if (FAILED(IStream_Stat(stream, &stat, STATFLAG_NONAME)) ||
        stat.cbSize.QuadPart == 0 || stat.cbSize.QuadPart > INT32_MAX ||
        FAILED(IStream_Seek(stream, start, STREAM_SEEK_SET, NULL))) {
        return;
    }
    pending_size = (size_t)stat.cbSize.QuadPart;
    pending_image = malloc(pending_size);
    if (pending_image == NULL ||
        FAILED(IStream_Read(stream, pending_image, (ULONG)pending_size,
                            &received)) ||
        received != pending_size) {
        release_pending();
    }
}

static void encode_pixels(const GUID *container, uint8_t *pixels, int width,
                          int height)
{
    IStream *stream = NULL;
    HRESULT com = CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    /* A thread already using the other apartment model still works here. */
    if (FAILED(com) && com != RPC_E_CHANGED_MODE) {
        return;
    }
    if (SUCCEEDED(CreateStreamOnHGlobal(NULL, TRUE, &stream))) {
        if (encode_to_stream(stream, container, pixels, (UINT)width,
                             (UINT)height)) {
            keep_stream(stream);
        }
        IStream_Release(stream);
    }
    if (SUCCEEDED(com)) {
        CoUninitialize();
    }
}

static void export_page(const OpenPage *open, const GUID *container)
{
    double wide = fmax(1.0, floor(open->width * BP_EXPORT_SCALE + 0.5));
    double high = fmax(1.0, floor(open->height * BP_EXPORT_SCALE + 0.5));
    if (wide * high > BP_MAX_PIXELS) {
        return;
    }
    int width = (int)wide;
    int height = (int)high;
    size_t count = (size_t)width * (size_t)height;
    uint8_t *pixels = malloc(count * 4);
    if (pixels == NULL) {
        return;
    }
    if (draw_page(open, pixels, width, height)) {
        /* Drop the opaque alpha byte in place, leaving packed 24-bit rows. */
        for (size_t i = 0; i < count; i++) {
            memmove(pixels + i * 3, pixels + i * 4, 3);
        }
        encode_pixels(container, pixels, width, height);
    }
    free(pixels);
}

uint64_t bp_image_start(const uint8_t *pdf, size_t length, uint64_t index,
                        uint64_t format)
{
    OpenPage open;
    AcquireSRWLockExclusive(&render_lock);
    release_pending();
    if ((format == BP_IMAGE_JPEG || format == BP_IMAGE_PNG) &&
        open_page(pdf, length, index, &open)) {
        export_page(&open, format == BP_IMAGE_JPEG ? &GUID_ContainerFormatJpeg
                                                   : &GUID_ContainerFormatPng);
        close_page(&open);
    }
    uint64_t size = pending_size;
    ReleaseSRWLockExclusive(&render_lock);
    return size;
}

void bp_image_copy(uint8_t *dest, size_t size)
{
    AcquireSRWLockExclusive(&render_lock);
    if (dest != NULL && pending_image != NULL && size == pending_size) {
        memcpy(dest, pending_image, size);
    }
    release_pending();
    ReleaseSRWLockExclusive(&render_lock);
}

int bp_render_ready(void)
{
    AcquireSRWLockExclusive(&render_lock);
    int ready = ensure_pdfium();
    ReleaseSRWLockExclusive(&render_lock);
    return ready;
}

void bp_render_cleanup(void)
{
    AcquireSRWLockExclusive(&render_lock);
    release_pending();
    for (size_t i = 0; i < BP_KEPT_PAGES; i++) {
        drop_page(&kept[i]);
    }
    if (pdfium.module != NULL) {
        HMODULE module = pdfium.module;
        pdfium.destroy_library();
        memset(&pdfium, 0, sizeof pdfium);
        FreeLibrary(module);
    }
    ReleaseSRWLockExclusive(&render_lock);
}
