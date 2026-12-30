/* Shell-style path expansion, as Python's glob.glob with recursive=True.
 * glob(3) matches everything but "**", which walks the tree here. */
#define _POSIX_C_SOURCE 200809L
#include "cmdr.h"

#include <dirent.h>
#include <glob.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static char *concat(const char *a, const char *b, const char *c)
{
    size_t n = strlen(a), m = strlen(b), k = strlen(c);
    char *text = cmdr_realloc(NULL, n + m + k + 1, 1);
    memcpy(text, a, n);
    memcpy(text + n, b, m);
    memcpy(text + n + m, c, k + 1);
    return text;
}

static int fail(const char *pattern, const char *why, char **error)
{
    return cmdr_error(error, "glob.glob %s: %s", pattern, why);
}

/* Whether a wildcard in pattern matched "." or "..", which glob(3) allows
 * and Python does not. */
static int dot_matched(const char *pattern, const char *path)
{
    for (;;) {
        pattern += strspn(pattern, "/");
        path += strspn(path, "/");
        size_t n = strcspn(pattern, "/"), k = strcspn(path, "/");
        if (!n || !k) return 0;
        size_t plain = strcspn(pattern, "*?[");
        if (plain < n && (k == 1 || k == 2) && !strncmp(path, "..", k)) return 1;
        pattern += n;
        path += k;
    }
}

/* Append the paths that match pattern, which has no "**" component. */
static int match(const char *pattern, cmdr_value *list, char **error)
{
    glob_t found;
    int status = glob(pattern, GLOB_NOSORT, NULL, &found);
    if (status == GLOB_NOMATCH) return 0;
    if (status) return fail(pattern, status == GLOB_NOSPACE ? "out of memory" : "read failed", error);
    size_t n = strlen(pattern);
    for (size_t i = 0; i < found.gl_pathc; ++i) {
        const char *path = found.gl_pathv[i];
        struct stat info;
        /* For "a.c/", glibc returns the file a.c. */
        if (n && pattern[n - 1] == '/' && (stat(path, &info) || !S_ISDIR(info.st_mode))) continue;
        if (!dot_matched(pattern, path)) cmdr_push(list, cmdr_text(path, strlen(path)));
    }
    globfree(&found);
    return 0;
}

/* The first component of pattern that is "**", or NULL. */
static const char *recursive(const char *pattern)
{
    for (const char *p = pattern; (p = strstr(p, "**")); ++p)
        if ((p == pattern || p[-1] == '/') && (!p[2] || p[2] == '/')) return p;
    return NULL;
}

/* path as a pattern that matches only itself. */
static char *escape(const char *path)
{
    char *text = cmdr_realloc(NULL, 2 * strlen(path) + 1, 1), *out = text;
    for (; *path; ++path) {
        if (strchr("*?[]\\", *path)) *out++ = '\\';
        *out++ = *path;
    }
    *out = '\0';
    return text;
}

static int expand(const char *pattern, cmdr_value *list, char **error);

/* Match rest, the pattern after "**", in directory base, "" or ending in '/',
 * and in each below it. A NULL rest matches every path. Dotfiles are skipped,
 * and links not followed, since a link to an ancestor would make a loop. */
static int descend(const char *base, const char *rest, cmdr_value *list, char **error)
{
    if (cmdr_interrupted()) return fail(base, "interrupted", error);
    if (rest && !*rest) {
        if (*base) cmdr_push(list, cmdr_text(base, strlen(base)));
    } else if (rest) {
        char *literal = escape(base), *pattern = concat(literal, rest, "");
        int status = expand(pattern, list, error);
        free(literal);
        free(pattern);
        if (status) return status;
    }
    DIR *directory = opendir(*base ? base : ".");
    if (!directory) return 0; /* As glob(3) skips what it cannot read. */
    cmdr_value below = cmdr_list(); /* Read whole, so one directory is open at a time. */
    for (struct dirent *entry; (entry = readdir(directory));) {
        if (entry->d_name[0] == '.') continue;
        char *path = concat(base, entry->d_name, "");
        struct stat info;
        if (!lstat(path, &info)) {
            if (!rest) cmdr_push(list, cmdr_text(path, strlen(path)));
            if (S_ISDIR(info.st_mode)) cmdr_push(&below, cmdr_text_owned(concat(path, "/", "")));
        }
        free(path);
    }
    closedir(directory);
    int status = 0;
    for (size_t i = 0; i < cmdr_count(&below) && !status; ++i)
        status = descend(cmdr_text_of(cmdr_item(&below, i)), rest, list, error);
    cmdr_free(&below);
    return status;
}

/* Append the paths that match pattern, unsorted and perhaps repeated. */
static int expand(const char *pattern, cmdr_value *list, char **error)
{
    const char *at = recursive(pattern);
    if (!at) return match(pattern, list, error);
    const char *rest = at[2] ? at + 3 : NULL;
    while (rest) { /* "**" repeated matches what one does. */
        rest += strspn(rest, "/");
        if (strncmp(rest, "**", 2) || (rest[2] && rest[2] != '/')) break;
        rest = rest[2] ? rest + 3 : NULL;
    }
    if (at == pattern) return descend("", rest, list, error);
    char *before = cmdr_strndup(pattern, (size_t)(at - pattern)); /* Ends in '/': directories. */
    cmdr_value bases = cmdr_list();
    int status = match(before, &bases, error);
    for (size_t i = 0; i < cmdr_count(&bases) && !status; ++i) {
        const char *base = cmdr_text_of(cmdr_item(&bases, i));
        if (!rest) cmdr_push(list, cmdr_text(base, strlen(base)));
        status = descend(base, rest, list, error);
    }
    cmdr_free(&bases);
    free(before);
    return status;
}

static int by_text(const void *a, const void *b)
{
    return strcmp(cmdr_text_of(a), cmdr_text_of(b));
}

/* The texts of list, sorted, each once: two "**" can reach one path twice. */
static cmdr_value sorted(cmdr_value *list)
{
    size_t n = cmdr_count(list);
    cmdr_value out = cmdr_list(), *items = cmdr_realloc(NULL, n ? n : 1, sizeof(*items));
    for (size_t i = 0; i < n; ++i) items[i] = cmdr_take(list, i);
    qsort(items, n, sizeof(*items), by_text);
    for (size_t i = 0; i < n; ++i) {
        size_t have = cmdr_count(&out);
        if (have && !by_text(cmdr_item(&out, have - 1), &items[i])) cmdr_free(&items[i]);
        else cmdr_push(&out, items[i]);
    }
    free(items);
    cmdr_free(list);
    return out;
}

static int glob_command(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv,
                        cmdr_value *result, char **error)
{
    if (argc != 1) return cmdr_error(error, "usage: glob.glob PATTERN");
    cmdr_value list = cmdr_list();
    if (expand(cmdr_text_of(&argv[0]), &list, error)) {
        cmdr_free(&list);
        return 1;
    }
    *result = sorted(&list);
    return 0;
}

static const cmdr_command commands[] = {
    {.name = "glob", .usage = "glob PATTERN", .args = CMDR_ARGS(1, 1),
     .docstring = "List the paths that match PATTERN, sorted; ** matches directories at any depth",
     .run = glob_command, .text = 1},
};
const cmdr cmdr_ext_glob = {commands, sizeof(commands) / sizeof(commands[0]), NULL};
