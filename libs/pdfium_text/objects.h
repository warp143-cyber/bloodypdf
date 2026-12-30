#ifndef BP_PDFIUM_TEXT_OBJECTS_H
#define BP_PDFIUM_TEXT_OBJECTS_H

#include <stddef.h>
#include <stdint.h>

#include "runtime.h"

enum { BP_IMAGE_WORDS = 5, BP_RULE_WORDS = 4, BP_HIDDEN_NAME_MAX = 63 };

/* A growing list of words. Zero it before use and free words afterwards. */
typedef struct {
    int64_t *words;
    size_t count;
    size_t cap;
} BpWords;

/*
 * The marks of one page. Boxes are left, top, right and bottom in thousandths
 * of a point on the displayed page.
 *
 * Each image is five words, namely its one-based ordinal and its box. Each rule
 * is the four word box of one straight horizontal or vertical line.
 */
typedef struct {
    BpWords images;
    BpWords rules;
    int rule_limit; /* Set by the caller. Later lines are left out. */
    int painted;    /* The page has a path, shading or unknown object. */
} BpMarks;

/*
 * Finds visible image placements and ruled lines on a loaded page in object
 * traversal order, including those inside nested forms. Objects on a hidden
 * layer count as absent.
 *
 * width and height are the displayed page size in thousandths of a point.
 * marks may be NULL to count the images only.
 *
 * When wanted is not NULL it receives the image object with the given ordinal,
 * or NULL if there is none or the call fails. The page keeps ownership.
 *
 * Returns the image count, -3 when a limit is exceeded, or -4 when the
 * arguments or page objects are invalid. A line that cannot be read or that
 * passes a limit is left out and never fails the page.
 */
int bp_objects(BpApi *api, void *page, int width, int height, BpMarks *marks,
               void **wanted, int ordinal);

/*
 * Tells whether an object belongs to a layer that is switched off. Before the
 * bytes reach PDFium, the property dictionary of each such layer is given the
 * name in api->hidden. Returns 1 or 0, or -3 once the document has more marks
 * than api->mark_words_left covers. Call bp_objects first on each page.
 */
int bp_hidden_layer(BpApi *api, void *object);

#endif
