/* Applies the clip paths of a PDFium page object to a bounding box. */

#include "clip.h"

#include <math.h>
#include <stdint.h>

/* Work limits for one object. The segment limit covers all of its paths. */
#define BP_CLIP_MAX_PATHS 1024
#define BP_CLIP_MAX_SEGMENTS 65536

enum {
    BP_CLIP_HIDDEN = 0,
    BP_CLIP_VISIBLE = 1,
    BP_CLIP_LIMIT = -3,
    BP_CLIP_MALFORMED = -4
};

/* Values of FPDF_SEGMENT_LINETO, FPDF_SEGMENT_BEZIERTO, FPDF_SEGMENT_MOVETO. */
enum {
    BP_SEGMENT_LINETO = 0,
    BP_SEGMENT_BEZIERTO = 1,
    BP_SEGMENT_MOVETO = 2
};

static int valid_box(const BpBox *box)
{
    return isfinite(box->left) && isfinite(box->bottom) &&
           isfinite(box->right) && isfinite(box->top) &&
           box->left <= box->right && box->bottom <= box->top;
}

static int read_point(BpApi *api, void *segment, float *x, float *y)
{
    if (segment == NULL) {
        return 0;
    }
    int type = api->FPDFPathSegment_GetType(segment);
    if (type != BP_SEGMENT_LINETO && type != BP_SEGMENT_BEZIERTO &&
        type != BP_SEGMENT_MOVETO) {
        return 0;
    }
    return api->FPDFPathSegment_GetPoint(segment, x, y) && isfinite(*x) &&
           isfinite(*y);
}

/*
 * Bounds a path with at least one segment. PDFium stores each curve as three
 * segments, one per control point and one for the end point, and a curve never
 * leaves the hull of its points.
 */
static int path_bounds(BpApi *api, void *clip, int path, int segments,
                       BpBox *bounds)
{
    for (int i = 0; i < segments; i++) {
        void *segment = api->FPDFClipPath_GetPathSegment(clip, path, i);
        float x;
        float y;
        if (!read_point(api, segment, &x, &y)) {
            return 0;
        }
        if (i == 0) {
            *bounds = (BpBox){x, y, x, y};
            continue;
        }
        bounds->left = fmin(bounds->left, x);
        bounds->bottom = fmin(bounds->bottom, y);
        bounds->right = fmax(bounds->right, x);
        bounds->top = fmax(bounds->top, y);
    }
    return 1;
}

/* Returns 0 if the clip has no area or only touches the edge of the box. */
static int intersect(BpBox *box, const BpBox *clip)
{
    if (clip->left >= clip->right || clip->bottom >= clip->top ||
        clip->left >= box->right || clip->right <= box->left ||
        clip->bottom >= box->top || clip->top <= box->bottom) {
        return 0;
    }
    box->left = fmax(box->left, clip->left);
    box->bottom = fmax(box->bottom, clip->bottom);
    box->right = fmin(box->right, clip->right);
    box->top = fmin(box->top, clip->top);
    return 1;
}

/*
 * Takes work from the budget shared by every object of the document. Returns 0
 * and leaves the budget unchanged if too little remains.
 */
static int charge(BpApi *api, int words)
{
    uint64_t cost = (uint64_t)words;
    if (cost > api->clip_words_left) {
        return 0;
    }
    api->clip_words_left -= cost;
    return 1;
}

int bp_clip(BpApi *api, void *object, BpBox *box)
{
    if (api == NULL || object == NULL || box == NULL || !valid_box(box)) {
        return BP_CLIP_MALFORMED;
    }
    void *clip = api->FPDFPageObj_GetClipPath(object);
    if (clip == NULL) {
        return BP_CLIP_VISIBLE;
    }
    int paths = api->FPDFClipPath_CountPaths(clip);
    /* PDFium reports -1 for the clip handle of an object without a clip. */
    if (paths == 0 || paths == -1) {
        return BP_CLIP_VISIBLE;
    }
    if (paths < 0) {
        return BP_CLIP_MALFORMED;
    }
    if (paths > BP_CLIP_MAX_PATHS || !charge(api, paths)) {
        return BP_CLIP_LIMIT;
    }

    BpBox visible = *box;
    int remaining = BP_CLIP_MAX_SEGMENTS;
    for (int path = 0; path < paths; path++) {
        int segments = api->FPDFClipPath_CountPathSegments(clip, path);
        if (segments < 0) {
            return BP_CLIP_MALFORMED;
        }
        /* An empty clip path encloses nothing. */
        if (segments == 0) {
            return BP_CLIP_HIDDEN;
        }
        if (segments > remaining || !charge(api, segments)) {
            return BP_CLIP_LIMIT;
        }
        remaining -= segments;

        BpBox bounds;
        if (!path_bounds(api, clip, path, segments, &bounds)) {
            return BP_CLIP_MALFORMED;
        }
        if (!intersect(&visible, &bounds)) {
            return BP_CLIP_HIDDEN;
        }
    }
    *box = visible;
    return BP_CLIP_VISIBLE;
}
