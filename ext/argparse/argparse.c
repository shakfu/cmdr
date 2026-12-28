/* Parse script arguments against a list of texts, each naming one argument. */
#include "cmdr.h"

#include <ctype.h>
#include <stdlib.h>
#include <string.h>

#define COMMAND(name) \
    static int name(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv, \
                    cmdr_value *result, char **error)

/* One SPEC item. All texts are owned. */
typedef struct {
    char *text;            /* As written, for usage. */
    char *shorter, *longer; /* "-j" and "--jobs"; both NULL for a positional. */
    char *key;             /* The dict key: "jobs", or a positional's name. */
    char *metavar, *fallback; /* An option's value and its default. */
    int optional, many;    /* A positional [NAME] or NAME... */
} item;

static void free_items(item *items, size_t n)
{
    for (size_t i = 0; i < n; ++i) {
        free(items[i].text);
        free(items[i].shorter);
        free(items[i].longer);
        free(items[i].key);
        free(items[i].metavar);
        free(items[i].fallback);
    }
    free(items);
}

static char *copy(const char *s, size_t n) { return cmdr_strndup(s, n); }

/* A letter, then letters, digits, '_', or '-'. */
static int name_ok(const char *s, size_t n)
{
    if (!n || !isalpha((unsigned char)s[0])) return 0;
    for (size_t i = 1; i < n; ++i)
        if (!isalnum((unsigned char)s[i]) && s[i] != '_' && s[i] != '-') return 0;
    return 1;
}

/* Returns 1 if text is not a valid item. */
static int read_item(const char *text, item *it)
{
    it->text = copy(text, strlen(text));
    const char *p = text;
    if (*p != '-') {
        size_t n = strlen(p);
        if (n > 1 && *p == '[' && p[n - 1] == ']') it->optional = 1, ++p, n -= 2;
        if (n > 3 && !memcmp(p + n - 3, "...", 3)) it->many = 1, n -= 3;
        if (!name_ok(p, n)) return 1;
        it->key = copy(p, n);
        return 0;
    }
    while (*p == '-') { /* -j --jobs */
        size_t n = strcspn(p, " ");
        int is_long = p[1] == '-';
        char **slot = is_long ? &it->longer : &it->shorter;
        if (*slot || !name_ok(p + 1 + is_long, n - 1 - (size_t)is_long) || (!is_long && n != 2)) return 1;
        *slot = copy(p, n);
        p += n;
        while (*p == ' ') ++p;
    }
    it->key = it->longer ? copy(it->longer + 2, strlen(it->longer) - 2) : copy(it->shorter + 1, 1);
    if (*p) { /* N, or N=DEFAULT, whose default may hold spaces. */
        size_t n = strcspn(p, "=");
        if (!name_ok(p, n)) return 1;
        it->metavar = copy(p, n);
        if (p[n]) it->fallback = copy(p + n + 1, strlen(p + n + 1));
    }
    return 0;
}

/* Read SPEC, and check that keys are unique and positionals unambiguous. */
static item *read_spec(const char *name, const cmdr_value *spec, size_t *count, char **error)
{
    *count = 0;
    if (cmdr_kind_of(spec) != CMDR_LIST) {
        cmdr_error(error, "%s: SPEC must be a list", name);
        return NULL;
    }
    size_t n = cmdr_count(spec);
    item *items = cmdr_realloc(NULL, n, sizeof(*items));
    const char *open = NULL; /* An optional or repeated positional. */
    for (size_t i = 0; i < n; ++i) {
        const cmdr_value *v = cmdr_item(spec, i);
        items[i] = (item){0};
        ++*count;
        const char *text = cmdr_kind_of(v) == CMDR_TEXT ? cmdr_text_of(v) : "";
        item *it = &items[i];
        int failed = 0;
        if (read_item(text, it)) failed = cmdr_error(error, "%s: invalid SPEC item '%s'", name, text);
        for (size_t j = 0; j < i && !failed; ++j)
            if (!strcmp(items[j].key, it->key)
                || (it->shorter && items[j].shorter && !strcmp(items[j].shorter, it->shorter)))
                failed = cmdr_error(error, "%s: SPEC defines '%s' twice", name, text);
        if (!failed && !it->shorter && !it->longer) {
            if (open) failed = cmdr_error(error, "%s: SPEC item '%s' cannot follow '%s'", name, text, open);
            if (it->optional || it->many) open = it->text;
        }
        if (failed) { free_items(items, *count); return NULL; }
    }
    return items;
}

static void put(char **out, const char *a, const char *b, const char *c)
{
    size_t n = *out ? strlen(*out) : 0;
    *out = cmdr_realloc(*out, n + strlen(a) + strlen(b) + strlen(c) + 1, 1);
    strcat(strcat(strcpy(*out + n, a), b), c);
}

/* "[-j --jobs N=4] TARGET": options in brackets, then positionals. */
static char *usage_of(const item *items, size_t n)
{
    char *out = NULL;
    put(&out, "", "", "");
    for (int pass = 0; pass < 2; ++pass)
        for (size_t i = 0; i < n; ++i) {
            int option = items[i].shorter || items[i].longer;
            if (option == pass) continue;
            put(&out, *out ? " " : "", option ? "[" : "", items[i].text);
            if (option) put(&out, "]", "", "");
        }
    return out;
}

/* Whether arg is an option, not a value: '-5' and '-' are values. */
static int is_option(const char *arg)
{
    return arg[0] == '-' && arg[1] && !isdigit((unsigned char)arg[1]) && arg[1] != '.';
}

static void put_copy(cmdr_value *dict, const char *key, const char *text)
{
    cmdr_dict_put(dict, key, cmdr_text(text, strlen(text)));
}

/* Set dict from args; returns 1 with *problem set, without usage. */
static int parse(const item *items, size_t n, const cmdr_value *args, cmdr_value *dict, char **problem)
{
    for (size_t i = 0; i < n; ++i)
        if (items[i].fallback) put_copy(dict, items[i].key, items[i].fallback);
    size_t position = 0, count = cmdr_count(args);
    int only_values = 0;
    for (size_t a = 0; a < count; ++a) {
        const cmdr_value *v = cmdr_item(args, a);
        if (cmdr_kind_of(v) != CMDR_TEXT) return cmdr_error(problem, "argument %zu is not text", a + 1);
        const char *arg = cmdr_text_of(v);
        if (!only_values && !strcmp(arg, "--")) { only_values = 1; continue; }
        if (!only_values && is_option(arg)) {
            size_t length = arg[1] == '-' ? strcspn(arg, "=") : strlen(arg), i = 0;
            for (; i < n; ++i) {
                const char *name = arg[1] == '-' ? items[i].longer : items[i].shorter;
                if (name && strlen(name) == length && !strncmp(name, arg, length)) break;
            }
            if (i == n) return cmdr_error(problem, "unknown option %s", arg);
            const char *value = arg[length] ? arg + length + 1 : NULL;
            if (!items[i].metavar) {
                if (value) return cmdr_error(problem, "%.*s takes no value", (int)length, arg);
                put_copy(dict, items[i].key, "1");
                continue;
            }
            if (!value) {
                const cmdr_value *next = a + 1 < count ? cmdr_item(args, a + 1) : NULL;
                if (!next || cmdr_kind_of(next) != CMDR_TEXT || is_option(cmdr_text_of(next)))
                    return cmdr_error(problem, "%s needs %s", arg, items[i].metavar);
                value = cmdr_text_of(next);
                ++a;
            }
            put_copy(dict, items[i].key, value);
            continue;
        }
        while (position < n && (items[position].shorter || items[position].longer)) ++position;
        if (position == n) return cmdr_error(problem, "unexpected argument %s", arg);
        const item *it = &items[position];
        if (!it->many) { put_copy(dict, it->key, arg); ++position; continue; }
        const cmdr_value *old = cmdr_dict_get(dict, it->key);
        cmdr_value list = cmdr_list();
        if (old && cmdr_clone(old, &list, problem)) return 1;
        cmdr_push(&list, cmdr_text(arg, strlen(arg)));
        cmdr_dict_put(dict, it->key, list);
    }
    for (size_t i = 0; i < n; ++i) {
        if (items[i].shorter || items[i].longer || cmdr_dict_get(dict, items[i].key)) continue;
        if (!items[i].optional) return cmdr_error(problem, "missing %s", items[i].key);
        if (items[i].many) cmdr_dict_put(dict, items[i].key, cmdr_list());
    }
    return 0;
}

COMMAND(parse_command)
{
    if (argc != 2) return cmdr_error(error, "usage: argparse.parse ARGS SPEC");
    if (cmdr_kind_of(&argv[0]) != CMDR_LIST) return cmdr_error(error, "argparse.parse: ARGS must be a list");
    size_t n;
    item *items = read_spec("argparse.parse", &argv[1], &n, error);
    if (!items) return 1;
    *result = cmdr_dict();
    char *problem = NULL;
    int failed = parse(items, n, &argv[0], result, &problem);
    if (failed) {
        char *usage = usage_of(items, n);
        cmdr_error(error, "%s\nusage: %s", problem, usage);
        free(usage);
        free(problem);
        cmdr_free(result);
    }
    free_items(items, n);
    return failed;
}

COMMAND(usage_command)
{
    if (argc != 1) return cmdr_error(error, "usage: argparse.usage SPEC");
    size_t n;
    item *items = read_spec("argparse.usage", &argv[0], &n, error);
    if (!items) return 1;
    *result = cmdr_text_owned(usage_of(items, n));
    free_items(items, n);
    return 0;
}

static const cmdr_command commands[] = {
    {.name = "parse", .usage = "parse ARGS SPEC", .args = CMDR_ARGS(2, 2),
     .docstring = "Return ARGS as a dict, by the options and positionals SPEC lists", .run = parse_command},
    {.name = "usage", .usage = "usage SPEC", .args = CMDR_ARGS(1, 1),
     .docstring = "Return SPEC as one line of usage", .run = usage_command},
};
const cmdr cmdr_ext_argparse = {commands, sizeof(commands) / sizeof(commands[0]), NULL};
