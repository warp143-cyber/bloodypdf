#include "clip.h"
#include "objects.h"
#include "runtime.h"

#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

enum {
    READ_OK = 0,
    READ_NO_RUNTIME = -1,
    READ_BAD_DOCUMENT = -2,
    READ_LIMIT = -3,
    READ_FAILED = -4
};

enum {
    /* The reader takes files of up to 128 MiB. Marking the hidden layers then
     * adds an update in memory, which needs the rest. */
    MAX_INPUT_BYTES = 192 * 1024 * 1024,
    MAX_PAGES = 10000,
    MAX_GLYPHS = 1000000,
    MAX_IMAGES = 100000,
    /* Bounds work on hidden and cropped characters that are never emitted. */
    MAX_SCANNED_CHARS = 8 * MAX_GLYPHS,
    /* Bounds the search for text objects, over the whole document. */
    MAX_SCANNED_OBJECTS = 8 * MAX_GLYPHS,
    MAX_PAGE_TEXT_OBJECTS = MAX_GLYPHS,
    MAX_FORM_DEPTH = 64,
    MAX_MILLIPOINTS = 100000000,
    MAX_RULES = 100000,
    /* Bounds the search for what lies over and under invisible text. */
    MAX_COMPARISONS = 200000000
};

enum { RENDER_INVISIBLE = 3, RENDER_CLIP = 7 };

/* PDFium stores this scalar in place of a hyphen that splits a word. */
enum { HYPHEN_SENTINEL = 2 };

/* FPDF_PAGEOBJ values. */
enum { OBJECT_TEXT = 1, OBJECT_FORM = 5 };

/* Far beyond any page, even after a form scales it down by a million. */
static const double UNCLIPPED = 1e12;
static const double QUARTER_TURN = 1.57079632679489661923;

/* Offsets within the fixed words that precede the glyphs of each page. */
enum {
    PAGE_WIDTH,
    PAGE_HEIGHT,
    PAGE_PAINTED,
    PAGE_ANNOTATIONS,
    PAGE_GLYPHS,
    PAGE_IMAGES,
    PAGE_RULES,
    PAGE_UNREAD_SCAN,
    PAGE_WORDS
};

typedef struct {
    int64_t *out;
    size_t cap;
    size_t len; /* Words required so far, which may exceed cap. */
} Writer;

typedef struct {
    BpApi *api;
    Writer writer;
    int64_t scanned;
    int64_t scanned_objects;
    int64_t glyphs;
    int64_t images;
    int64_t rules;
    int64_t comparisons;
} Reader;

typedef struct {
    double a, b, c, d, e, f;
} Transform;

typedef struct {
    void *handle;
    void *text;
    int width;
    int height;
    int rotation;         /* Quarter turns clockwise. */
    Transform to_display; /* Within about a thousandth of a point. */
    BpMarks marks;
    int unread_scan; /* Scanned text is left out for lack of comparisons. */
} Page;

typedef struct {
    int left, top, right, bottom;
} Rect;

/* The coordinate space of a page or form and the page area it can paint. */
typedef struct {
    Transform to_page;
    BpBox box; /* In page space, meaningful only when visible. */
    int visible;
} Space;

typedef struct {
    void *object;
    BpBox box;         /* In page space, meaningful only when visible. */
    BpBox bounds;      /* The part of the text inside box, also if invisible. */
    double font_scale; /* Font units to page units, zero unless read. */
    int visible;       /* Some of the object may be painted, or is kept. */
    int invisible;     /* Drawn without paint, as over a scanned image. */
} TextClip;

/* Page text clips in document order until sorted for glyph lookup. */
typedef struct {
    TextClip *items;
    size_t count;
    size_t cap;
} ClipTable;

/* What has happened since the last visible character of the page. */
typedef struct {
    int follows_text;    /* A visible character precedes the gap. */
    int hidden;          /* The gap contains a hidden character. */
    unsigned separators; /* Kinds of generated whitespace emitted. */
    size_t len;          /* Writer length where the gap starts. */
    int64_t glyphs;      /* Glyph count where the gap starts. */
} Gap;

typedef struct {
    const Page *page;
    ClipTable clips;
    const TextClip *current; /* Clip of the latest text object, or NULL. */
    Gap gap;
} TextScan;

static void put_at(Writer *writer, size_t index, int64_t value)
{
    if (index < writer->cap)
        writer->out[index] = value;
}

static void put(Writer *writer, int64_t value)
{
    put_at(writer, writer->len, value);
    writer->len++;
}

static int to_millipoints(double points, int *out)
{
    if (!isfinite(points) || points < 0.0)
        return READ_FAILED;
    double scaled = points * 1000.0 + 0.5;
    if (scaled >= (double)MAX_MILLIPOINTS + 1.0)
        return READ_LIMIT;
    *out = (int)scaled;
    return READ_OK;
}

static int is_whitespace(uint32_t scalar)
{
    return (scalar >= 0x09 && scalar <= 0x0D) || scalar == 0x20 ||
           scalar == 0x85 || scalar == 0xA0 || scalar == 0x1680 ||
           (scalar >= 0x2000 && scalar <= 0x200A) || scalar == 0x2028 ||
           scalar == 0x2029 || scalar == 0x202F || scalar == 0x205F ||
           scalar == 0x3000;
}

/*
 * Reads the scalar at index and reports how many text page entries it spans.
 * Windows builds use 16-bit wide characters and can split a scalar in two.
 * PDFium reports zero for a character without a Unicode mapping.
 */
static uint32_t read_scalar(const BpApi *api, void *text, int index, int count,
                            int *span)
{
    uint32_t value = api->FPDFText_GetUnicode(text, index);

    *span = 1;
    if (value >= 0xD800 && value <= 0xDBFF && index + 1 < count) {
        uint32_t low = api->FPDFText_GetUnicode(text, index + 1);
        if (low >= 0xDC00 && low <= 0xDFFF) {
            *span = 2;
            return 0x10000 + ((value - 0xD800) << 10) + (low - 0xDC00);
        }
    }
    if (value == 0 || value > 0x10FFFF || (value >= 0xD800 && value <= 0xDFFF))
        return 0xFFFD;
    return value;
}

/* Replaces the sentinel only where PDFium confirms that it marks a hyphen. */
static int restore_hyphen(const BpApi *api, void *text, int index,
                          uint32_t *scalar)
{
    if (*scalar != HYPHEN_SENTINEL)
        return READ_OK;
    int hyphen = api->FPDFText_IsHyphen(text, index);
    if (hyphen < 0)
        return READ_FAILED;
    if (hyphen)
        *scalar = '-';
    return READ_OK;
}

static void sort_pair(int *low, int *high)
{
    if (*low > *high) {
        int swap = *low;
        *low = *high;
        *high = swap;
    }
}

/* An empty span is a position, so it still counts when it sits on an edge. */
static int span_is_outside(int low, int high, int limit)
{
    if (low == high)
        return high < 0 || low > limit;
    return high <= 0 || low >= limit;
}

static int clamp(int value, int limit)
{
    if (value < 0)
        return 0;
    return value > limit ? limit : value;
}

/* Combines two transforms so that first applies before second. */
static Transform concat(const BpMatrix *first, const Transform *second)
{
    return (Transform){
        .a = first->a * second->a + first->b * second->c,
        .b = first->a * second->b + first->b * second->d,
        .c = first->c * second->a + first->d * second->c,
        .d = first->c * second->b + first->d * second->d,
        .e = first->e * second->a + first->f * second->c + second->e,
        .f = first->e * second->b + first->f * second->d + second->f,
    };
}

static int is_finite_transform(const Transform *t)
{
    return isfinite(t->a) && isfinite(t->b) && isfinite(t->c) &&
           isfinite(t->d) && isfinite(t->e) && isfinite(t->f);
}

/* Returns the axis-aligned bounds of the transformed box. */
static BpBox transform_box(const Transform *t, const BpBox *box)
{
    return (BpBox){
        .left = fmin(t->a * box->left, t->a * box->right) +
                fmin(t->c * box->bottom, t->c * box->top) + t->e,
        .bottom = fmin(t->b * box->left, t->b * box->right) +
                  fmin(t->d * box->bottom, t->d * box->top) + t->f,
        .right = fmax(t->a * box->left, t->a * box->right) +
                 fmax(t->c * box->bottom, t->c * box->top) + t->e,
        .top = fmax(t->b * box->left, t->b * box->right) +
               fmax(t->d * box->bottom, t->d * box->top) + t->f,
    };
}

static BpBox intersect(const BpBox *a, const BpBox *b)
{
    return (BpBox){
        .left = fmax(a->left, b->left),
        .bottom = fmax(a->bottom, b->bottom),
        .right = fmin(a->right, b->right),
        .top = fmin(a->top, b->top),
    };
}

/* An empty span is a position, so it still counts when it sits on an edge. */
static int span_is_clipped(double low, double high, double clip_low,
                           double clip_high)
{
    if (low == high)
        return high < clip_low || low > clip_high;
    return high <= clip_low || low >= clip_high;
}

static int box_is_clipped(const BpBox *box, const BpBox *clip)
{
    return span_is_clipped(box->left, box->right, clip->left, clip->right) ||
           span_is_clipped(box->bottom, box->top, clip->bottom, clip->top);
}

/* Finds the page area in which an object of the given space can paint. */
static int read_object_clip(BpApi *api, void *object, const Space *space,
                            BpBox *box, int *visible)
{
    *box = space->box;
    *visible = space->visible;
    if (!space->visible)
        return READ_OK;

    BpBox local = {-UNCLIPPED, -UNCLIPPED, UNCLIPPED, UNCLIPPED};
    int status = bp_clip(api, object, &local);
    if (status < 0)
        return status == READ_LIMIT ? READ_LIMIT : READ_FAILED;
    if (status == 0) {
        *visible = 0;
        return READ_OK;
    }

    BpBox clip = transform_box(&space->to_page, &local);
    *box = intersect(&space->box, &clip);
    *visible = box->left < box->right && box->bottom < box->top;
    return READ_OK;
}

/*
 * The nominal font size ignores the text matrix and every enclosing form, and
 * these often carry the whole scale. Reads their combined vertical scale.
 */
static int read_font_scale(const BpApi *api, void *object,
                           const Transform *to_page, double *scale)
{
    BpMatrix matrix;

    if (!api->FPDFPageObj_GetMatrix(object, &matrix))
        return READ_FAILED;
    Transform combined = concat(&matrix, to_page);
    *scale = hypot(combined.c, combined.d);
    return isfinite(*scale) ? READ_OK : READ_FAILED;
}

/*
 * Reads the bounds of a text object in page space. Bounds that are not finite
 * prove nothing, so such an object covers the page. It is then never reported
 * as clipped and its characters are checked one by one later.
 */
static int read_text_bounds(const BpApi *api, void *object,
                            const Transform *to_page, BpBox *bounds)
{
    float left, bottom, right, top;

    if (!api->FPDFPageObj_GetBounds(object, &left, &bottom, &right, &top))
        return READ_FAILED;
    *bounds = (BpBox){-UNCLIPPED, -UNCLIPPED, UNCLIPPED, UNCLIPPED};
    if (isfinite(left) && isfinite(bottom) && isfinite(right) &&
        isfinite(top)) {
        BpBox local = {left, bottom, right, top};
        *bounds = transform_box(to_page, &local);
    }
    return READ_OK;
}

/* Completes a clip that so far holds only the area open to the object. */
static int read_text_clip(const BpApi *api, const Transform *to_page,
                          TextClip *clip)
{
    if (!clip->visible)
        return READ_OK;

    int mode = api->FPDFTextObj_GetTextRenderMode(clip->object);
    if (mode < 0)
        return READ_FAILED;
    if (mode == RENDER_CLIP) {
        clip->visible = 0;
        return READ_OK;
    }

    int status =
        read_text_bounds(api, clip->object, to_page, &clip->bounds);
    if (status == READ_OK && box_is_clipped(&clip->bounds, &clip->box)) {
        clip->visible = 0;
        return READ_OK;
    }
    if (status == READ_OK)
        status = read_font_scale(api, clip->object, to_page, &clip->font_scale);
    if (mode == RENDER_INVISIBLE) {
        /* It stays hidden until it proves to describe a scanned image. */
        clip->visible = 0;
        clip->invisible = status == READ_OK && clip->bounds.right < UNCLIPPED;
        status = READ_OK;
    }
    clip->bounds = intersect(&clip->bounds, &clip->box);
    return status;
}

static int add_clip(ClipTable *table, const TextClip *clip)
{
    if (table->count >= MAX_PAGE_TEXT_OBJECTS)
        return READ_LIMIT;
    if (table->count == table->cap) {
        size_t cap = table->cap ? table->cap * 2 : 64;
        TextClip *items = realloc(table->items, cap * sizeof *items);
        if (!items)
            return READ_FAILED;
        table->items = items;
        table->cap = cap;
    }
    table->items[table->count++] = *clip;
    return READ_OK;
}

/*
 * Records the clip of every text object below holder, which is the page at
 * depth zero and a form object otherwise. Clip paths use the coordinates of
 * their own form while character boxes use those of the page.
 */
static int collect_clips(Reader *reader, void *holder, int depth,
                         const Space *space, ClipTable *table)
{
    BpApi *api = reader->api;

    if (depth > MAX_FORM_DEPTH)
        return READ_LIMIT;
    int count = depth == 0 ? api->FPDFPage_CountObjects(holder)
                           : api->FPDFFormObj_CountObjects(holder);
    if (count < 0)
        return READ_FAILED;
    if (count > MAX_SCANNED_OBJECTS - reader->scanned_objects)
        return READ_LIMIT;
    reader->scanned_objects += count;

    for (int index = 0; index < count; index++) {
        void *object =
            depth == 0
                ? api->FPDFPage_GetObject(holder, index)
                : api->FPDFFormObj_GetObject(holder, (unsigned long)index);
        if (!object)
            return READ_FAILED;
        int type = api->FPDFPageObj_GetType(object);
        if (type != OBJECT_TEXT && type != OBJECT_FORM)
            continue;

        BpBox box;
        int visible;
        int hidden = bp_hidden_layer(api, object);
        if (hidden < 0)
            return READ_LIMIT;
        Space own = *space;
        /* The text page is built from every object, so none can be skipped. */
        own.visible = own.visible && !hidden;
        int status = read_object_clip(api, object, &own, &box, &visible);
        if (status != READ_OK)
            return status;

        if (type == OBJECT_TEXT) {
            TextClip clip = {.object = object, .box = box, .visible = visible};
            status = read_text_clip(api, &space->to_page, &clip);
            if (status == READ_OK)
                status = add_clip(table, &clip);
        } else {
            BpMatrix matrix;
            if (!api->FPDFPageObj_GetMatrix(object, &matrix))
                return READ_FAILED;
            Space inner = {concat(&matrix, &space->to_page), box, visible};
            if (!is_finite_transform(&inner.to_page))
                return READ_FAILED;
            status = collect_clips(reader, object, depth + 1, &inner, table);
        }
        if (status != READ_OK)
            return status;
    }
    return READ_OK;
}

static int compare_clips(const void *left, const void *right)
{
    uintptr_t a = (uintptr_t)((const TextClip *)left)->object;
    uintptr_t b = (uintptr_t)((const TextClip *)right)->object;

    return (a > b) - (a < b);
}

/* The caller must free table->items, even after a failure. */
static int read_clips(Reader *reader, const Page *page, ClipTable *table)
{
    const Space space = {
        .to_page = {.a = 1.0, .d = 1.0},
        .box = {-UNCLIPPED, -UNCLIPPED, UNCLIPPED, UNCLIPPED},
        .visible = 1,
    };
    return collect_clips(reader, page->handle, 0, &space, table);
}

/* Maps a page box to sorted display coordinates without cropping it. */
static int to_display_rect(const BpApi *api, const Page *page, const BpBox *box,
                           Rect *rect)
{
    if (!api->FPDF_PageToDevice(page->handle, 0, 0, page->width, page->height,
                                0, box->left, box->top, &rect->left,
                                &rect->top) ||
        !api->FPDF_PageToDevice(page->handle, 0, 0, page->width, page->height,
                                0, box->right, box->bottom, &rect->right,
                                &rect->bottom))
        return READ_FAILED;
    sort_pair(&rect->left, &rect->right);
    sort_pair(&rect->top, &rect->bottom);
    return READ_OK;
}

static double box_area(const BpBox *box)
{
    return fmax(box->right - box->left, 0.0) *
           fmax(box->top - box->bottom, 0.0);
}

/* Tells whether the centre of a box, in page space, lies in a visible image. */
static int read_is_over_image(Reader *reader, const Page *page,
                              const BpBox *box, int *over)
{
    const BpWords *images = &page->marks.images;
    Rect rect;

    *over = 0;
    int status = to_display_rect(reader->api, page, box, &rect);
    if (status != READ_OK)
        return status;
    double x = ((double)rect.left + rect.right) / 2.0;
    double y = ((double)rect.top + rect.bottom) / 2.0;

    for (size_t at = 0; at < images->count && !*over; at += BP_IMAGE_WORDS) {
        const int64_t *image = images->words + at + 1;
        if (++reader->comparisons > MAX_COMPARISONS)
            return READ_OK;
        *over = x >= (double)image[0] && x <= (double)image[2] &&
                y >= (double)image[1] && y <= (double)image[3];
    }
    return READ_OK;
}

/*
 * Tells whether painted text shares at least half of the smaller of the two
 * boxes. This also matches a line against the words that repeat it.
 */
static int is_painted_over(Reader *reader, const BpBox *box,
                           const BpBox *painted, size_t count)
{
    double area = box_area(box);

    for (size_t index = 0; index < count; index++) {
        if (++reader->comparisons > MAX_COMPARISONS)
            return 1;
        BpBox shared = intersect(box, &painted[index]);
        double overlap = box_area(&shared);
        if (overlap > 0.0 &&
            overlap * 2.0 >= fmin(area, box_area(&painted[index])))
            return 1;
    }
    return 0;
}

/*
 * Tools that recognize scanned text store it as invisible text over the image.
 * Keeps such text unless painted text already covers the place. Any other
 * invisible text stays hidden. Text that is left once the comparisons are used
 * up stays hidden too, which the page then reports.
 */
static int keep_scanned_text(Reader *reader, Page *page, ClipTable *table)
{
    size_t invisible = 0;
    size_t count = 0;

    for (size_t index = 0; index < table->count; index++)
        invisible += (size_t)table->items[index].invisible;
    if (invisible == 0 || page->marks.images.count == 0)
        return READ_OK;

    BpBox *painted = malloc(table->count * sizeof *painted);
    if (!painted)
        return READ_FAILED;
    for (size_t index = 0; index < table->count; index++) {
        if (table->items[index].visible)
            painted[count++] = table->items[index].bounds;
    }

    int status = READ_OK;
    for (size_t index = 0; index < table->count && status == READ_OK; index++) {
        TextClip *clip = &table->items[index];
        int over;
        if (!clip->invisible || box_area(&clip->bounds) <= 0.0)
            continue;
        if (reader->comparisons <= MAX_COMPARISONS) {
            status = read_is_over_image(reader, page, &clip->bounds, &over);
            if (status == READ_OK && over)
                clip->visible =
                    !is_painted_over(reader, &clip->bounds, painted, count);
        }
        if (reader->comparisons > MAX_COMPARISONS) {
            page->unread_scan = 1;
            break;
        }
    }
    free(painted);
    return status;
}

/*
 * PDFium keeps only the first of several identical text objects at the same
 * position, even when that one is never painted. Deactivating unpainted text
 * before the text page is built lets a painted duplicate take its place. This
 * changes only the loaded page and never the document bytes.
 */
static int deactivate_hidden_text(const BpApi *api, const ClipTable *table)
{
    for (size_t index = 0; index < table->count; index++) {
        const TextClip *clip = &table->items[index];
        if (!clip->visible && !api->FPDFPageObj_SetIsActive(clip->object, 0))
            return READ_FAILED;
    }
    return READ_OK;
}

/* Characters of one object are usually adjacent, so most lookups are free. */
static const TextClip *find_clip(TextScan *scan, void *object)
{
    if (scan->current && scan->current->object == object)
        return scan->current;
    if (scan->clips.count == 0)
        return NULL;

    TextClip key = {.object = object};
    scan->current = bsearch(&key, scan->clips.items, scan->clips.count,
                            sizeof key, compare_clips);
    return scan->current;
}

static int read_char_box(const BpApi *api, void *text, int index, BpBox *box)
{
    double left, right, bottom, top;

    if (!api->FPDFText_GetCharBox(text, index, &left, &right, &bottom, &top))
        return READ_FAILED;
    if (!isfinite(left) || !isfinite(right) || !isfinite(bottom) ||
        !isfinite(top))
        return READ_FAILED;
    *box = (BpBox){
        .left = fmin(left, right),
        .bottom = fmin(bottom, top),
        .right = fmax(left, right),
        .top = fmax(bottom, top),
    };
    return READ_OK;
}

/* Measures the page transform once, which saves two calls per character. */
static int read_page_transform(const BpApi *api, Page *page)
{
    static const double SPAN = 10000.0;
    int x[3], y[3];

    for (int i = 0; i < 3; i++) {
        if (!api->FPDF_PageToDevice(page->handle, 0, 0, page->width,
                                    page->height, 0, i == 1 ? SPAN : 0.0,
                                    i == 2 ? SPAN : 0.0, &x[i], &y[i]))
            return READ_FAILED;
    }
    page->to_display = (Transform){
        .a = ((double)x[1] - x[0]) / SPAN,
        .b = ((double)y[1] - y[0]) / SPAN,
        .c = ((double)x[2] - x[0]) / SPAN,
        .d = ((double)y[2] - y[0]) / SPAN,
        .e = x[0],
        .f = y[0],
    };
    return READ_OK;
}

static int to_cropped(double value, int limit)
{
    return (int)(fmin(fmax(value, 0.0), limit) + 0.5);
}

/*
 * Reads how far the pen moves over a character, which includes the blank space
 * beside its ink. Returns an empty box where PDFium does not know.
 */
static Rect read_advance(const BpApi *api, const Page *page, int index)
{
    BpRectF loose;

    if (!api->FPDFText_GetLooseCharBox(page->text, index, &loose) ||
        !isfinite(loose.left) || !isfinite(loose.top) ||
        !isfinite(loose.right) || !isfinite(loose.bottom))
        return (Rect){0};
    /* Display coordinates grow downwards, so bottom is the smaller one here. */
    BpBox box = {loose.left, loose.bottom, loose.right, loose.top};
    box = transform_box(&page->to_display, &box);
    return (Rect){
        .left = to_cropped(box.left, page->width),
        .top = to_cropped(box.bottom, page->height),
        .right = to_cropped(box.right, page->width),
        .bottom = to_cropped(box.top, page->height),
    };
}

/* Reads the writing direction on the displayed page, in quarter turns
 * clockwise from upright. */
static int read_turn(const BpApi *api, const Page *page, int index)
{
    float angle = api->FPDFText_GetCharAngle(page->text, index);

    /* PDFium reports a clockwise angle from 0 to a full turn. */
    if (!(angle >= 0.0f && angle < 7.0f))
        angle = 0.0f;
    return ((int)lround(angle / QUARTER_TURN) + page->rotation) & 3;
}

/* Generated characters have no text object or clip and keep the raw size. */
static int read_font_size(const BpApi *api, void *text, int index,
                          const TextClip *clip, int *size)
{
    double points = fabs(api->FPDFText_GetFontSize(text, index));

    if (clip)
        points *= clip->font_scale;
    return to_millipoints(points, size);
}

static void start_gap(Gap *gap, const Reader *reader, int follows_text)
{
    *gap = (Gap){
        .follows_text = follows_text,
        .len = reader->writer.len,
        .glyphs = reader->glyphs,
    };
}

/*
 * PDFium generates whitespace around hidden text too. Once a gap contains
 * hidden text, only one separator of each kind may join the visible text on
 * either side, and none may appear before the first visible character.
 */
static int keep_separator(Gap *gap, uint32_t scalar)
{
    unsigned kind = scalar == ' '    ? 1u
                    : scalar == '\r' ? 2u
                    : scalar == '\n' ? 4u
                                     : 8u;

    if (gap->hidden && (!gap->follows_text || (gap->separators & kind)))
        return 0;
    gap->separators |= kind;
    return 1;
}

/* Drops whitespace that only separated visible text from hidden text. */
static void finish_gap(Reader *reader, const Gap *gap)
{
    if (gap->hidden) {
        reader->writer.len = gap->len;
        reader->glyphs = gap->glyphs;
    }
}

/* Emits one character unless it is hidden, clipped or outside the page. */
static int read_glyph(Reader *reader, TextScan *scan, int index,
                      uint32_t scalar)
{
    const BpApi *api = reader->api;
    const Page *page = scan->page;
    void *object = api->FPDFText_GetTextObject(page->text, index);
    const TextClip *clip = NULL;

    if (object) {
        clip = find_clip(scan, object);
        if (!clip)
            return READ_FAILED;
        if (!clip->visible) {
            scan->gap.hidden = 1;
            return READ_OK;
        }
    }

    BpBox box;
    int status = read_char_box(api, page->text, index, &box);
    if (status != READ_OK)
        return status;
    if (clip) {
        if (box_is_clipped(&box, &clip->box)) {
            scan->gap.hidden = 1;
            return READ_OK;
        }
        box = intersect(&box, &clip->box);
    }

    Rect rect;
    status = to_display_rect(api, page, &box, &rect);
    if (status != READ_OK)
        return status;

    int generated_space = !object && is_whitespace(scalar);
    if (generated_space) {
        if (!keep_separator(&scan->gap, scalar))
            return READ_OK;
    } else if (span_is_outside(rect.left, rect.right, page->width) ||
               span_is_outside(rect.top, rect.bottom, page->height)) {
        scan->gap.hidden = 1;
        return READ_OK;
    }

    int size;
    status = read_font_size(api, page->text, index, clip, &size);
    if (status != READ_OK)
        return status;
    /* Generated characters have no direction or advance. */
    Rect advance = object ? read_advance(api, page, index) : (Rect){0};
    if (reader->glyphs >= MAX_GLYPHS)
        return READ_LIMIT;
    reader->glyphs++;

    Writer *writer = &reader->writer;
    put(writer, scalar);
    put(writer, clamp(rect.left, page->width));
    put(writer, clamp(rect.top, page->height));
    put(writer, clamp(rect.right, page->width));
    put(writer, clamp(rect.bottom, page->height));
    put(writer, size);
    put(writer, object ? read_turn(api, page, index) : 0);
    put(writer, advance.left);
    put(writer, advance.top);
    put(writer, advance.right);
    put(writer, advance.bottom);
    if (!generated_space)
        start_gap(&scan->gap, reader, 1);
    return READ_OK;
}

static int scan_glyphs(Reader *reader, TextScan *scan, int count)
{
    void *text = scan->page->text;
    int span;

    start_gap(&scan->gap, reader, 0);
    for (int index = 0; index < count; index += span) {
        uint32_t scalar = read_scalar(reader->api, text, index, count, &span);
        int status = restore_hyphen(reader->api, text, index, &scalar);
        if (status == READ_OK)
            status = read_glyph(reader, scan, index, scalar);
        if (status != READ_OK)
            return status;
    }
    finish_gap(reader, &scan->gap);
    return READ_OK;
}

static int read_glyphs(Reader *reader, TextScan *scan)
{
    int count = reader->api->FPDFText_CountChars(scan->page->text);

    if (count < 0)
        return READ_FAILED;
    if (count > MAX_SCANNED_CHARS - reader->scanned)
        return READ_LIMIT;
    reader->scanned += count;
    return scan_glyphs(reader, scan, count);
}

/* Unpainted text must be inactive before PDFium builds the text page. */
static int read_text(Reader *reader, Page *page)
{
    const BpApi *api = reader->api;
    TextScan scan = {.page = page};
    int status = read_clips(reader, page, &scan.clips);

    /* Spend the comparison budget in document order. Object addresses can
     * change between sizing the output and filling it on a second read. */
    if (status == READ_OK)
        status = keep_scanned_text(reader, page, &scan.clips);
    if (status == READ_OK)
        status = deactivate_hidden_text(api, &scan.clips);
    if (status == READ_OK) {
        /* Only find_clip needs address order for its binary search. */
        if (scan.clips.count > 1)
            qsort(scan.clips.items, scan.clips.count, sizeof *scan.clips.items,
                  compare_clips);
        page->text = api->FPDFText_LoadPage(page->handle);
        if (page->text) {
            status = read_glyphs(reader, &scan);
            api->FPDFText_ClosePage(page->text);
            page->text = NULL;
        } else {
            status = READ_FAILED;
        }
    }
    free(scan.clips.items);
    return status;
}

/* Finds the images and ruled lines, which the text is later compared with. */
static int read_marks(Reader *reader, Page *page)
{
    page->marks.rule_limit = (int)(MAX_RULES - reader->rules);
    int count = bp_objects(reader->api, page->handle, page->width, page->height,
                           &page->marks, NULL, 0);

    if (count < 0)
        return count == READ_LIMIT ? READ_LIMIT : READ_FAILED;
    if (count > MAX_IMAGES - reader->images)
        return READ_LIMIT;
    reader->images += count;
    reader->rules += (int64_t)(page->marks.rules.count / BP_RULE_WORDS);
    return READ_OK;
}

static void put_words(Writer *writer, const BpWords *list)
{
    for (size_t index = 0; index < list->count; index++)
        put(writer, list->words[index]);
}

/* The caller must free the words of page->marks, even after a failure. */
static int read_page_content(Reader *reader, Page *page)
{
    const BpApi *api = reader->api;
    int status =
        to_millipoints(api->FPDF_GetPageWidthF(page->handle), &page->width);

    if (status == READ_OK)
        status = to_millipoints(api->FPDF_GetPageHeightF(page->handle),
                                &page->height);
    if (status != READ_OK)
        return status;
    if (page->width == 0 || page->height == 0)
        return READ_FAILED;

    int annotations = api->FPDFPage_GetAnnotCount(page->handle);
    if (annotations < 0)
        return READ_FAILED;

    page->rotation = api->FPDFPage_GetRotation(page->handle) & 3;
    status = read_page_transform(api, page);
    if (status != READ_OK)
        return status;

    Writer *writer = &reader->writer;
    size_t header = writer->len;
    int64_t glyphs_before = reader->glyphs;

    /* The remaining header words are known only after the content is read. */
    writer->len += PAGE_WORDS;

    status = read_marks(reader, page);
    if (status == READ_OK)
        status = read_text(reader, page);
    if (status != READ_OK)
        return status;

    const BpMarks *marks = &page->marks;
    put_words(writer, &marks->images);
    put_words(writer, &marks->rules);
    put_at(writer, header + PAGE_WIDTH, page->width);
    put_at(writer, header + PAGE_HEIGHT, page->height);
    put_at(writer, header + PAGE_PAINTED, marks->painted);
    put_at(writer, header + PAGE_ANNOTATIONS, annotations);
    put_at(writer, header + PAGE_GLYPHS, reader->glyphs - glyphs_before);
    put_at(writer, header + PAGE_IMAGES,
           (int64_t)(marks->images.count / BP_IMAGE_WORDS));
    put_at(writer, header + PAGE_RULES,
           (int64_t)(marks->rules.count / BP_RULE_WORDS));
    put_at(writer, header + PAGE_UNREAD_SCAN, page->unread_scan);
    return READ_OK;
}

static int read_document(Reader *reader, void *document)
{
    const BpApi *api = reader->api;
    int count = api->FPDF_GetPageCount(document);

    if (count < 1)
        return READ_BAD_DOCUMENT;
    if (count > MAX_PAGES)
        return READ_LIMIT;
    put(&reader->writer, count);

    for (int index = 0; index < count; index++) {
        Page page = {0};
        page.handle = api->FPDF_LoadPage(document, index);
        if (!page.handle)
            return READ_FAILED;
        int status = read_page_content(reader, &page);
        free(page.marks.images.words);
        free(page.marks.rules.words);
        api->FPDF_ClosePage(page.handle);
        if (status != READ_OK)
            return status;
    }
    return READ_OK;
}

/* The caller must hold the library lock. */
static int64_t read_with_runtime(const uint8_t *data, size_t len,
                                 const uint8_t *hidden, size_t hidden_len,
                                 int64_t *out, size_t cap)
{
    BpApi api;

    memset(&api, 0, sizeof api);
    if (bp_open(&api) <= 0)
        return READ_NO_RUNTIME;
    api.hidden = hidden;
    api.hidden_len = hidden_len;

    Reader reader = {.api = &api, .writer = {.out = out, .cap = cap}};
    int status = READ_BAD_DOCUMENT;

    api.FPDF_InitLibrary();
    void *document = api.FPDF_LoadMemDocument64(data, len, NULL);
    if (document) {
        status = read_document(&reader, document);
        api.FPDF_CloseDocument(document);
    }
    api.FPDF_DestroyLibrary();
    bp_close(&api);

    return status == READ_OK ? (int64_t)reader.writer.len : status;
}

/*
 * Returns the word count the document needs, even when it exceeds cap, or a
 * negative status. The output is complete only when the result fits in cap.
 * Content on layers with the hidden name is left out. An empty name hides none.
 */
int64_t bp_read_facts(const uint8_t *data, size_t len, const uint8_t *hidden,
                      size_t hidden_len, int64_t *out, size_t cap)
{
    if (!data || len == 0)
        return READ_BAD_DOCUMENT;
    if (len > MAX_INPUT_BYTES)
        return READ_LIMIT;
    if (hidden_len > BP_HIDDEN_NAME_MAX || (!hidden && hidden_len > 0))
        return READ_FAILED;
    if (!out)
        cap = 0;
    if (!bp_lock_library())
        return READ_FAILED;

    int64_t result = read_with_runtime(data, len, hidden, hidden_len, out, cap);
    bp_unlock_library();
    return result;
}
