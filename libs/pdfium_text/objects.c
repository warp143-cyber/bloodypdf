#include "objects.h"

#include <float.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "clip.h"

enum {
    ERROR_LIMIT = -3,
    ERROR_EXTRACTION = -4
};

/* Values of FPDF_PAGEOBJ_* in fpdf_edit.h. */
enum {
    OBJECT_TEXT = 1,
    OBJECT_PATH = 2,
    OBJECT_IMAGE = 3,
    OBJECT_FORM = 5
};

/* Values of FPDF_SEGMENT_* in fpdf_edit.h. */
enum { SEGMENT_LINETO = 0, SEGMENT_MOVETO = 2 };

enum {
    MAX_COORDINATE = 100000000,
    MAX_IMAGES = 100000,
    MAX_OBJECTS = 10000000,
    MAX_DEPTH = 64,
    /* A drawing rather than a ruled line or table. */
    MAX_RULED_SEGMENTS = 65536
};

/* Points on the page. A thicker mark is a bar or a shaded area. */
static const double RULE_THICKNESS = 3.0;
/* The thinnest line that is drawn still marks about one pixel. */
static const double HAIRLINE = 0.1;
/* How far a line may lean, in points and as a share of its length. */
static const double MAX_LEAN = 0.5;
static const double MAX_SLOPE = 0.02;

/* Doubles keep precision across nested forms. */
typedef struct {
    double a, b, c, d, e, f;
} Transform;

/* A NULL form denotes the page itself. The clip is in page space. */
typedef struct {
    void *form;
    int next;
    int count;
    Transform to_page;
    BpBox clip;
} Frame;

/* PDFium coordinates are floats, so this box restricts nothing. */
static const BpBox unbounded = {
    .left = -FLT_MAX, .bottom = -FLT_MAX, .right = FLT_MAX, .top = FLT_MAX
};

typedef struct {
    int left, top, right, bottom;
} Box;

/* Applies inner first, then outer. */
static Transform compose(const Transform *outer, const BpMatrix *inner)
{
    Transform result;
    result.a = outer->a * inner->a + outer->c * inner->b;
    result.b = outer->b * inner->a + outer->d * inner->b;
    result.c = outer->a * inner->c + outer->c * inner->d;
    result.d = outer->b * inner->c + outer->d * inner->d;
    result.e = outer->a * inner->e + outer->c * inner->f + outer->e;
    result.f = outer->b * inner->e + outer->d * inner->f + outer->f;
    return result;
}

/* PDFium narrows page coordinates to float, so they must fit. */
static int fits_float(double value)
{
    return isfinite(value) && value >= -FLT_MAX && value <= FLT_MAX;
}

static double smaller(double a, double b)
{
    return a < b ? a : b;
}

static double larger(double a, double b)
{
    return a > b ? a : b;
}

/*
 * Replaces a box with the bounds of its transformed corners. Returns 1, or
 * ERROR_EXTRACTION if a corner does not fit page coordinates.
 */
static int map_box(const Transform *to_page, BpBox *box)
{
    const double corners[4][2] = {
        {box->left, box->bottom}, {box->right, box->bottom},
        {box->right, box->top}, {box->left, box->top}
    };

    for (int i = 0; i < 4; i++) {
        double x = to_page->a * corners[i][0] + to_page->c * corners[i][1]
                   + to_page->e;
        double y = to_page->b * corners[i][0] + to_page->d * corners[i][1]
                   + to_page->f;
        if (!fits_float(x) || !fits_float(y))
            return ERROR_EXTRACTION;

        if (i == 0) {
            *box = (BpBox){.left = x, .bottom = y, .right = x, .top = y};
            continue;
        }
        box->left = smaller(box->left, x);
        box->bottom = smaller(box->bottom, y);
        box->right = larger(box->right, x);
        box->top = larger(box->top, y);
    }
    return 1;
}

/* Returns whether any area remains. An empty box stays empty. */
static int intersect(BpBox *box, const BpBox *clip)
{
    box->left = larger(box->left, clip->left);
    box->bottom = larger(box->bottom, clip->bottom);
    box->right = smaller(box->right, clip->right);
    box->top = smaller(box->top, clip->top);
    return box->left < box->right && box->bottom < box->top;
}

static int is_unbounded(const BpBox *box)
{
    return box->left == unbounded.left && box->bottom == unbounded.bottom
           && box->right == unbounded.right && box->top == unbounded.top;
}

/*
 * Finds the page-space clip for the contents of a form or path. A hidden form
 * yields an empty clip because its contents must still be scanned for marks.
 * Returns 1 or a negative error.
 */
static int object_clip(BpApi *api, void *object, const Frame *parent,
                       BpBox *clip)
{
    *clip = unbounded;
    int status = bp_clip(api, object, clip);
    if (status < 0)
        return status;
    if (status == 0) {
        *clip = (BpBox){0};
        return 1;
    }

    /* Scaling the unbounded box could turn it into a real restriction. */
    if (is_unbounded(clip)) {
        *clip = parent->clip;
        return 1;
    }

    status = map_box(&parent->to_page, clip);
    if (status < 0)
        return status;
    intersect(clip, &parent->clip);
    return 1;
}

/*
 * Maps a page-space box to display coordinates and crops it to the page.
 * Returns 1 if some of it is visible, 0 if not, or a negative error.
 */
static int display_box(const BpApi *api, void *page, const BpBox *bounds,
                       int width, int height, Box *box)
{
    /* All four corners are needed because the page may be rotated. */
    const double corners[4][2] = {
        {bounds->left, bounds->bottom}, {bounds->right, bounds->bottom},
        {bounds->right, bounds->top}, {bounds->left, bounds->top}
    };

    for (int i = 0; i < 4; i++) {
        int device_x, device_y;
        if (!api->FPDF_PageToDevice(page, 0, 0, width, height, 0,
                                    corners[i][0], corners[i][1],
                                    &device_x, &device_y))
            return ERROR_EXTRACTION;

        if (i == 0) {
            *box = (Box){device_x, device_y, device_x, device_y};
            continue;
        }
        if (device_x < box->left)
            box->left = device_x;
        if (device_x > box->right)
            box->right = device_x;
        if (device_y < box->top)
            box->top = device_y;
        if (device_y > box->bottom)
            box->bottom = device_y;
    }

    if (box->left < 0)
        box->left = 0;
    if (box->top < 0)
        box->top = 0;
    if (box->right > width)
        box->right = width;
    if (box->bottom > height)
        box->bottom = height;
    return box->left < box->right && box->top < box->bottom;
}

/*
 * Maps an image to a clipped display box. Returns 1 if visible, 0 if not, or
 * a negative error.
 */
static int image_box(BpApi *api, void *page, void *image, const Frame *frame,
                     int width, int height, Box *box)
{
    float left, bottom, right, top;
    if (!api->FPDFPageObj_GetBounds(image, &left, &bottom, &right, &top))
        return ERROR_EXTRACTION;

    BpBox bounds = {
        .left = left, .bottom = bottom, .right = right, .top = top
    };
    int status = bp_clip(api, image, &bounds);
    if (status <= 0)
        return status;
    status = map_box(&frame->to_page, &bounds);
    if (status < 0)
        return status;
    if (!intersect(&bounds, &frame->clip))
        return 0;
    return display_box(api, page, &bounds, width, height, box);
}

/* Appends words. Returns 0 and changes nothing if memory runs out. */
static int append(BpWords *list, const int64_t *words, size_t count)
{
    if (count > list->cap - list->count) {
        size_t cap = list->cap ? list->cap * 2 : 64;
        int64_t *grown = realloc(list->words, cap * sizeof *grown);
        if (!grown)
            return 0;
        list->words = grown;
        list->cap = cap;
    }
    memcpy(list->words + list->count, words, count * sizeof *words);
    list->count += count;
    return 1;
}

/* Tells whether a UTF-16 string of the given byte length, which counts its
 * final zero, is this ASCII text. */
static int equals_ascii(const uint16_t *text, unsigned long bytes,
                        const uint8_t *wanted, size_t length)
{
    if (bytes != (length + 1) * sizeof *text || text[length] != 0)
        return 0;
    for (size_t i = 0; i < length; i++) {
        if (text[i] != wanted[i])
            return 0;
    }
    return 1;
}

/* Tells whether one mark hides its object, and how much work that took. */
static int read_mark(const BpApi *api, void *mark, uint64_t *cost)
{
    uint16_t text[BP_HIDDEN_NAME_MAX + 1];
    unsigned long bytes = 0;

    *cost = 4;
    if (!api->FPDFPageObjMark_GetName(mark, text, sizeof text, &bytes) ||
        !equals_ascii(text, bytes, (const uint8_t *)"OC", 2))
        return 0;
    bytes = 0;
    if (!api->FPDFPageObjMark_GetParamStringValue(mark, "Name", text,
                                                  sizeof text, &bytes))
        return 0;
    /* PDFium decodes the whole name on every call, so a long one costs. */
    *cost += bytes / 16;
    return equals_ascii(text, bytes, api->hidden, api->hidden_len);
}

int bp_hidden_layer(BpApi *api, void *object)
{
    int count = api->hidden_len ? api->FPDFPageObj_CountMarks(object) : 0;

    for (int i = 0; i < count; i++) {
        void *mark = api->FPDFPageObj_GetMark(object, (unsigned long)i);
        int known = i < BP_MARK_DEPTH && mark == api->plain_marks[i];
        uint64_t cost = 1;

        if (mark && !known && read_mark(api, mark, &cost))
            return 1;
        if (cost > api->mark_words_left)
            return ERROR_LIMIT;
        api->mark_words_left -= cost;
        if (i < BP_MARK_DEPTH)
            api->plain_marks[i] = mark;
    }
    return 0;
}

typedef struct {
    double x, y;
} Point;

/* One path that is being searched for ruled lines. */
typedef struct {
    BpApi *api;
    void *page;
    void *path;
    int width, height;
    int segments;
    int filled, stroked;
    Transform to_page;
    BpBox clip;          /* In page space. */
    double pen_x, pen_y; /* Half the stroke width along each page axis. */
    BpMarks *marks;
} Trace;

/* The part of a path between two moves, in page space. */
typedef struct {
    int end; /* Index after its last segment. */
    BpBox box;
    int rectangle; /* Four sides along the page axes. */
} Subpath;

/* Records a box as a line if it is thin, longer than a dot and visible. */
static void add_rule(const Trace *trace, BpBox box)
{
    double wide = box.right - box.left;
    double tall = box.top - box.bottom;
    double thickness = smaller(wide, tall);

    if (thickness >= RULE_THICKNESS || larger(wide, tall) < 2.0 * thickness ||
        larger(wide, tall) <= 0.0)
        return;
    double grow = larger(HAIRLINE - thickness, 0.0) / 2.0;
    if (wide < tall) {
        box.left -= grow;
        box.right += grow;
    } else {
        box.bottom -= grow;
        box.top += grow;
    }

    Box shown;
    if (!intersect(&box, &trace->clip) ||
        display_box(trace->api, trace->page, &box, trace->width, trace->height,
                    &shown) <= 0)
        return;
    if (trace->marks->rules.count / BP_RULE_WORDS >=
        (size_t)trace->marks->rule_limit)
        return;
    const int64_t words[BP_RULE_WORDS] = {
        shown.left, shown.top, shown.right, shown.bottom
    };
    append(&trace->marks->rules, words, BP_RULE_WORDS);
}

static int leans(double along, double across)
{
    return across > MAX_LEAN || across > along * MAX_SLOPE;
}

static int is_straight(Point from, Point to)
{
    double wide = fabs(to.x - from.x);
    double tall = fabs(to.y - from.y);
    return !leans(wide, tall) || !leans(tall, wide);
}

static void add_side(const Trace *trace, Point from, Point to)
{
    if (!is_straight(from, to))
        return;
    BpBox box = {
        .left = smaller(from.x, to.x), .bottom = smaller(from.y, to.y),
        .right = larger(from.x, to.x), .top = larger(from.y, to.y)
    };
    double wide = box.right - box.left;
    double tall = box.top - box.bottom;

    /* A side no longer than the pen is wide is a dot, or no side at all. */
    if (wide > tall ? wide <= 2.0 * trace->pen_y : tall <= 2.0 * trace->pen_x)
        return;
    if (wide > tall) {
        box.bottom -= trace->pen_y;
        box.top += trace->pen_y;
    } else {
        box.left -= trace->pen_x;
        box.right += trace->pen_x;
    }
    add_rule(trace, box);
}

/* Returns the segment type, or -1 if the segment cannot be read. */
static int read_segment(const Trace *trace, int index, Point *point,
                        int *closes)
{
    const BpApi *api = trace->api;
    const Transform *t = &trace->to_page;
    void *segment = api->FPDFPath_GetPathSegment(trace->path, index);
    float x, y;

    if (!segment || !api->FPDFPathSegment_GetPoint(segment, &x, &y))
        return -1;
    point->x = t->a * x + t->c * y + t->e;
    point->y = t->b * x + t->d * y + t->f;
    if (!fits_float(point->x) || !fits_float(point->y))
        return -1;
    *closes = api->FPDFPathSegment_GetClose(segment);
    return api->FPDFPathSegment_GetType(segment);
}

/* Measures the subpath that starts at an index. Returns 0 on bad data. */
static int measure_subpath(const Trace *trace, int start, Subpath *shape)
{
    Point first = {0}, last = {0};
    int straight = 1;
    int closed = trace->filled;
    int index = start;

    for (; index < trace->segments; index++) {
        Point point;
        int closes;
        int type = read_segment(trace, index, &point, &closes);
        if (type < 0)
            return 0;
        if (index == start) {
            first = point;
            shape->box = (BpBox){point.x, point.y, point.x, point.y};
        } else if (type == SEGMENT_MOVETO) {
            break;
        } else {
            straight = straight && type == SEGMENT_LINETO &&
                       is_straight(last, point);
            shape->box.left = smaller(shape->box.left, point.x);
            shape->box.bottom = smaller(shape->box.bottom, point.y);
            shape->box.right = larger(shape->box.right, point.x);
            shape->box.top = larger(shape->box.top, point.y);
        }
        closed = closed || closes;
        last = point;
    }
    int points = index - start;
    int returns = first.x == last.x && first.y == last.y;
    shape->end = index;
    shape->rectangle = straight && is_straight(last, first) &&
                       ((points == 4 && closed) || (points == 5 && returns));
    return 1;
}

static void add_sides(const Trace *trace, int start, int end)
{
    Point first = {0}, last = {0};

    for (int index = start; index < end; index++) {
        Point point;
        int closes;
        int type = read_segment(trace, index, &point, &closes);
        if (index == start)
            first = point;
        else if (type == SEGMENT_LINETO)
            add_side(trace, last, point);
        if (closes)
            add_side(trace, point, first);
        last = point;
    }
}

/* A colour that cannot be read, such as a pattern, counts as visible. */
static int is_transparent(int (BP_PDFIUM_CALL *read_color)(
                              void *, unsigned int *, unsigned int *,
                              unsigned int *, unsigned int *),
                          void *path)
{
    unsigned int red, green, blue, alpha;
    return read_color(path, &red, &green, &blue, &alpha) && alpha == 0;
}

/* Reads how a path is painted. Returns 0 if it is not, or cannot be read. */
static int read_paint(Trace *trace, const Frame *frame)
{
    const BpApi *api = trace->api;
    int fill_mode, stroke;
    float pen = 0.0f;
    BpMatrix matrix;

    if (!api->FPDFPath_GetDrawMode(trace->path, &fill_mode, &stroke))
        return 0;
    trace->filled = fill_mode != 0 &&
                    !is_transparent(api->FPDFPageObj_GetFillColor, trace->path);
    trace->stroked =
        stroke && !is_transparent(api->FPDFPageObj_GetStrokeColor, trace->path);
    if ((!trace->filled && !trace->stroked) ||
        !api->FPDFPageObj_GetMatrix(trace->path, &matrix))
        return 0;

    trace->to_page = compose(&frame->to_page, &matrix);
    if (trace->stroked &&
        (!api->FPDFPageObj_GetStrokeWidth(trace->path, &pen) || !isfinite(pen)))
        return 0;
    const Transform *t = &trace->to_page;
    trace->pen_x = hypot(t->a, t->c) * fabs(pen) / 2.0;
    trace->pen_y = hypot(t->b, t->d) * fabs(pen) / 2.0;
    return fits_float(trace->pen_x) && fits_float(trace->pen_y);
}

/*
 * Reads the clip on the budget for lines, so that a page full of drawings
 * never uses up what images and text need.
 */
static int read_rule_clip(Trace *trace, const Frame *frame)
{
    BpApi *api = trace->api;
    uint64_t kept = api->clip_words_left;

    api->clip_words_left = api->rule_words_left;
    int status = object_clip(api, trace->path, frame, &trace->clip);
    api->rule_words_left = api->clip_words_left;
    api->clip_words_left = kept;
    return status > 0;
}

/*
 * Adds the ruled lines that one path draws, namely stroked straight sides and
 * thin rectangles. A thin rectangle is one line however it is painted.
 */
static void add_rules(BpApi *api, void *page, void *path, const Frame *frame,
                      int width, int height, BpMarks *marks)
{
    Trace trace = {
        .api = api, .page = page, .path = path, .width = width,
        .height = height, .marks = marks
    };

    if (marks->rules.count / BP_RULE_WORDS >= (size_t)marks->rule_limit ||
        !read_paint(&trace, frame))
        return;
    trace.segments = api->FPDFPath_CountSegments(path);
    if (trace.segments < 2 || trace.segments > MAX_RULED_SEGMENTS)
        return;
    /* Every segment is read at most twice. */
    uint64_t cost = 2 * (uint64_t)trace.segments;
    if (cost > api->rule_words_left)
        return;
    api->rule_words_left -= cost;
    if (!read_rule_clip(&trace, frame))
        return;

    Subpath shape = {0}; /* GCC 15 cannot see that the first pass fills it. */
    for (int start = 0; start < trace.segments; start = shape.end) {
        if (!measure_subpath(&trace, start, &shape))
            return;
        BpBox outer = shape.box;
        if (trace.stroked) {
            outer.left -= trace.pen_x;
            outer.bottom -= trace.pen_y;
            outer.right += trace.pen_x;
            outer.top += trace.pen_y;
        }
        if (shape.rectangle && smaller(outer.right - outer.left,
                                       outer.top - outer.bottom) <
                                   RULE_THICKNESS)
            add_rule(&trace, outer);
        else if (trace.stroked)
            add_sides(&trace, start, shape.end);
    }
}

int bp_objects(BpApi *api, void *page, int width, int height, BpMarks *marks,
               void **wanted, int ordinal)
{
    if (wanted)
        *wanted = NULL;
    if (!api || !page || width <= 0 || height <= 0)
        return ERROR_EXTRACTION;
    if (width > MAX_COORDINATE || height > MAX_COORDINATE)
        return ERROR_LIMIT;
    /* A new page can reuse the addresses of the marks on the last one. */
    memset(api->plain_marks, 0, sizeof api->plain_marks);

    Frame stack[MAX_DEPTH];
    int depth = 1;
    int visited = 0;
    int images = 0;
    void *found = NULL;

    stack[0] = (Frame){
        .count = api->FPDFPage_CountObjects(page),
        .to_page = {.a = 1.0, .d = 1.0},
        .clip = unbounded
    };
    if (stack[0].count < 0)
        return ERROR_EXTRACTION;

    while (depth > 0) {
        Frame *frame = &stack[depth - 1];
        if (frame->next == frame->count) {
            depth--;
            continue;
        }
        if (visited == MAX_OBJECTS)
            return ERROR_LIMIT;
        visited++;

        int index = frame->next++;
        void *object = frame->form
            ? api->FPDFFormObj_GetObject(frame->form, (unsigned long)index)
            : api->FPDFPage_GetObject(page, index);
        if (!object)
            return ERROR_EXTRACTION;

        int type = api->FPDFPageObj_GetType(object);
        if (type == OBJECT_TEXT)
            continue;
        int hidden = bp_hidden_layer(api, object);
        if (hidden < 0)
            return hidden;
        if (hidden)
            continue;

        switch (type) {
        case OBJECT_IMAGE: {
            Box box;
            int visible = image_box(api, page, object, frame, width, height,
                                    &box);
            if (visible < 0)
                return visible;
            if (!visible)
                break;
            if (images == MAX_IMAGES)
                return ERROR_LIMIT;
            images++;
            const int64_t words[BP_IMAGE_WORDS] = {
                images, box.left, box.top, box.right, box.bottom
            };
            if (marks && !append(&marks->images, words, BP_IMAGE_WORDS))
                return ERROR_EXTRACTION;
            if (images == ordinal)
                found = object;
            break;
        }

        case OBJECT_FORM: {
            BpMatrix matrix;
            int count = api->FPDFFormObj_CountObjects(object);
            if (count < 0 || !api->FPDFPageObj_GetMatrix(object, &matrix))
                return ERROR_EXTRACTION;
            if (depth == MAX_DEPTH)
                return ERROR_LIMIT;
            BpBox clip;
            int status = object_clip(api, object, frame, &clip);
            if (status < 0)
                return status;
            stack[depth] = (Frame){
                .form = object,
                .count = count,
                .to_page = compose(&frame->to_page, &matrix),
                .clip = clip
            };
            depth++;
            break;
        }

        default:
            /* Paths, shadings and unknown objects all count as marks. */
            if (marks)
                marks->painted = 1;
            if (marks && type == OBJECT_PATH)
                add_rules(api, page, object, frame, width, height, marks);
            break;
        }
    }

    if (wanted)
        *wanted = found;
    return images;
}
