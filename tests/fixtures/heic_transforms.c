/* Make small test-only HEICs with all eight orientation transforms.
 * cc -std=c11 heic_transforms.c $(pkg-config --cflags --libs libheif) -o transforms
 * Run in a fresh, empty fixture directory. Requires an HEVC encoder.
 */
#include <libheif/heif.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { WIDTH = 160, HEIGHT = 96 };

static void check(struct heif_error error) {
    if (error.code != heif_error_Ok) {
        fprintf(stderr, "%s\n", error.message);
        exit(EXIT_FAILURE);
    }
}

static struct heif_image *pattern(void) {
    static const uint8_t colors[][3] = {{255, 0, 0}, {0, 255, 0}, {0, 0, 255}, {255, 255, 0}};
    struct heif_image *image = NULL;
    check(heif_image_create(WIDTH, HEIGHT, heif_colorspace_RGB, heif_chroma_interleaved_RGB, &image));
    check(heif_image_add_plane(image, heif_channel_interleaved, WIDTH, HEIGHT, 8));
    int stride = 0;
    uint8_t *plane = heif_image_get_plane(image, heif_channel_interleaved, &stride);
    if (!plane || stride < 3 * WIDTH) exit(EXIT_FAILURE);
    for (int y = 0; y < HEIGHT; ++y) {
        for (int x = 0; x < WIDTH; ++x) {
            size_t quadrant = 2 * (y >= HEIGHT / 2) + (x >= WIDTH / 2);
            memcpy(plane + y * stride + x * 3, colors[quadrant], 3);
        }
    }
    return image;
}

static struct heif_error write_bytes(struct heif_context *ctx, const void *data,
                                     size_t size, void *file) {
    (void)ctx;
    if (fwrite(data, 1, size, file) == size)
        return (struct heif_error){heif_error_Ok, heif_suberror_Unspecified, "OK"};
    return (struct heif_error){heif_error_Encoding_error, heif_suberror_Unspecified, "Write failed"};
}

int main(void) {
    check(heif_init(NULL));
    struct heif_image *image = pattern();
    struct heif_encoding_options *options = heif_encoding_options_alloc();
    if (!options) return EXIT_FAILURE;
    struct heif_writer writer = {1, write_bytes};
    for (int i = 1; i <= 8; ++i) {
        struct heif_context *ctx = heif_context_alloc();
        if (!ctx) return EXIT_FAILURE;
        struct heif_encoder *encoder = NULL;
        check(heif_context_get_encoder_for_format(ctx, heif_compression_HEVC, &encoder));
        check(heif_encoder_set_lossy_quality(encoder, 95));
        options->image_orientation = (enum heif_orientation)i;
        check(heif_context_encode_image(ctx, image, encoder, options, NULL));
        char name[16];
        snprintf(name, sizeof name, "%d.heic", i);
        FILE *file = fopen(name, "wbx");
        if (!file) {
            perror(name);
            return EXIT_FAILURE;
        }
        check(heif_context_write(ctx, &writer, file));
        if (fclose(file)) return EXIT_FAILURE;
        heif_encoder_release(encoder);
        heif_context_free(ctx);
    }
    heif_encoding_options_free(options);
    heif_image_release(image);
    heif_deinit();
    return EXIT_SUCCESS;
}
