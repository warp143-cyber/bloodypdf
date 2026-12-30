/*
 * Checks the raw words of bp_read_facts for the PDFs built by test_native.py.
 * Usage is native CLIPPED CONTROL. The PDFium library must sit beside this
 * executable. Exits with 1 and names the failed check on the first failure.
 */
#include <inttypes.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Matches the definition in facts.c, which has no public header. */
int64_t bp_read_facts(const uint8_t *data, size_t len, const uint8_t *hidden,
                      size_t hidden_len, int64_t *out, size_t cap);

enum { BAD_DOCUMENT = -2 };

enum { MAX_FILE_BYTES = 64 * 1024, MAX_WORDS = 4096 };

/* The wire layout is a page count, then a header and glyphs for each page. */
enum {
    PAGE_WIDTH = 1,
    PAGE_HEIGHT,
    PAGE_PAINTED,
    PAGE_ANNOTATIONS,
    PAGE_GLYPHS,
    PAGE_IMAGES,
    PAGE_RULES,
    PAGE_UNREAD_SCAN,
    FIRST_GLYPH
};
enum {
    GLYPH_SCALAR,
    GLYPH_LEFT,
    GLYPH_TOP,
    GLYPH_RIGHT,
    GLYPH_BOTTOM,
    GLYPH_SIZE,
    GLYPH_TURN,
    GLYPH_ADVANCE,
    GLYPH_WORDS = GLYPH_ADVANCE + 4
};

/* Allows for side bearings and font box rounding, in thousandths of a point. */
enum { BOX_TOLERANCE = 4000 };

static const int64_t GUARD = INT64_C(0x5A5A5A5A5A5A5A5A);

typedef struct {
    uint8_t bytes[MAX_FILE_BYTES];
    size_t len;
} File;

typedef struct {
    int64_t *words;
    size_t count;
} Facts;

/* Origin is the text position in display coordinates. */
typedef struct {
    int64_t scalar;
    int64_t size;
    int64_t origin_x;
    int64_t origin_y;
} Expected;

/* Must match the text drawn by test_native.py. */
static const Expected VISIBLE = {'A', 20000, 122000, 167000};
static const Expected GHOST = {'B', 25000, 122000, 467000};

static void check(int passed, const char *name, const char *what)
{
    if (!passed) {
        fprintf(stderr, "%s failed, %s\n", name, what);
        exit(1);
    }
}

static void check_equal(int64_t wanted, int64_t found, const char *name,
                        const char *what)
{
    if (wanted != found) {
        fprintf(stderr, "%s failed, %s wanted %" PRId64 " found %" PRId64 "\n",
                name, what, wanted, found);
        exit(1);
    }
}

static void load_file(const char *path, File *file)
{
    FILE *input = fopen(path, "rb");

    check(input != NULL, path, "cannot open file");
    file->len = fread(file->bytes, 1, sizeof file->bytes, input);
    check(!ferror(input), path, "cannot read file");
    check(file->len > 0 && file->len < sizeof file->bytes, path,
          "unexpected file size");
    check(fclose(input) == 0, path, "cannot close file");
}

/* Reads with the given capacity and requires that no later word is touched. */
static int64_t *read_words(const File *file, size_t cap, size_t needed,
                           const char *name)
{
    int64_t *words = malloc((needed + 1) * sizeof *words);

    check(words != NULL, name, "out of memory");
    for (size_t i = 0; i <= needed; i++)
        words[i] = GUARD;
    check_equal((int64_t)needed,
                bp_read_facts(file->bytes, file->len, NULL, 0, words, cap), name,
                "word count");
    for (size_t i = cap; i <= needed; i++)
        check_equal(GUARD, words[i], name, "word beyond capacity");
    return words;
}

/* Compares a probe, a run that is one word short and an exact run. */
static Facts read_facts(const File *file, const char *name)
{
    int64_t needed = bp_read_facts(file->bytes, file->len, NULL, 0, NULL, 0);

    check(needed >= FIRST_GLYPH && needed <= MAX_WORDS, name,
          "unexpected probe result");
    size_t count = (size_t)needed;
    int64_t *partial = read_words(file, count - 1, count, name);
    int64_t *exact = read_words(file, count, count, name);

    check(memcmp(partial, exact, (count - 1) * sizeof *exact) == 0, name,
          "partial output differs from exact output");
    free(partial);
    return (Facts){exact, count};
}

static void check_page(const Facts *facts, const char *name)
{
    const int64_t *words = facts->words;

    check_equal(1, words[0], name, "page count");
    check_equal(612000, words[PAGE_WIDTH], name, "page width");
    check_equal(792000, words[PAGE_HEIGHT], name, "page height");
    check_equal(0, words[PAGE_PAINTED], name, "painted flag");
    check_equal(0, words[PAGE_ANNOTATIONS], name, "annotation count");
    check_equal(0, words[PAGE_IMAGES], name, "image count");
    check_equal(0, words[PAGE_RULES], name, "line count");
    check(words[PAGE_GLYPHS] >= 0 && words[PAGE_GLYPHS] <= MAX_WORDS, name,
          "glyph count out of range");
    check_equal(FIRST_GLYPH + words[PAGE_GLYPHS] * GLYPH_WORDS,
                (int64_t)facts->count, name, "document word count");
}

static int is_separator(int64_t scalar)
{
    return scalar == ' ' || scalar == '\r' || scalar == '\n';
}

static void check_glyph(const int64_t *glyph, const Expected *expected,
                        const char *name)
{
    check_equal(expected->size, glyph[GLYPH_SIZE], name, "font size");
    check(llabs(glyph[GLYPH_LEFT] - expected->origin_x) <= BOX_TOLERANCE, name,
          "glyph is not at its horizontal origin");
    check(glyph[GLYPH_LEFT] < glyph[GLYPH_RIGHT], name, "empty glyph width");
    check(glyph[GLYPH_TOP] < expected->origin_y &&
              glyph[GLYPH_BOTTOM] >= expected->origin_y - BOX_TOLERANCE,
          name, "glyph is not on its baseline");
}

/* The visible glyph is the only one, without separators for hidden text. */
static void check_clipped(const File *file)
{
    const char *name = "clipped document";
    Facts facts = read_facts(file, name);

    check_page(&facts, name);
    check_equal(1, facts.words[PAGE_GLYPHS], name, "glyph count");
    check_equal(VISIBLE.scalar, facts.words[FIRST_GLYPH + GLYPH_SCALAR], name,
                "scalar");
    check_glyph(facts.words + FIRST_GLYPH, &VISIBLE, name);
    free(facts.words);
}

/* PDFium may add separators here, so only the drawn glyphs are matched. */
static void check_control(const File *file)
{
    const char *name = "control document";
    Facts facts = read_facts(file, name);
    int visible = 0;
    int ghosts = 0;

    check_page(&facts, name);
    for (size_t i = FIRST_GLYPH; i < facts.count; i += GLYPH_WORDS) {
        const int64_t *glyph = facts.words + i;
        int64_t scalar = glyph[GLYPH_SCALAR];
        if (is_separator(scalar))
            continue;
        if (scalar == VISIBLE.scalar) {
            check_glyph(glyph, &VISIBLE, name);
            visible++;
        } else {
            check_equal(GHOST.scalar, scalar, name, "scalar");
            check_glyph(glyph, &GHOST, name);
            ghosts++;
        }
    }
    check_equal(1, visible, name, "visible glyph count");
    check_equal(1, ghosts, name, "ghost glyph count");
    free(facts.words);
}

static void check_rejected(void)
{
    static const uint8_t junk[] = "This is not a PDF.";
    const char *name = "bad input";
    int64_t word = GUARD;

    check_equal(BAD_DOCUMENT, bp_read_facts(junk, sizeof junk - 1, NULL, 0, &word, 1),
                name, "junk status");
    check_equal(BAD_DOCUMENT, bp_read_facts(NULL, 1, NULL, 0, &word, 1), name,
                "null data status");
    check_equal(BAD_DOCUMENT, bp_read_facts(junk, 0, NULL, 0, &word, 1), name,
                "empty data status");
    check_equal(GUARD, word, name, "output after rejection");
}

int main(int argc, char **argv)
{
    static File clipped;
    static File control;

    if (argc != 3) {
        fprintf(stderr, "usage is native CLIPPED CONTROL\n");
        return 2;
    }
    load_file(argv[1], &clipped);
    load_file(argv[2], &control);

    check_clipped(&clipped);
    check_control(&control);
    /* Each call loads and unloads PDFium, so a failure must not break later
     * calls. */
    check_rejected();
    check_clipped(&clipped);
    return 0;
}
