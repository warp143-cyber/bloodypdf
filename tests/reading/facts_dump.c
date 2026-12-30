/*
 * Prints the raw words of bp_read_facts for test_reader_text.py, one per line.
 * Usage is facts_dump FILE HIDDEN_NAME, where the name may be empty. The PDFium library must sit beside this executable.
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

enum { MAX_FILE_BYTES = 32 * 1024 * 1024 };

int main(int argc, char **argv)
{
    static uint8_t bytes[MAX_FILE_BYTES];
    FILE *input = argc == 3 ? fopen(argv[1], "rb") : NULL;

    if (!input) {
        fprintf(stderr, "usage is facts_dump FILE HIDDEN_NAME\n");
        return 2;
    }
    const uint8_t *hidden = (const uint8_t *)argv[2];
    size_t hidden_len = strlen(argv[2]);
    size_t len = fread(bytes, 1, sizeof bytes, input);
    fclose(input);

    int64_t needed = bp_read_facts(bytes, len, hidden, hidden_len, NULL, 0);
    if (needed < 0) {
        fprintf(stderr, "status %" PRId64 "\n", needed);
        return 1;
    }
    int64_t *words = malloc((size_t)needed * sizeof *words);
    if (!words || bp_read_facts(bytes, len, hidden, hidden_len, words,
                                (size_t)needed) != needed)
        return 1;
    for (int64_t i = 0; i < needed; i++)
        printf("%" PRId64 "\n", words[i]);
    free(words);
    return 0;
}
