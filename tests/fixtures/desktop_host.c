/* Scripted test double for the desktop native interface. Never ship this file.
 *
 * Standard input holds one action per line, with tab-separated fields in UTF-8:
 *     add PATH | save PATH | move FROM TO | delete AT | duplicate AT
 *     turn AT QUARTERS | crop AT LEFT,TOP,RIGHT,BOTTOM
 *     undo | redo | select AT | target TEXT | save-target TEXT | photos TEXT | quit
 * TEXT may be empty, but its tab is required. End of input also quits.
 * A line before a save makes that save see Escape at one cancellation check only:
 *     cancel-next    the first check, after preparation
 *     cancel-staged  the second check, after the staged write and before publication
 *
 * Standard output holds one record per line, each starting with "replay":
 *     open | next | preview HEX | close
 *     compare 0 | compare 1 | compare 2 HEX
 *     update PAGES SELECTED FLAGS STATUS_HEX OPTIONS_HEX
 * Compare 0 clears the comparison, 1 shows the preview on both sides and 2 carries the
 * After PDF. It follows any preview and precedes the update for the same action.
 * OPTIONS_HEX is the photo settings text the host holds at that update. It may be empty.
 * A malformed script or a misuse of the interface ends the process with code 70.
 */

#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int32_t bp_ui_open(void);
int32_t bp_ui_next(void);
uint64_t bp_ui_a(void);
uint64_t bp_ui_b(void);
uint64_t bp_ui_len(void);
void bp_ui_copy(uint8_t *out, size_t n);
void bp_ui_update(uint64_t pages, uint64_t selected, uint64_t flags,
                  const uint8_t *status, size_t n);
void bp_ui_photo_options(const uint8_t *options, size_t n);
void bp_ui_preview(const uint8_t *pdf, size_t n);
void bp_ui_compare(uint64_t mode, const uint8_t *pdf, size_t n);
void bp_ui_close(void);

enum { LINE_CAPACITY = 65536, HEX_CAPACITY = 8192, FAILURE_CODE = 70 };

struct action {
    const char *name;
    int32_t code;
    int numbers;
    int has_text;
};

static const struct action ACTIONS[] = {
    {"quit", 0, 0, 0},   {"add", 1, 0, 1},       {"save", 2, 0, 1},
    {"move", 3, 2, 0},   {"delete", 4, 1, 0},    {"duplicate", 5, 1, 0},
    {"undo", 6, 0, 0},   {"redo", 7, 0, 0},      {"select", 8, 1, 0},
    {"target", 9, 0, 1}, {"save-target", 9, 0, 1}, {"photos", 12, 0, 1}, {"add-more", 1, 0, 1},
    {"turn", 13, 2, 0},   {"crop", 14, 1, 1},
};

static char line[LINE_CAPACITY];
static uint64_t arguments[2];
static const char *text = "";
static size_t text_length;
static uint8_t photo_options[LINE_CAPACITY];
static size_t photo_options_length;
static int has_photo_options;
static int cancel_countdown; /* Checks left until Escape is reported. 0 means never. */
static int is_open;
static int has_quit;

static void require(int condition, const char *message)
{
    if (!condition) {
        fflush(stdout);
        fprintf(stderr, "desktop_host: %s\n", message);
        exit(FAILURE_CODE);
    }
}

static void end_record(void)
{
    putchar('\n');
    require(fflush(stdout) == 0, "cannot write a record");
}

static void write_hex(const uint8_t *data, size_t n)
{
    static const char digits[] = "0123456789abcdef";
    char chunk[HEX_CAPACITY];
    size_t used = 0;

    require(data != NULL || n == 0, "null buffer with a length");
    for (size_t index = 0; index < n; index++) {
        chunk[used++] = digits[data[index] >> 4];
        chunk[used++] = digits[data[index] & 15];
        if (used == sizeof chunk) {
            fwrite(chunk, 1, used, stdout);
            used = 0;
        }
    }
    fwrite(chunk, 1, used, stdout);
}

/* Read one line without its ending. Return 0 at the end of input. */
static int read_line(void)
{
    size_t length;

    if (fgets(line, sizeof line, stdin) == NULL) {
        require(!ferror(stdin), "cannot read the script");
        return 0;
    }
    length = strlen(line);
    require(length > 0 && line[length - 1] == '\n', "unterminated or long line");
    line[--length] = '\0';
    if (length > 0 && line[length - 1] == '\r') {
        line[--length] = '\0';
    }
    return 1;
}

static const struct action *find_action(const char *name)
{
    for (size_t index = 0; index < sizeof ACTIONS / sizeof ACTIONS[0]; index++) {
        if (strcmp(ACTIONS[index].name, name) == 0) {
            return &ACTIONS[index];
        }
    }
    return NULL;
}

/* Read the position at *cursor and move the cursor to the next field, or NULL. */
static uint64_t read_position(char **cursor)
{
    char *end = NULL;
    uint64_t value;

    require(*cursor != NULL, "missing position");
    require(**cursor >= '0' && **cursor <= '9', "invalid position");
    errno = 0;
    value = strtoull(*cursor, &end, 10);
    require(errno != ERANGE, "invalid position");
    require(*end == '\0' || *end == '\t', "invalid position");
    *cursor = *end == '\t' ? end + 1 : NULL;
    return value;
}

int32_t bp_ui_open(void)
{
    require(!is_open && !has_quit, "opened twice");
    is_open = 1;
    fputs("replay\topen", stdout);
    end_record();
    return 1;
}

int32_t bp_ui_next(void)
{
    const struct action *action;
    char *rest;

    require(is_open && !has_quit, "next called outside a session");
    fputs("replay\tnext", stdout);
    end_record();
    arguments[0] = arguments[1] = 0;
    text = "";
    text_length = 0;
    cancel_countdown = 0; /* An unused cancellation must not reach a later save. */
    if (!read_line()) {
        has_quit = 1;
        return 0;
    }
    if (strcmp(line, "cancel-next") == 0) {
        cancel_countdown = 1;
    } else if (strcmp(line, "cancel-staged") == 0) {
        cancel_countdown = 2;
    }
    if (cancel_countdown > 0) {
        require(read_line(), "missing save after a cancel line");
    }
    rest = strchr(line, '\t');
    if (rest != NULL) {
        *rest++ = '\0';
    }
    require(!cancel_countdown || strcmp(line, "save") == 0, "missing save after a cancel line");
    action = find_action(line);
    require(action != NULL, "unknown action");
    if (strcmp(line, "add-more") == 0 || strcmp(line, "save-target") == 0) arguments[1] = 1;
    for (int index = 0; index < action->numbers; index++) {
        arguments[index] = read_position(&rest);
    }
    if (action->has_text) {
        require(rest != NULL, "missing text");
        text = rest;
        text_length = strlen(rest);
        rest = NULL;
    }
    require(rest == NULL, "unexpected field");
    has_quit = action->code == 0;
    return action->code;
}

uint64_t bp_ui_a(void)
{
    return arguments[0];
}

uint64_t bp_ui_b(void)
{
    return arguments[1];
}

uint64_t bp_ui_len(void)
{
    return (uint64_t)text_length;
}

void bp_ui_copy(uint8_t *out, size_t n)
{
    require(n <= text_length, "copy exceeds the event text");
    require(out != NULL || n == 0, "copy into a null buffer");
    if (n > 0) {
        memcpy(out, text, n);
    }
}

void bp_ui_update(uint64_t pages, uint64_t selected, uint64_t flags,
                  const uint8_t *status, size_t n)
{
    require(is_open, "update called outside a session");
    require(has_photo_options, "update called before photo options");
    printf("replay\tupdate\t%llu\t%llu\t%llu\t", (unsigned long long)pages,
           (unsigned long long)selected, (unsigned long long)flags);
    write_hex(status, n);
    putchar('\t');
    write_hex(photo_options, photo_options_length);
    end_record();
}

void bp_ui_preview(const uint8_t *pdf, size_t n)
{
    require(is_open, "preview called outside a session");
    fputs("replay\tpreview\t", stdout);
    write_hex(pdf, n);
    end_record();
}

/* Only mode 2 carries bytes. They are written out before the call returns. */
void bp_ui_compare(uint64_t mode, const uint8_t *pdf, size_t n)
{
    require(is_open, "compare called outside a session");
    require(mode <= 2, "unknown compare mode");
    require((mode == 2) == (n > 0), "compare bytes do not match the mode");
    printf("replay\tcompare\t%llu", (unsigned long long)mode);
    if (mode == 2) {
        putchar('\t');
        write_hex(pdf, n);
    }
    end_record();
}

void bp_ui_close(void)
{
    require(is_open && has_quit, "closed before quitting");
    is_open = 0;
    fputs("replay\tclose", stdout);
    end_record();
}

/* The event replay host has no rasterizer. Real page rendering has separate tests. */
uint64_t bp_image_start(const uint8_t *pdf, size_t n, uint64_t index, uint64_t format)
{
    (void)pdf;
    (void)n;
    (void)index;
    (void)format;
    return 0;
}

void bp_image_copy(uint8_t *dest, size_t n)
{
    (void)dest;
    (void)n;
    require(0, "copy requested with no rendered page");
}

int32_t bp_ui_cancel_pending(void) {
    if (cancel_countdown == 0) {
        return 0;
    }
    cancel_countdown--;
    return cancel_countdown == 0;
}

/* Keep a copy, because the caller's buffer is valid only during this call. */
void bp_ui_photo_options(const uint8_t *options, size_t n)
{
    require(is_open, "photo options sent outside a session");
    require(options != NULL || n == 0, "missing photo options");
    require(n <= sizeof photo_options, "photo options are too long");
    if (n > 0) {
        memcpy(photo_options, options, n);
    }
    photo_options_length = n;
    has_photo_options = 1;
}
