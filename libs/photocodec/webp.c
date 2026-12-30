/*
 * Bounded still WebP adapter over libwebp's decoder API.
 *
 * Output is tightly packed, top-down, straight 8-bit RGBA with the EXIF
 * orientation already applied. Embedded ICC profiles are not converted.
 * There is no global state. When bp_webp_decode returns 0 the contents of the
 * output buffer are unspecified and must not be used.
 */
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include <webp/decode.h>

#define MAX_INPUT_BYTES ((size_t)536870912)
#define MAX_PIXELS ((uint64_t)40000000)
#define BYTES_PER_PIXEL ((size_t)4)

#define RIFF_HEADER_BYTES ((size_t)12)
#define CHUNK_HEADER_BYTES ((size_t)8)
#define VP8X_PAYLOAD_BYTES ((size_t)10)
#define VP8X_FLAG_ANIMATION 0x02u
#define VP8X_FLAG_EXIF 0x08u

#define TIFF_HEADER_BYTES ((size_t)8)
#define IFD_ENTRY_BYTES ((size_t)12)
#define TAG_ORIENTATION 0x0112u
#define TYPE_SHORT 3u

uint64_t bp_webp_size(const uint8_t *data, size_t length);
int32_t bp_webp_decode(const uint8_t *data, size_t length, uint8_t *out,
                       size_t capacity);

/* What the container walk learned. canvas_* are only set for VP8X files. */
typedef struct {
    int extended;
    uint32_t flags;
    uint32_t canvas_width;
    uint32_t canvas_height;
    unsigned images;
    const uint8_t *exif;
    size_t exif_length;
} Container;

/* Stored (unrotated) dimensions plus an EXIF orientation from 1 to 8. */
typedef struct {
    uint32_t width;
    uint32_t height;
    unsigned orientation;
} Photo;

static uint32_t le24(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16);
}

static uint32_t le32(const uint8_t *p) {
    return le24(p) | ((uint32_t)p[3] << 24);
}

static uint32_t tiff16(const uint8_t *p, int big_endian) {
    return big_endian ? ((uint32_t)p[0] << 8) | p[1]
                      : ((uint32_t)p[1] << 8) | p[0];
}

static uint32_t tiff32(const uint8_t *p, int big_endian) {
    return big_endian ? (tiff16(p, 1) << 16) | tiff16(p + 2, 1) : le32(p);
}

static int is_tag(const uint8_t *p, const char *tag) {
    return memcmp(p, tag, 4) == 0;
}

/* Returns the IFD0 orientation, or 1 when the metadata is absent or invalid. */
static unsigned exif_orientation(const uint8_t *exif, size_t length) {
    static const uint8_t prefix[6] = {'E', 'x', 'i', 'f', 0, 0};
    int big_endian;
    size_t ifd;
    size_t entries;
    size_t i;

    if (exif == NULL) return 1;
    /* Some writers keep the JPEG APP1 prefix in front of the TIFF header. */
    if (length >= sizeof prefix && memcmp(exif, prefix, sizeof prefix) == 0) {
        exif += sizeof prefix;
        length -= sizeof prefix;
    }
    if (length < TIFF_HEADER_BYTES) return 1;
    if (exif[0] == 'I' && exif[1] == 'I') {
        big_endian = 0;
    } else if (exif[0] == 'M' && exif[1] == 'M') {
        big_endian = 1;
    } else {
        return 1;
    }
    if (tiff16(exif + 2, big_endian) != 42) return 1;

    ifd = tiff32(exif + 4, big_endian);
    if (ifd < TIFF_HEADER_BYTES || ifd > length || length - ifd < 2) return 1;
    entries = tiff16(exif + ifd, big_endian);
    ifd += 2;
    if (entries > (length - ifd) / IFD_ENTRY_BYTES) return 1;

    for (i = 0; i < entries; i++) {
        const uint8_t *entry = exif + ifd + i * IFD_ENTRY_BYTES;
        uint32_t value;

        if (tiff16(entry, big_endian) != TAG_ORIENTATION) continue;
        if (tiff16(entry + 2, big_endian) != TYPE_SHORT) return 1;
        if (tiff32(entry + 4, big_endian) != 1) return 1;
        value = tiff16(entry + 8, big_endian);
        return value >= 1 && value <= 8 ? (unsigned)value : 1;
    }
    return 1;
}

/* Records one chunk. Returns 0 when it makes the file unacceptable. */
static int accept_chunk(Container *box, const uint8_t *tag,
                        const uint8_t *payload, size_t size, int first) {
    if (is_tag(tag, "VP8X")) {
        if (!first || size != VP8X_PAYLOAD_BYTES) return 0;
        box->extended = 1;
        box->flags = payload[0];
        box->canvas_width = le24(payload + 4) + 1;
        box->canvas_height = le24(payload + 7) + 1;
        return (box->flags & VP8X_FLAG_ANIMATION) == 0;
    }
    if (is_tag(tag, "VP8 ") || is_tag(tag, "VP8L")) {
        box->images++;
        return box->images == 1;
    }
    /* A file must open with VP8X or its only image chunk. */
    if (first) return 0;
    if (is_tag(tag, "ANIM") || is_tag(tag, "ANMF")) return 0;
    if (is_tag(tag, "EXIF") && box->exif == NULL &&
        (box->flags & VP8X_FLAG_EXIF) != 0) {
        box->exif = payload;
        box->exif_length = size;
    }
    return 1;
}

/* Walks every chunk; sizes and padding must account for exactly all input. */
static int read_container(const uint8_t *data, size_t length, Container *box) {
    size_t offset = RIFF_HEADER_BYTES;

    memset(box, 0, sizeof *box);
    if (data == NULL || length > MAX_INPUT_BYTES) return 0;
    if (length < RIFF_HEADER_BYTES + CHUNK_HEADER_BYTES) return 0;
    if (!is_tag(data, "RIFF") || !is_tag(data + 8, "WEBP")) return 0;
    if (le32(data + 4) != length - 8) return 0;

    while (offset < length) {
        const uint8_t *chunk = data + offset;
        size_t available = length - offset;
        size_t size;
        size_t padding;

        if (available < CHUNK_HEADER_BYTES) return 0;
        available -= CHUNK_HEADER_BYTES;
        size = le32(chunk + 4);
        padding = size & 1;
        if (size > available || padding > available - size) return 0;
        if (!accept_chunk(box, chunk, chunk + CHUNK_HEADER_BYTES, size,
                          offset == RIFF_HEADER_BYTES)) {
            return 0;
        }
        offset += CHUNK_HEADER_BYTES + size + padding;
    }
    return box->images == 1;
}

/*
 * Validates everything that can be checked without decoding pixels, except the
 * pixel limit: callers must also check over_pixel_limit before allocating.
 */
static int inspect(const uint8_t *data, size_t length, Photo *photo) {
    Container box;
    WebPBitstreamFeatures features;

    if (!read_container(data, length, &box)) return 0;
    if (WebPGetFeatures(data, length, &features) != VP8_STATUS_OK) return 0;
    if (features.has_animation) return 0;
    if (features.width <= 0 || features.height <= 0) return 0;

    photo->width = (uint32_t)features.width;
    photo->height = (uint32_t)features.height;
    if (box.extended && (box.canvas_width != photo->width ||
                         box.canvas_height != photo->height)) {
        return 0;
    }
    photo->orientation = exif_orientation(box.exif, box.exif_length);
    return 1;
}

static int over_pixel_limit(const Photo *photo) {
    return (uint64_t)photo->width * photo->height > MAX_PIXELS;
}

/*
 * Copies stored pixels to their upright position. Each orientation is a start
 * index in the output plus the index change per source column and source row.
 * Orientations 5 to 8 swap the axes, so an output row is `height` pixels wide.
 */
static void orient(const uint8_t *source, const Photo *photo, uint8_t *out) {
    const ptrdiff_t width = (ptrdiff_t)photo->width;
    const ptrdiff_t height = (ptrdiff_t)photo->height;
    const ptrdiff_t last = width * height - 1;
    ptrdiff_t start = 0;
    ptrdiff_t column = 1;
    ptrdiff_t row = width;
    ptrdiff_t x;
    ptrdiff_t y;

    switch (photo->orientation) {
    case 2: /* mirrored left to right */
        start = width - 1; column = -1; row = width;
        break;
    case 3: /* rotated 180 degrees */
        start = last; column = -1; row = -width;
        break;
    case 4: /* mirrored top to bottom */
        start = last - (width - 1); column = 1; row = -width;
        break;
    case 5: /* transposed */
        start = 0; column = height; row = 1;
        break;
    case 6: /* needs 90 degrees clockwise */
        start = height - 1; column = height; row = -1;
        break;
    case 7: /* transposed across the other diagonal */
        start = last; column = -height; row = -1;
        break;
    case 8: /* needs 90 degrees counterclockwise */
        start = last - (height - 1); column = -height; row = 1;
        break;
    default:
        break;
    }

    for (y = 0; y < height; y++) {
        for (x = 0; x < width; x++) {
            const ptrdiff_t target = start + y * row + x * column;
            memcpy(out + (size_t)target * BYTES_PER_PIXEL, source,
                   BYTES_PER_PIXEL);
            source += BYTES_PER_PIXEL;
        }
    }
}

/*
 * Upright width in the high 32 bits and height in the low 32. UINT64_MAX when
 * an otherwise valid image exceeds MAX_PIXELS; 0 on every other error,
 * including input over MAX_INPUT_BYTES.
 */
uint64_t bp_webp_size(const uint8_t *data, size_t length) {
    Photo photo;

    if (!inspect(data, length, &photo)) return 0;
    if (over_pixel_limit(&photo)) return UINT64_MAX;
    if (photo.orientation >= 5) {
        return ((uint64_t)photo.height << 32) | photo.width;
    }
    return ((uint64_t)photo.width << 32) | photo.height;
}

/* Returns 1 on success. capacity must be exactly width * height * 4. */
int32_t bp_webp_decode(const uint8_t *data, size_t length, uint8_t *out,
                       size_t capacity) {
    Photo photo;
    uint8_t *stored;
    size_t bytes;
    int stride;
    int decoded;

    if (out == NULL || !inspect(data, length, &photo)) return 0;
    if (over_pixel_limit(&photo)) return 0;
    /* At most 160,000,000 bytes, so this fits any size_t we build for. */
    bytes = (size_t)photo.width * photo.height * BYTES_PER_PIXEL;
    if (capacity != bytes) return 0;
    stride = (int)(photo.width * BYTES_PER_PIXEL);

    if (photo.orientation == 1) {
        return WebPDecodeRGBAInto(data, length, out, bytes, stride) != NULL;
    }

    stored = malloc(bytes);
    if (stored == NULL) return 0;
    decoded = WebPDecodeRGBAInto(data, length, stored, bytes, stride) != NULL;
    if (decoded) orient(stored, &photo, out);
    free(stored);
    return decoded;
}
