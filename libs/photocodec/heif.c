/* Strict still-HEIC primary image adapter: memory in, straight sRGB RGBA out. */
#include <libheif/heif.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#if LIBHEIF_NUMERIC_VERSION < 0x01130000
#error "libheif 1.19 or newer is required for per-context security limits"
#endif

#define MAX_INPUT ((size_t)536870912)
#define MAX_PIXELS ((uint64_t)40000000)
#define MAX_ICC ((size_t)4194304)
#define ENCODE_STEPS 16384
#define TAG(a, b, c, d) \
    (((uint32_t)(a) << 24) | ((uint32_t)(b) << 16) | ((uint32_t)(c) << 8) | (uint32_t)(d))

/* Returns width << 32 | height, 0 for bad data or UINT64_MAX when a size limit is exceeded. */
uint64_t bp_heif_size(const uint8_t *data, size_t length);
int32_t bp_heif_decode(const uint8_t *data, size_t length, uint8_t *out, size_t capacity);

struct source {
    struct heif_context *context;
    struct heif_image_handle *handle;
    bool initialized, over_limit;
    uint32_t width, height;
};

/* Converts encoded source RGB to sRGB. Inactive when the source already is sRGB. */
struct color {
    bool active;
    float linear[3][256];
    float matrix[9];
    uint8_t encoded[ENCODE_STEPS + 1];
};

static const float P3_TO_SRGB[9] = {
    1.2249401f, -0.2249402f, 0.0f, -0.0420569f, 1.0420571f, 0.0f,
    -0.0196376f, -0.0786361f, 1.0982735f};
/* ICC colorants are relative to D50, so this includes the D50 to D65 adaptation. */
static const double XYZ_D50_TO_SRGB[9] = {
    3.1338561, -1.6168667, -0.4906146, -0.9787684, 1.9161415, 0.0334540,
    0.0719453, -0.2289914, 1.4052427};

static bool succeeded(struct heif_error error) { return error.code == heif_error_Ok; }

static uint32_t be32(const uint8_t *p) { return TAG(p[0], p[1], p[2], p[3]); }

static double be16(const uint8_t *p) { return (double)((p[0] << 8) | p[1]); }

static double fixed16(const uint8_t *p) {
    uint32_t raw = be32(p);
    return (raw & 0x80000000u ? (double)raw - 4294967296.0 : (double)raw) / 65536.0;
}

static bool has_heic_brand(const uint8_t *payload, size_t size) {
    if (size < 8 || size % 4 != 0) return false;
    for (size_t at = 0; at < size; at += 4) {
        uint32_t brand = be32(payload + at);
        if (at == 4) continue; /* Minor version, not a brand. */
        if (brand == TAG('h', 'e', 'i', 'c') || brand == TAG('h', 'e', 'i', 'x') ||
            brand == TAG('h', 'e', 'i', 'm') || brand == TAG('h', 'e', 'i', 's')) return true;
    }
    return false;
}

/* Top-level boxes must tile the input exactly. A cut file leaves an overlong box. */
static bool container_is_complete(const uint8_t *data, size_t length) {
    bool has_meta = false;
    for (size_t at = 0; at < length;) {
        const uint8_t *box = data + at;
        size_t left = length - at;
        size_t header = 8;
        if (left < header) return false;
        uint64_t size = be32(box);
        uint32_t type = be32(box + 4);
        if (size == 1) {
            header = 16;
            if (left < header) return false;
            size = ((uint64_t)be32(box + 8) << 32) | be32(box + 12);
        } else if (size == 0) {
            size = left;
        }
        if (size < header || size > left) return false;
        if (at == 0 && (type != TAG('f', 't', 'y', 'p') ||
                        !has_heic_brand(box + header, (size_t)size - header))) return false;
        if (type == TAG('m', 'e', 't', 'a')) has_meta = true;
        at += (size_t)size;
    }
    return has_meta;
}

static bool dimensions_fit(struct source *source, int width, int height) {
    if (width <= 0 || height <= 0) return false;
    if ((uint64_t)width * (uint64_t)height <= MAX_PIXELS) return true;
    source->over_limit = true;
    return false;
}

/* Like succeeded, but records when libheif refused the file for its size. */
static bool within_limits(struct source *source, struct heif_error error) {
    if (succeeded(error)) return true;
    if (error.subcode == heif_suberror_Security_limit_exceeded) source->over_limit = true;
    return false;
}

/* Tightens this context only. Zero means unlimited, and smaller existing limits stay. */
static bool limit_context(struct heif_context *context) {
    struct heif_security_limits *limits = heif_context_get_security_limits(context);
    if (!limits) return false;
    if (limits->max_image_size_pixels == 0 || limits->max_image_size_pixels > MAX_PIXELS)
        limits->max_image_size_pixels = MAX_PIXELS;
    if (limits->max_color_profile_size == 0 || limits->max_color_profile_size > MAX_ICC)
        limits->max_color_profile_size = (uint32_t)MAX_ICC;
    return true;
}

static void source_close(struct source *source) {
    if (source->handle) heif_image_handle_release(source->handle);
    if (source->context) heif_context_free(source->context);
    if (source->initialized) heif_deinit();
}

/* The caller always closes the source, including after a failure. */
static bool source_open(struct source *source, const uint8_t *data, size_t length) {
    memset(source, 0, sizeof *source);
    if (!data || length == 0 || length > MAX_INPUT) return false;
    if (!container_is_complete(data, length)) return false;
    /* Reference counted. Needed to load decoders that distributions ship as plugins. */
    source->initialized = succeeded(heif_init(NULL));
    if (!source->initialized) return false;
    source->context = heif_context_alloc();
    if (!source->context || !limit_context(source->context) ||
        !within_limits(source, heif_context_read_from_memory_without_copy(
                                   source->context, data, length, NULL)) ||
        !within_limits(source, heif_context_get_primary_image_handle(
                                   source->context, &source->handle))) return false;
    /* Bound the stored image too: a small crop can sit on a huge canvas. */
    if (!dimensions_fit(source, heif_image_handle_get_ispe_width(source->handle),
                        heif_image_handle_get_ispe_height(source->handle))) return false;
    /* These dimensions already include the native crop, rotation and mirror. */
    int width = heif_image_handle_get_width(source->handle);
    int height = heif_image_handle_get_height(source->handle);
    if (!dimensions_fit(source, width, height)) return false;
    source->width = (uint32_t)width;
    source->height = (uint32_t)height;
    return true;
}

static double srgb_to_linear(double x) {
    return x <= 0.04045 ? x / 12.92 : pow((x + 0.055) / 1.055, 2.4);
}

static double linear_to_srgb(double x) {
    return x <= 0.0031308 ? x * 12.92 : 1.055 * pow(x, 1.0 / 2.4) - 0.055;
}

static const uint8_t *icc_tag(const uint8_t *icc, size_t size, uint32_t name, size_t *tag_size) {
    uint32_t count = be32(icc + 128);
    if (count > (size - 132) / 12) return NULL;
    for (uint32_t i = 0; i < count; i++) {
        const uint8_t *entry = icc + 132 + (size_t)i * 12;
        if (be32(entry) != name) continue;
        size_t offset = be32(entry + 4);
        *tag_size = be32(entry + 8);
        bool fits = offset <= size && *tag_size <= size - offset && *tag_size >= 12;
        return fits ? icc + offset : NULL;
    }
    return NULL;
}

/* ICC parametric curve types 0 to 4, parameters in file order. */
static double parametric(unsigned kind, const double p[7], double x) {
    double base = p[1] * x + p[2];
    double power = pow(fmax(base, 0.0), p[0]);
    switch (kind) {
    case 0: return pow(x, p[0]);
    case 1: return base >= 0.0 ? power : 0.0;
    case 2: return base >= 0.0 ? power + p[3] : p[3];
    case 3: return x >= p[4] ? power : p[3] * x;
    default: return x >= p[4] ? power + p[5] : p[3] * x + p[6];
    }
}

static double sampled(const uint8_t *samples, uint32_t count, double x) {
    double position = x * (double)(count - 1);
    size_t low = (size_t)position;
    size_t high = low + 1 < count ? low + 1 : low;
    double a = be16(samples + low * 2), b = be16(samples + high * 2);
    return (a + (b - a) * (position - (double)low)) / 65535.0;
}

static bool icc_curve(const uint8_t *icc, size_t size, uint32_t name, float curve[256]) {
    static const size_t PARAMETERS[5] = {1, 3, 4, 5, 7};
    size_t bytes = 0;
    const uint8_t *tag = icc_tag(icc, size, name, &bytes);
    unsigned kind = 0;
    uint32_t count = 0;
    double p[7] = {1, 1, 0, 0, 0, 0, 0};
    if (tag && be32(tag) == TAG('p', 'a', 'r', 'a')) {
        kind = (unsigned)be16(tag + 8);
        if (kind > 4 || bytes < 12 + PARAMETERS[kind] * 4) return false;
        for (size_t i = 0; i < PARAMETERS[kind]; i++) p[i] = fixed16(tag + 12 + i * 4);
    } else if (tag && be32(tag) == TAG('c', 'u', 'r', 'v')) {
        count = be32(tag + 8);
        if (count > (bytes - 12) / 2) return false;
        if (count == 1) p[0] = be16(tag + 12) / 256.0;
    } else {
        return false;
    }
    for (int i = 0; i < 256; i++) {
        double x = i / 255.0;
        double y = count > 1 ? sampled(tag + 12, count, x) : parametric(kind, p, x);
        if (!isfinite(y)) return false;
        curve[i] = (float)fmin(fmax(y, 0.0), 1.0);
    }
    return true;
}

static bool icc_matrix(const uint8_t *icc, size_t size, float matrix[9]) {
    static const uint32_t NAMES[3] = {
        TAG('r', 'X', 'Y', 'Z'), TAG('g', 'X', 'Y', 'Z'), TAG('b', 'X', 'Y', 'Z')};
    for (int column = 0; column < 3; column++) {
        size_t bytes = 0;
        const uint8_t *tag = icc_tag(icc, size, NAMES[column], &bytes);
        if (!tag || bytes < 20 || be32(tag) != TAG('X', 'Y', 'Z', ' ')) return false;
        for (int row = 0; row < 3; row++) {
            const double *m = XYZ_D50_TO_SRGB + row * 3;
            matrix[row * 3 + column] = (float)(m[0] * fixed16(tag + 8) + m[1] * fixed16(tag + 12) +
                                               m[2] * fixed16(tag + 16));
        }
    }
    return true;
}

/* Supports RGB matrix profiles. Others fail instead of silently shifting color. */
static bool color_from_icc(const uint8_t *icc, size_t size, struct color *color) {
    return be32(icc + 36) == TAG('a', 'c', 's', 'p') && be32(icc + 16) == TAG('R', 'G', 'B', ' ') &&
           be32(icc + 20) == TAG('X', 'Y', 'Z', ' ') && icc_matrix(icc, size, color->matrix) &&
           icc_curve(icc, size, TAG('r', 'T', 'R', 'C'), color->linear[0]) &&
           icc_curve(icc, size, TAG('g', 'T', 'R', 'C'), color->linear[1]) &&
           icc_curve(icc, size, TAG('b', 'T', 'R', 'C'), color->linear[2]);
}

/* Accepts SDR curves with BT.709, BT.601 or P3 primaries. PQ, HLG and BT.2020 color fail. */
static bool color_from_nclx(int primaries, int transfer, struct color *color) {
    bool sdr = transfer == 1 || transfer == 2 || transfer == 6 || (transfer >= 13 && transfer <= 15);
    if (!sdr) return false;
    if (primaries == 12) memcpy(color->matrix, P3_TO_SRGB, sizeof color->matrix);
    return primaries == 1 || primaries == 2 || primaries == 5 || primaries == 6 || primaries == 12;
}

static bool color_read_profile(const struct heif_image_handle *handle, struct color *color) {
    enum heif_color_profile_type type = heif_image_handle_get_color_profile_type(handle);
    if (type == heif_color_profile_type_not_present) return true;
    if (type == heif_color_profile_type_nclx) {
        struct heif_color_profile_nclx *nclx = NULL;
        bool ok = succeeded(heif_image_handle_get_nclx_color_profile(handle, &nclx)) && nclx &&
                  color_from_nclx((int)nclx->color_primaries,
                                  (int)nclx->transfer_characteristics, color);
        if (nclx) heif_nclx_color_profile_free(nclx);
        return ok;
    }
    size_t size = heif_image_handle_get_raw_color_profile_size(handle);
    if (size < 132 || size > MAX_ICC) return false;
    uint8_t *icc = malloc(size);
    bool ok = icc && succeeded(heif_image_handle_get_raw_color_profile(handle, icc)) &&
              color_from_icc(icc, size, color);
    free(icc);
    return ok;
}

static bool color_prepare(const struct heif_image_handle *handle, struct color *color) {
    float srgb[256];
    for (int i = 0; i < 256; i++) srgb[i] = (float)srgb_to_linear(i / 255.0);
    for (int c = 0; c < 3; c++) memcpy(color->linear[c], srgb, sizeof srgb);
    for (int i = 0; i < 9; i++) color->matrix[i] = i % 4 == 0 ? 1.0f : 0.0f;
    if (!color_read_profile(handle, color)) return false;
    /* Leave samples untouched when the profile only restates sRGB. */
    color->active = false;
    for (int i = 0; i < 9; i++) {
        if (fabsf(color->matrix[i] - (i % 4 == 0 ? 1.0f : 0.0f)) > 0.005f) color->active = true;
    }
    for (int i = 0; i < 768; i++) {
        if (fabsf(color->linear[i / 256][i % 256] - srgb[i % 256]) > 0.004f) color->active = true;
    }
    for (int i = 0; i <= ENCODE_STEPS; i++) {
        color->encoded[i] = (uint8_t)(linear_to_srgb((double)i / ENCODE_STEPS) * 255.0 + 0.5);
    }
    return true;
}

static void color_apply(const struct color *color, uint8_t *pixel) {
    float r = color->linear[0][pixel[0]];
    float g = color->linear[1][pixel[1]];
    float b = color->linear[2][pixel[2]];
    for (int c = 0; c < 3; c++) {
        const float *m = color->matrix + c * 3;
        float value = fminf(fmaxf(m[0] * r + m[1] * g + m[2] * b, 0.0f), 1.0f);
        pixel[c] = color->encoded[(int)(value * ENCODE_STEPS + 0.5f)];
    }
}

static void unpremultiply(uint8_t *pixel) {
    unsigned alpha = pixel[3];
    for (int c = 0; c < 3; c++) {
        unsigned value = alpha ? (pixel[c] * 255u + alpha / 2u) / alpha : 0u;
        pixel[c] = (uint8_t)(value > 255u ? 255u : value);
    }
}

static struct heif_image *decode_primary(const struct source *source) {
    struct heif_decoding_options *options = heif_decoding_options_alloc();
    struct heif_image *image = NULL;
    bool ok = options && options->version >= 3; /* First version with strict_decoding. */
    if (ok) {
        options->ignore_transformations = 0;
        options->convert_hdr_to_8bit = 1;
        options->strict_decoding = 1;
        ok = succeeded(heif_decode_image(source->handle, &image, heif_colorspace_RGB,
                                         heif_chroma_interleaved_RGBA, options));
    }
    if (options) heif_decoding_options_free(options);
    if (ok && image && heif_image_get_decoding_warnings(image, 0, NULL, 0) == 0) return image;
    if (image) heif_image_release(image);
    return NULL;
}

/* Writes nothing until every check on the decoded plane has passed. */
static bool copy_pixels(const struct source *source, struct heif_image *image,
                        const struct color *color, uint8_t *out) {
    const enum heif_channel channel = heif_channel_interleaved;
    int stride = 0;
    const uint8_t *plane = heif_image_get_plane_readonly(image, channel, &stride);
    size_t row_bytes = (size_t)source->width * 4;
    if (!plane || stride <= 0 || (size_t)stride < row_bytes ||
        heif_image_get_chroma_format(image) != heif_chroma_interleaved_RGBA ||
        heif_image_get_bits_per_pixel_range(image, channel) != 8 ||
        heif_image_get_width(image, channel) != (int)source->width ||
        heif_image_get_height(image, channel) != (int)source->height) return false;
    bool premultiplied = heif_image_handle_is_premultiplied_alpha(source->handle) ||
                         heif_image_is_premultiplied_alpha(image);
    for (size_t y = 0; y < source->height; y++) {
        uint8_t *row = out + y * row_bytes;
        memcpy(row, plane + y * (size_t)stride, row_bytes);
        for (size_t x = 0; (premultiplied || color->active) && x < row_bytes; x += 4) {
            if (premultiplied) unpremultiply(row + x);
            if (color->active) color_apply(color, row + x);
        }
    }
    return true;
}

uint64_t bp_heif_size(const uint8_t *data, size_t length) {
    struct source source;
    bool ok = source_open(&source, data, length);
    uint64_t size = source.over_limit ? UINT64_MAX : 0;
    if (ok) size = ((uint64_t)source.width << 32) | source.height;
    source_close(&source);
    return size;
}

int32_t bp_heif_decode(const uint8_t *data, size_t length, uint8_t *out, size_t capacity) {
    struct source source;
    bool ok = source_open(&source, data, length) && out &&
              (uint64_t)source.width * source.height * 4 == (uint64_t)capacity;
    struct color *color = ok ? malloc(sizeof *color) : NULL;
    ok = color && color_prepare(source.handle, color);
    struct heif_image *image = ok ? decode_primary(&source) : NULL;
    ok = image && copy_pixels(&source, image, color, out);
    if (image) heif_image_release(image);
    free(color);
    source_close(&source);
    return ok ? 1 : 0;
}
