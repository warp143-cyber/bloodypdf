/* The basic build has no external decoder. Recognized optional formats
 * must return a decoding error instead of producing a blank sheet. */
#include <stddef.h>
#include <stdint.h>

static uint64_t unavailable(const uint8_t *data, size_t n) {
    (void)data;
    (void)n;
    return 0;
}

uint64_t bp_heif_size(const uint8_t *data, size_t n) { return unavailable(data, n); }
uint64_t bp_webp_size(const uint8_t *data, size_t n) { return unavailable(data, n); }
int32_t bp_heif_decode(const uint8_t *data, size_t n, uint8_t *out, size_t capacity) {
    (void)out;
    (void)capacity;
    return (int32_t)unavailable(data, n);
}
int32_t bp_webp_decode(const uint8_t *data, size_t n, uint8_t *out, size_t capacity) {
    return bp_heif_decode(data, n, out, capacity);
}
