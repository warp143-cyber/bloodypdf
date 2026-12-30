#ifndef BP_PDFIUM_TEXT_CLIP_H
#define BP_PDFIUM_TEXT_CLIP_H

#include "runtime.h"

/* An axis-aligned box in PDF points, with y pointing up. */
typedef struct {
    double left, bottom, right, top;
} BpBox;

/*
 * Intersects *box with the bounds of every clip path on a page object. The box
 * must be in the object's parent space, as FPDFPageObj_GetBounds reports it,
 * before any outer form matrix is applied.
 *
 * Returns 1 if some of the box may be visible and stores the intersection.
 * Returns 0 if the box is fully clipped, -3 if the clip exceeds the work limit
 * and -4 if the arguments or the clip data are malformed. *box changes only
 * when the result is 1. An object without clip paths leaves it unchanged.
 *
 * Each call charges its clip paths and the segments it reads to
 * api->clip_words_left, which bp_open resets. The result is also -3 once that
 * budget cannot cover the next charge. An object without clip paths is free.
 *
 * Bounds include curve control points, so a clip that is not a rectangle may
 * keep hidden content but never drops visible content. PDFium does not expose
 * text used as a clip, so that is not applied.
 */
int bp_clip(BpApi *api, void *object, BpBox *box);

#endif
