/* Text commands that work on bytes, as take and drop do. */
#include "cmdr.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define COMMAND(name) \
    static int name(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv, \
                    cmdr_value *result, char **error)

/* A result larger than this is more likely a typo than text. */
#define SIZE_LIMIT ((size_t)64 << 20)

COMMAND(index_command)
{
    if (argc != 2) return cmdr_error(error, "usage: str.index TEXT SUBSTRING");
    const char *found = strstr(cmdr_text_of(&argv[0]), cmdr_text_of(&argv[1]));
    if (!found) {
        char *a = cmdr_describe(&argv[1]), *b = cmdr_describe(&argv[0]);
        cmdr_error(error, "str.index: %s not found in %s", a, b);
        free(a);
        free(b);
        return CMDR_MISMATCH;
    }
    char text[32];
    snprintf(text, sizeof(text), "%zu", (size_t)(found - cmdr_text_of(&argv[0])));
    *result = cmdr_text(text, strlen(text));
    return 0;
}

static int limit(const char *name, size_t size, char **error)
{
    return size > SIZE_LIMIT ? cmdr_error(error, "%s: result exceeds %zu bytes", name, SIZE_LIMIT) : 0;
}

COMMAND(repeat_command)
{
    if (argc != 2) return cmdr_error(error, "usage: str.repeat TEXT N");
    size_t n = strlen(cmdr_text_of(&argv[0])), count;
    if (cmdr_natural(&argv[1], &count, error)) return 1;
    /* Any count of empty text is empty; the loop below would still run count times. */
    if (!n) count = 0;
    /* Compare by division, so n * count cannot overflow. */
    if (n && count > SIZE_LIMIT / n) return limit("str.repeat", SIZE_LIMIT + 1, error);
    char *text = cmdr_realloc(NULL, n * count + 1, 1);
    for (size_t i = 0; i < count; ++i) memcpy(text + i * n, cmdr_text_of(&argv[0]), n);
    text[n * count] = '\0';
    *result = cmdr_text_owned(text);
    return 0;
}

static int pad(int left, const char *name, size_t argc, const cmdr_value *argv,
               cmdr_value *result, char **error)
{
    if (argc < 2 || argc > 3) return cmdr_error(error, "usage: %s TEXT WIDTH [FILL]", name);
    size_t n = strlen(cmdr_text_of(&argv[0])), width;
    if (cmdr_natural(&argv[1], &width, error)) return 1;
    if (argc == 3 && strlen(cmdr_text_of(&argv[2])) != 1)
        return cmdr_error(error, "%s: FILL must be one byte", name);
    if (limit(name, width, error)) return 1;
    char fill = argc == 3 ? cmdr_text_of(&argv[2])[0] : ' ';
    size_t extra = width > n ? width - n : 0;
    char *text = cmdr_realloc(NULL, n + extra + 1, 1);
    memset(left ? text : text + n, fill, extra);
    memcpy(left ? text + extra : text, cmdr_text_of(&argv[0]), n);
    text[n + extra] = '\0';
    *result = cmdr_text_owned(text);
    return 0;
}
COMMAND(pad_left_command) { return pad(1, "str.pad-left", argc, argv, result, error); }
COMMAND(pad_right_command) { return pad(0, "str.pad-right", argc, argv, result, error); }

COMMAND(chars_command)
{
    if (argc != 1) return cmdr_error(error, "usage: str.chars TEXT");
    *result = cmdr_list();
    for (const char *p = cmdr_text_of(&argv[0]); *p; ++p) cmdr_push(result, cmdr_text(p, 1));
    return 0;
}

/* Bytes of text, or items of a list. Text is not split into lines. */
COMMAND(reverse_command)
{
    if (argc != 1 || (cmdr_kind_of(&argv[0]) != CMDR_TEXT && cmdr_kind_of(&argv[0]) != CMDR_LIST))
        return cmdr_error(error, "usage: str.reverse LIST_OR_TEXT");
    if (cmdr_kind_of(&argv[0]) == CMDR_TEXT) {
        size_t n = strlen(cmdr_text_of(&argv[0]));
        char *text = cmdr_strndup(cmdr_text_of(&argv[0]), n);
        for (size_t i = 0; i < n / 2; ++i) {
            char c = text[i];
            text[i] = text[n - 1 - i];
            text[n - 1 - i] = c;
        }
        *result = cmdr_text_owned(text);
        return 0;
    }
    cmdr_value list = cmdr_list();
    for (size_t i = cmdr_count(&argv[0]); i--;) {
        cmdr_value item;
        if (cmdr_clone(cmdr_item(&argv[0], i), &item, error)) { cmdr_free(&list); return 1; }
        cmdr_push(&list, item);
    }
    *result = list;
    return 0;
}

#define TEXT(n, u, lo, hi, d, f) {.name = n, .usage = u, .args = CMDR_ARGS(lo, hi), .docstring = d, .run = f, .text = 1}
static const cmdr_command commands[] = {
    TEXT("index", "index TEXT SUBSTRING", 2, 2, "Return the byte offset of SUBSTRING", index_command),
    TEXT("repeat", "repeat TEXT N", 2, 2, "Repeat TEXT N times", repeat_command),
    TEXT("pad-left", "pad-left TEXT WIDTH [FILL]", 2, 3, "Pad on the left to WIDTH bytes", pad_left_command),
    TEXT("pad-right", "pad-right TEXT WIDTH [FILL]", 2, 3, "Pad on the right to WIDTH bytes", pad_right_command),
    TEXT("chars", "chars TEXT", 1, 1, "List the bytes of TEXT", chars_command),
    {.name = "reverse", .usage = "reverse LIST_OR_TEXT", .args = CMDR_ARGS(1, 1),
     .docstring = "Reverse the items of a list or the bytes of text", .run = reverse_command},
};
const cmdr cmdr_ext_str = {commands, sizeof(commands) / sizeof(commands[0]), NULL};
