#ifndef BP_PDFIUM_TEXT_RUNTIME_H
#define BP_PDFIUM_TEXT_RUNTIME_H

#include <stddef.h>
#include <stdint.h>

#ifdef _WIN32
#define BP_PDFIUM_CALL __stdcall
#else
#define BP_PDFIUM_CALL
#endif

enum { BP_MARK_DEPTH = 256 };

/* Matches the layout of FS_MATRIX. */
typedef struct {
    float a, b, c, d, e, f;
} BpMatrix;

/* Matches the layout of FS_RECTF. */
typedef struct {
    float left, top, right, bottom;
} BpRectF;

/* Every PDFium 159.0.8149.0 function in use, as X(result, name, parameters). */
#define BP_PDFIUM_FUNCTIONS(X)                                                 \
    X(void, FPDF_InitLibrary, (void))                                          \
    X(void, FPDF_DestroyLibrary, (void))                                       \
    X(void *, FPDF_LoadMemDocument64, (const void *, size_t, const char *))    \
    X(void, FPDF_CloseDocument, (void *))                                      \
    X(int, FPDF_GetPageCount, (void *))                                        \
    X(void *, FPDF_LoadPage, (void *, int))                                    \
    X(void, FPDF_ClosePage, (void *))                                          \
    X(float, FPDF_GetPageWidthF, (void *))                                     \
    X(float, FPDF_GetPageHeightF, (void *))                                    \
    X(int, FPDF_PageToDevice,                                                  \
      (void *, int, int, int, int, int, double, double, int *, int *))         \
    X(int, FPDFPage_GetRotation, (void *))                                     \
    X(int, FPDFPage_GetAnnotCount, (void *))                                   \
    X(void *, FPDFText_LoadPage, (void *))                                     \
    X(void, FPDFText_ClosePage, (void *))                                      \
    X(int, FPDFText_CountChars, (void *))                                      \
    X(unsigned int, FPDFText_GetUnicode, (void *, int))                        \
    X(int, FPDFText_GetCharBox,                                                \
      (void *, int, double *, double *, double *, double *))                   \
    X(int, FPDFText_GetLooseCharBox, (void *, int, BpRectF *))                 \
    X(float, FPDFText_GetCharAngle, (void *, int))                             \
    X(double, FPDFText_GetFontSize, (void *, int))                             \
    X(void *, FPDFText_GetTextObject, (void *, int))                           \
    X(int, FPDFText_IsHyphen, (void *, int))                                   \
    X(int, FPDFTextObj_GetTextRenderMode, (void *))                            \
    X(int, FPDFPage_CountObjects, (void *))                                    \
    X(void *, FPDFPage_GetObject, (void *, int))                               \
    X(int, FPDFPageObj_GetType, (void *))                                      \
    X(int, FPDFPageObj_SetIsActive, (void *, int))                             \
    X(int, FPDFPageObj_GetBounds,                                              \
      (void *, float *, float *, float *, float *))                            \
    X(int, FPDFPageObj_GetMatrix, (void *, BpMatrix *))                        \
    X(int, FPDFPageObj_CountMarks, (void *))                                   \
    X(void *, FPDFPageObj_GetMark, (void *, unsigned long))                    \
    X(int, FPDFPageObjMark_GetName,                                            \
      (void *, uint16_t *, unsigned long, unsigned long *))                    \
    X(int, FPDFPageObjMark_GetParamStringValue,                                \
      (void *, const char *, uint16_t *, unsigned long, unsigned long *))      \
    X(int, FPDFPageObj_GetFillColor,                                           \
      (void *, unsigned int *, unsigned int *, unsigned int *,                 \
       unsigned int *))                                                        \
    X(int, FPDFPageObj_GetStrokeColor,                                         \
      (void *, unsigned int *, unsigned int *, unsigned int *,                 \
       unsigned int *))                                                        \
    X(int, FPDFPageObj_GetStrokeWidth, (void *, float *))                      \
    X(int, FPDFPath_GetDrawMode, (void *, int *, int *))                       \
    X(int, FPDFPath_CountSegments, (void *))                                   \
    X(void *, FPDFPath_GetPathSegment, (void *, int))                          \
    X(void *, FPDFPageObj_GetClipPath, (void *))                               \
    X(int, FPDFClipPath_CountPaths, (void *))                                  \
    X(int, FPDFClipPath_CountPathSegments, (void *, int))                      \
    X(void *, FPDFClipPath_GetPathSegment, (void *, int, int))                 \
    X(int, FPDFPathSegment_GetPoint, (void *, float *, float *))               \
    X(int, FPDFPathSegment_GetType, (void *))                                  \
    X(int, FPDFPathSegment_GetClose, (void *))                                 \
    X(int, FPDFFormObj_CountObjects, (void *))                                 \
    X(void *, FPDFFormObj_GetObject, (void *, unsigned long))                  \
    X(void *, FPDFImageObj_GetBitmap, (void *))                                \
    X(int, FPDFBitmap_GetWidth, (void *))                                      \
    X(int, FPDFBitmap_GetHeight, (void *))                                     \
    X(int, FPDFBitmap_GetStride, (void *))                                     \
    X(int, FPDFBitmap_GetFormat, (void *))                                     \
    X(void *, FPDFBitmap_GetBuffer, (void *))                                  \
    X(void, FPDFBitmap_Destroy, (void *))                                      \
    X(int, FPDFImageObj_GetImagePixelSize,                                     \
      (void *, unsigned int *, unsigned int *))

typedef struct {
    void *library; /* Owned by bp_open and bp_close. */
    /* ASCII name of the layers that are switched off. The caller sets it after
     * bp_open and keeps the bytes. Nothing is hidden without a name. */
    const uint8_t *hidden;
    size_t hidden_len;
    /* Work left for the whole document. bp_open sets all three. */
    uint64_t clip_words_left;
    uint64_t mark_words_left;
    uint64_t rule_words_left;
    /* The mark last found not to hide its object, for each nesting depth of the
     * current page. Neighbouring objects share the marks around them. */
    void *plain_marks[BP_MARK_DEPTH];
#define BP_DECLARE_FUNCTION(result, name, parameters)                          \
    result(BP_PDFIUM_CALL *name) parameters;
    BP_PDFIUM_FUNCTIONS(BP_DECLARE_FUNCTION)
#undef BP_DECLARE_FUNCTION
} BpApi;

/*
 * Acquires the process-wide lock shared by every PDFium entry point. Hold it
 * from before bp_open until after bp_close. Returns 1 on success and 0 on
 * failure, in which case the lock is not held. The lock is not recursive.
 */
int bp_lock_library(void);

/* Releases the lock. Call once after each successful bp_lock_library. */
void bp_unlock_library(void);

/*
 * Loads the PDFium library that sits beside the running executable and
 * resolves every function. Returns 1 on success. Returns 0 on any failure and
 * leaves *api zeroed with nothing loaded. The previous contents of *api are
 * ignored, so close an open api before reusing it. The caller is responsible
 * for FPDF_InitLibrary. Calls must hold the library lock.
 */
int bp_open(BpApi *api);

/*
 * Unloads the library and zeroes *api. Call FPDF_DestroyLibrary first if the
 * library was initialized. Accepts NULL and a zeroed or already closed api.
 */
void bp_close(BpApi *api);

#endif
