#define _POSIX_C_SOURCE 200809L /* clock_gettime. */
#define _DARWIN_C_SOURCE /* malloc/malloc.h needs it beside _POSIX_C_SOURCE. */
#include "cmdr.h"

#include <ctype.h>
#include <math.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#if defined(__APPLE__)
#include <malloc/malloc.h>
#elif defined(__GLIBC__)
#include <malloc.h>
#endif

/* Recursion limits: calls and sub-pipelines together, and block literals,
 * nest at most MAX_CALL_DEPTH deep, and cmdr_clone rejects values nested more than
 * MAX_VALUE_DEPTH deep. Every stage clones its input or builds flat lists, so
 * value depth stays bounded. */
enum { MAX_CALL_DEPTH = 128, MAX_VALUE_DEPTH = 1024 };

/* Calls and sub-pipelines in progress on this thread. Both recurse through
 * evaluate, so one count bounds the stack. */
static _Thread_local unsigned call_depth;
/* Block bodies running since this thread's current cmdr_eval began. */
static _Thread_local unsigned block_depth;

/* The failure being recorded on this thread. Compiling sets its position
 * before each check, so the last one stands. A running stage sets it when it
 * fails, unless a stage inside it, from the same line, already has. */
static _Thread_local struct {
    cmdr_failure out;
    const char *command; /* The failed stage's, until finish_line copies it. */
    int located;         /* A stage in progress has recorded its failure. */
    uint64_t line;       /* The line being compiled or run; 0 for none. */
} failure;
/* Numbers lines across threads, since a def may outlive its line's thread. */
static _Atomic uint64_t lines_begun;

static void failing_at(cmdr_failure_kind kind, size_t start, size_t end)
{
    failure.out.kind = kind;
    failure.out.start = start;
    failure.out.end = end;
    failure.out.command[0] = failure.out.usage[0] = failure.out.path[0] = '\0';
    failure.command = NULL;
}

static void failing_command(const char *name, const char *usage)
{
    snprintf(failure.out.command, sizeof(failure.out.command), "%s", name);
    snprintf(failure.out.usage, sizeof(failure.out.usage), "%s", usage ? usage : "");
}

/* Start a line, returning the one it interrupts, for finish_line. */
static uint64_t begin_line(void)
{
    uint64_t outer = failure.line;
    failure.line = atomic_fetch_add(&lines_begun, 1) + 1;
    return outer;
}

static void position(const char *text, size_t offset, unsigned long *line, unsigned long *column)
{
    *line = *column = 1;
    for (size_t i = 0; i < offset && text[i]; ++i) {
        if (text[i] == '\n') ++*line, *column = 1;
        else ++*column;
    }
}

/* Complete the record of the line text, which ended with status. */
static void finish_line(const cmdr *repl, const char *text, int status, int checked, uint64_t outer)
{
    cmdr_failure *f = &failure.out;
    if (!status) {
        f->kind = 0;
    } else {
        /* A path means an imported or loaded script placed it. */
        if (!f->path[0]) {
            if (failure.command) {
                const cmdr_command *c = cmdr_find(repl, failure.command);
                failing_command(failure.command, !c ? NULL : c->usage ? c->usage : c->name);
            }
            position(text, f->start, &f->line, &f->column);
            position(text, f->end, &f->end_line, &f->end_column);
        }
        if (cmdr_over_limit()) f->kind = CMDR_FAILURE_LIMIT;
        else if (cmdr_interrupted()) f->kind = CMDR_FAILURE_INTERRUPTED;
        else if (!checked && f->kind >= CMDR_FAILURE_ERROR)
            f->kind = status == CMDR_MISMATCH ? CMDR_FAILURE_MISMATCH : CMDR_FAILURE_ERROR;
        f->checked = checked;
    }
    failure.command = NULL;
    failure.line = outer;
    failure.located = 0; /* Its offsets are not into the outer line. */
}

void cmdr_place_failure(const char *path, unsigned long first, int in_line)
{
    cmdr_failure *f = &failure.out;
    if (!in_line || !f->kind) {
        *f = (cmdr_failure){.kind = CMDR_FAILURE_ERROR, .line = 1, .end_line = 1};
        f->path[0] = '\0';
    }
    if (!f->path[0]) {
        snprintf(f->path, sizeof(f->path), "%s", path);
        f->line += first - 1;
        f->end_line += first - 1;
    }
    failure.located = 1;
}

int cmdr_last_failure(cmdr_failure *out)
{
    *out = failure.out;
    return !out->kind;
}

static void (*out_of_memory)(void *data, size_t size);
static void *out_of_memory_data;

void cmdr_set_out_of_memory(void (*handler)(void *data, size_t size), void *data)
{
    out_of_memory = handler;
    out_of_memory_data = data;
}

static cmdr_trace_fn trace;
static void *trace_data;

void cmdr_set_trace(cmdr_trace_fn fn, void *data)
{
    trace = fn;
    trace_data = data;
}

static _Thread_local cmdr_limits limits;
_Atomic int cmdr_limiting;

double cmdr_now(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)t.tv_sec + (double)t.tv_nsec / 1e9;
}

size_t cmdr_heap(void)
{
#if defined(__APPLE__)
    malloc_statistics_t s;
    malloc_zone_statistics(NULL, &s);
    return s.size_in_use;
#elif defined(__GLIBC__)
#if __GLIBC_PREREQ(2, 33)
    struct mallinfo2 m = mallinfo2();
    return m.uordblks + m.hblkhd;
#else
    struct mallinfo m = mallinfo(); /* Wraps at 4 GB. */
    return (size_t)(unsigned)m.uordblks + (unsigned)m.hblkhd;
#endif
#else
    return 0;
#endif
}

void cmdr_begin_limits(double seconds, size_t bytes, cmdr_limits *outer)
{
    *outer = limits;
    double deadline = seconds > 0 ? cmdr_now() + seconds : 0;
    if (deadline && (!limits.deadline || deadline < limits.deadline)) limits.deadline = deadline;
    if (!bytes) return;
    size_t used = cmdr_heap(), ceiling = bytes < SIZE_MAX - used ? used + bytes : SIZE_MAX;
    if (limits.ceiling && limits.ceiling <= ceiling) return;
    limits.ceiling = ceiling;
    limits.spent = 0;
    limits.step = bytes / 16 > 65536 ? bytes / 16 : 65536; /* Measuring takes about 0.1 ms. */
}

void cmdr_end_limits(double seconds, size_t bytes, const cmdr_limits *outer, int status,
                     char **error)
{
    int over = limits.over;
    int own = over == CMDR_OVER_TIME ? limits.deadline != outer->deadline
                                     : limits.ceiling != outer->ceiling;
    limits = *outer;
    if (!over) return;
    if (!own) {
        limits.over = over;
        return;
    }
    if (!status) return;
    char *inner = *error, what[64];
    if (over == CMDR_OVER_TIME) snprintf(what, sizeof(what), "time limit of %g seconds", seconds);
    else snprintf(what, sizeof(what), "memory limit of %zu bytes", bytes);
    cmdr_error(error, "%s reached: %s", what, inner ? inner : "interrupted");
    free(inner);
}

int cmdr_over_limit(void)
{
    if (!limits.over && limits.deadline && cmdr_now() >= limits.deadline) limits.over = CMDR_OVER_TIME;
    return limits.over;
}

int cmdr_over_memory(void) { return limits.over == CMDR_OVER_MEMORY; }
double cmdr_deadline(void) { return limits.deadline ? limits.deadline : INFINITY; }

/* The line goes over its limit; its command finishes, since an allocation
 * cannot fail. */
static void spend(size_t n)
{
    if ((limits.spent += n + 16) < limits.step) return; /* 16 for malloc's own use. */
    limits.spent = 0;
    if (!limits.over && cmdr_heap() > limits.ceiling) limits.over = CMDR_OVER_MEMORY;
}

void *cmdr_realloc(void *p, size_t count, size_t size)
{
    /* Never a zero-byte request, whose realloc result may be NULL. */
    if (!count) count = 1;
    if (!size) size = 1;
    int fits = count <= SIZE_MAX / size;
    if (fits && (p = realloc(p, count * size))) {
        if (cmdr_limiting && limits.ceiling) spend(count * size);
        return p;
    }
    if (out_of_memory) out_of_memory(out_of_memory_data, fits ? count * size : SIZE_MAX);
    fputs("cmdr: out of memory\n", stderr);
    exit(1);
}

char *cmdr_strndup(const char *text, size_t n)
{
    char *copy = cmdr_realloc(NULL, n + 1, 1);
    memcpy(copy, text, n);
    copy[n] = '\0';
    return copy;
}

/* Hosts see cmdr_value as this shape; the layout must fit it exactly. */
typedef struct { void *reserved_[6]; } public_value;
_Static_assert(sizeof(cmdr_value) == sizeof(public_value), "cmdr_value size");
_Static_assert(_Alignof(cmdr_value) == _Alignof(public_value), "cmdr_value alignment");

cmdr_value cmdr_text(const char *text, size_t n)
{
    return (cmdr_value){.kind = CMDR_TEXT, .text = cmdr_strndup(text, n)};
}

cmdr_value cmdr_text_owned(char *text) { return (cmdr_value){.kind = CMDR_TEXT, .text = text}; }
cmdr_value cmdr_list(void) { return (cmdr_value){.kind = CMDR_LIST}; }
cmdr_value cmdr_dict(void) { return (cmdr_value){.kind = CMDR_DICT}; }

cmdr_kind cmdr_kind_of(const cmdr_value *value) { return value->kind; }

const char *cmdr_text_of(const cmdr_value *value)
{
    return value->kind == CMDR_TEXT || value->kind == CMDR_BLOCK ? value->text : NULL;
}

size_t cmdr_count(const cmdr_value *value)
{
    return value->kind == CMDR_LIST ? value->count : value->kind == CMDR_DICT ? value->count / 2 : 0;
}

const cmdr_value *cmdr_item(const cmdr_value *list, size_t i) { return &list->items[i]; }

cmdr_value cmdr_take(cmdr_value *list, size_t i)
{
    cmdr_unshare(list);
    cmdr_value item = list->items[i];
    list->items[i] = (cmdr_value){0};
    return item;
}

const char *cmdr_dict_key(const cmdr_value *dict, size_t i) { return dict->items[2 * i].text; }
const cmdr_value *cmdr_dict_value(const cmdr_value *dict, size_t i) { return &dict->items[2 * i + 1]; }

/* Items that copies of a list, dict, or block share. A copy sees its first
 * count items, so the copy that holds all used ones may append in place: the
 * others do not see the new item. Atomic, since a host may use copies on
 * different threads. */
typedef struct cmdr_store {
    atomic_size_t refs, used;
    atomic_uint depth; /* Levels of nesting below, at most; bounds recursion. */
    size_t capacity;
    cmdr_value items[];
} cmdr_store;

static cmdr_code *retain(cmdr_code *code);
static void release_code(cmdr_code *code);
static cmdr_value copy_of(const cmdr_value *value);

static unsigned depth_of(const cmdr_value *value)
{
    if (value->store) return atomic_load(&value->store->depth);
    unsigned depth = 0;
    for (size_t i = 0; i < value->count; ++i) { /* Borrowed items. */
        unsigned d = depth_of(&value->items[i]) + 1;
        if (d > depth) depth = d;
    }
    return depth;
}

/* A store for capacity items; realloc's old when it is not NULL. */
static cmdr_store *store_of(cmdr_store *old, size_t capacity)
{
    size_t slots = capacity + (sizeof(cmdr_store) + sizeof(cmdr_value) - 1) / sizeof(cmdr_value);
    cmdr_store *s = cmdr_realloc(old, slots < capacity ? SIZE_MAX : slots, sizeof(cmdr_value));
    if (!old) {
        atomic_init(&s->refs, 1);
        atomic_init(&s->used, 0);
        atomic_init(&s->depth, 0);
    }
    s->capacity = capacity;
    return s;
}

static void deepen(cmdr_store *s, const cmdr_value *item)
{
    unsigned d = depth_of(item) + 1, seen = atomic_load(&s->depth);
    while (d > seen && !atomic_compare_exchange_weak(&s->depth, &seen, d)) continue;
}

/* Copy value's items into a store of its own, with room for capacity. */
static void own(cmdr_value *value, size_t capacity)
{
    cmdr_value old = *value;
    cmdr_store *s = store_of(NULL, capacity);
    for (size_t i = 0; i < old.count; ++i) {
        s->items[i] = copy_of(&old.items[i]);
        deepen(s, &s->items[i]);
    }
    atomic_store(&s->used, old.count);
    value->store = s;
    value->items = s->items;
    if (old.store) cmdr_free(&(cmdr_value){.kind = CMDR_LIST, .store = old.store});
}

void cmdr_unshare(cmdr_value *value)
{
    if (value->store && atomic_load(&value->store->refs) > 1) own(value, value->count);
}

/* Whether value may hold s, looking at no more than *budget items. */
static int reaches(const cmdr_value *value, const cmdr_store *s, size_t *budget)
{
    if (value->store == s) return 1;
    for (size_t i = 0; i < value->count; ++i) {
        if (!*budget) return 1;
        --*budget;
        if (value->items[i].count && reaches(&value->items[i], s, budget)) return 1;
    }
    return 0;
}

void cmdr_push(cmdr_value *list, cmdr_value item)
{
    size_t end = list->count;
    cmdr_store *s = list->store;
    /* A store that held itself, as after push $xs $xs, would never be freed.
     * The budget keeps the check no slower than the copy it avoids. */
    size_t budget = end + 16;
    if (s && item.count && atomic_load(&s->refs) > 1 && reaches(&item, s, &budget)) {
        own(list, end + 1);
        s = list->store;
    }
    if (!s || end >= s->capacity || !atomic_compare_exchange_strong(&s->used, &end, end + 1)) {
        end = list->count;
        /* SIZE_MAX makes cmdr_realloc report the overflow. */
        size_t capacity = end < 4 ? 4 : end > SIZE_MAX / 4 ? SIZE_MAX : end * 2;
        if (s && atomic_load(&s->refs) == 1 && atomic_load(&s->used) == end) {
            list->store = s = store_of(s, capacity);
            list->items = s->items;
        } else {
            own(list, capacity);
            s = list->store;
        }
        atomic_store(&s->used, end + 1);
    }
    s->items[end] = item;
    deepen(s, &item);
    list->count = end + 1;
}

void cmdr_free(cmdr_value *value)
{
    if (value->code) release_code(value->code);
    cmdr_store *s = value->store;
    if (s && atomic_fetch_sub(&s->refs, 1) == 1) {
        size_t used = atomic_load(&s->used);
        for (size_t i = 0; i < used; ++i) cmdr_free(&s->items[i]);
        free(s);
    }
    free(value->text);
    *value = (cmdr_value){0};
}

static cmdr_value copy_of(const cmdr_value *value)
{
    cmdr_value out = *value;
    if (value->code) retain(value->code);
    if (value->text) out.text = cmdr_strndup(value->text, strlen(value->text));
    if (value->store) atomic_fetch_add(&value->store->refs, 1);
    else if (value->count) own(&out, value->count);
    return out;
}

int cmdr_clone(const cmdr_value *value, cmdr_value *out, char **error)
{
    if (depth_of(value) > MAX_VALUE_DEPTH) {
        *out = (cmdr_value){0};
        return cmdr_error(error, "value is nested too deeply");
    }
    *out = copy_of(value);
    return 0;
}

void cmdr_render(const cmdr_value *value, FILE *out)
{
    if (value->kind == CMDR_TEXT) fputs(value->text, out);
    if (value->kind == CMDR_BLOCK) fprintf(out, "{%s}", value->text);
    for (size_t i = 0; value->kind == CMDR_LIST && i < value->count; ++i) {
        cmdr_render(&value->items[i], out);
        fputc('\n', out);
    }
    for (size_t i = 0; value->kind == CMDR_DICT && i + 1 < value->count; i += 2) {
        const cmdr_value *v = &value->items[i + 1];
        fprintf(out, "%s\t", value->items[i].text);
        if (v->kind == CMDR_TEXT) fputs(v->text, out);
        else {
            char *d = cmdr_describe(v);
            fputs(d, out);
            free(d);
        }
        fputc('\n', out);
    }
}

static int renderable(const cmdr_value *value, unsigned depth, char **error)
{
    if (depth > MAX_VALUE_DEPTH) return cmdr_error(error, "value is nested too deeply");
    if (value->kind == CMDR_LIST)
        for (size_t i = 0; i < value->count; ++i)
            if (renderable(&value->items[i], depth + 1, error)) return 1;
    for (size_t i = 0; value->kind == CMDR_DICT && i + 1 < value->count; i += 2) {
        const char *key = value->items[i].text;
        const cmdr_value *v = &value->items[i + 1];
        if (v->kind != CMDR_TEXT) {
            char *d = cmdr_describe(v);
            int failed = cmdr_error(error, "cannot print dict: value of %s is %s; "
                                    "convert it to text first", key, d);
            free(d);
            return failed;
        }
        if (strpbrk(key, "\t\n"))
            return cmdr_error(error, "cannot print dict: key holds a tab or newline");
        if (strpbrk(v->text, "\t\n"))
            return cmdr_error(error, "cannot print dict: value of %s holds a tab or newline", key);
    }
    return 0;
}

int cmdr_renderable(const cmdr_value *value, char **error)
{
    return renderable(value, 0, error);
}

void cmdr_dict_put(cmdr_value *dict, const char *key, cmdr_value value)
{
    for (size_t i = 0; i + 1 < dict->count; i += 2)
        if (!strcmp(dict->items[i].text, key)) {
            cmdr_unshare(dict);
            cmdr_free(&dict->items[i + 1]);
            dict->items[i + 1] = value;
            deepen(dict->store, &value);
            return;
        }
    cmdr_push(dict, cmdr_text(key, strlen(key)));
    cmdr_push(dict, value);
}

const cmdr_value *cmdr_dict_get(const cmdr_value *dict, const char *key)
{
    for (size_t i = 0; i + 1 < dict->count; i += 2)
        if (!strcmp(dict->items[i].text, key)) return &dict->items[i + 1];
    return NULL;
}

typedef struct {
    char *data;
    size_t length;
} text_buffer;

static void append(text_buffer *b, const char *text, size_t n)
{
    b->data = cmdr_realloc(b->data, b->length + n + 1, 1);
    memcpy(b->data + b->length, text, n);
    b->data[b->length += n] = '\0';
}

/* Bounds on a description, so a file's text or a long list stays one line. */
enum { DESCRIBE_BYTES = 32, DESCRIBE_ITEMS = 5, DESCRIBE_DEPTH = 2 };

static void describe(const cmdr_value *value, unsigned depth, text_buffer *b)
{
    if (value->kind == CMDR_NONE) { append(b, "no value", 8); return; }
    if (value->kind == CMDR_DICT) {
        if (depth >= DESCRIBE_DEPTH) { append(b, "{...}", 5); return; }
        size_t n = value->count / 2;
        append(b, "dict {", 6);
        for (size_t i = 0; i < n && i < DESCRIBE_ITEMS; ++i) {
            if (i) append(b, ", ", 2);
            describe(&value->items[2 * i], depth + 1, b);
            append(b, ": ", 2);
            describe(&value->items[2 * i + 1], depth + 1, b);
        }
        if (n > DESCRIBE_ITEMS) {
            char more[48];
            append(b, more, (size_t)snprintf(more, sizeof(more), ", ... %zu entries", n));
        }
        append(b, "}", 1);
        return;
    }
    if (value->kind == CMDR_LIST) {
        if (depth >= DESCRIBE_DEPTH) { append(b, "[...]", 5); return; }
        append(b, "[", 1);
        for (size_t i = 0; i < value->count && i < DESCRIBE_ITEMS; ++i) {
            if (i) append(b, ", ", 2);
            describe(&value->items[i], depth + 1, b);
        }
        if (value->count > DESCRIBE_ITEMS) {
            char more[48];
            append(b, more, (size_t)snprintf(more, sizeof(more), ", ... %zu items", value->count));
        }
        append(b, "]", 1);
        return;
    }
    const char *text = value->text;
    size_t n = strlen(text), shown = n < DESCRIBE_BYTES ? n : DESCRIBE_BYTES;
    int block = value->kind == CMDR_BLOCK;
    /* Quote text that would not read back as one word. */
    int quote = !block && (!n || strpbrk(text, " \t\n'\"\\,[]{}|"));
    append(b, block ? "{" : "'", (size_t)(block || quote));
    for (size_t i = 0; i < shown; ++i) {
        if (text[i] == '\n') append(b, "\\n", 2);
        else if (text[i] == '\t') append(b, "\\t", 2);
        else if (quote && (text[i] == '\'' || text[i] == '\\')) {
            append(b, "\\", 1);
            append(b, &text[i], 1);
        } else append(b, &text[i], 1);
    }
    if (n > shown) append(b, "...", 3);
    /* A final newline is easy to miss and makes $ or equals fail. */
    if (n > shown && !block && text[n - 1] == '\n') append(b, "\\n", 2);
    append(b, block ? "}" : "'", (size_t)(block || quote));
}

char *cmdr_describe(const cmdr_value *value)
{
    text_buffer b = {0};
    describe(value, 0, &b);
    return b.data;
}

int cmdr_error(char **error, const char *format, ...)
{
    va_list args;
    va_start(args, format);
    int n = vsnprintf(NULL, 0, format, args);
    va_end(args);
    size_t size = n < 0 ? 1 : (size_t)n + 1;
    *error = cmdr_realloc(NULL, size, 1);
    va_start(args, format);
    if (vsnprintf(*error, size, format, args) < 0) **error = '\0';
    va_end(args);
    return 1;
}

typedef struct {
    char *text;      /* Literal text, a $name, or block source. */
    int ref;         /* An unquoted $name; compile sets slot or constant. */
    size_t slot;     /* Index of the name in the environment. */
    const cmdr_value *constant; /* A command's value, when no block declares the name. */
    int block;       /* text is the source of a { ... } block. */
    cmdr_code *code; /* The block, compiled. */
    int sub;         /* text is the source of a $( ... ) sub-pipeline. */
    struct program *pipeline; /* The sub-pipeline, compiled. */
    size_t start, end; /* Its place in the line. */
} word;

typedef struct {
    word *words;
    size_t count;
    int let; /* Its result becomes the value of the name let declares, not the next stage's input. */
} stage;

typedef struct program {
    stage *stages;
    size_t count;
    size_t lets; /* Stages with let set. */
    uint64_t line; /* The line it was written in; see failure. */
} program;

/* A compiled block, shared by every value made from it. */
struct cmdr_code {
    size_t refs;
    size_t params;   /* Declared parameters. */
    size_t required; /* Leading parameters without defaults. */
    char **defaults; /* Texts of the last params - required parameters. */
    int declared;    /* The source starts with "(...)", possibly empty. */
    const cmdr *scope; /* Names in body resolve here, where the block was written. */
    program body;
};

static void dispose(program *pg);

static cmdr_code *retain(cmdr_code *code)
{
    ++code->refs;
    return code;
}

static void free_defaults(cmdr_code *code)
{
    for (size_t i = 0; i < code->params - code->required; ++i) free(code->defaults[i]);
    free(code->defaults);
}

static void release_code(cmdr_code *code)
{
    if (--code->refs) return;
    dispose(&code->body);
    free_defaults(code);
    free(code);
}

static void dispose(program *pg)
{
    for (size_t i = 0; i < pg->count; ++i) {
        for (size_t j = 0; j < pg->stages[i].count; ++j) {
            word *w = &pg->stages[i].words[j];
            free(w->text);
            if (w->code) release_code(w->code);
            if (w->pipeline) {
                dispose(w->pipeline);
                free(w->pipeline);
            }
        }
        free(pg->stages[i].words);
    }
    free(pg->stages);
}

/* Length of the name at p: a letter, then letters, digits, '_' or '-'. */
static size_t identifier(const char *p)
{
    size_t n = 0;
    if (isalpha((unsigned char)*p))
        while (isalnum((unsigned char)p[n]) || p[n] == '_' || p[n] == '-') ++n;
    return n;
}

/* Lexemes: a word, a $name, a block, or a sub-pipeline. parse reads them
 * strictly and cmdr_scan tolerantly, so the parser, the REPL's highlighting,
 * and line splitting agree on where each one ends. */
typedef enum { LEX_WORD, LEX_REF, LEX_BLOCK, LEX_SUB } lexeme_kind;

typedef struct {
    lexeme_kind kind;
    size_t end;          /* Past the lexeme; n when a block or quote is unclosed. */
    size_t close;        /* A block's '}' or a sub-pipeline's ')', or n. */
    int plain;           /* A word without quotes or escapes. */
    int deep;            /* Brackets nest past MAX_CALL_DEPTH. */
    const char *problem; /* Why parse rejects it, or NULL. */
} lexeme;

/* Index of the bracket that closes the block, or sub-pipeline when sub, opened
 * before s[i]; n if none does. Blocks and sub-pipelines nest, and so do plain
 * parentheses inside a sub-pipeline. Quotes, escapes, and a comment where a
 * line or body starts hide brackets. Sets *deep when blocks and sub-pipelines
 * nest MAX_CALL_DEPTH deep, *in_quote if the text ends in a quote, and
 * *escaped_newline for a '\' before a newline. */
static size_t closing(const char *s, size_t i, size_t n, int sub, int *deep, int *in_quote,
                      int *escaped_newline)
{
    /* Per level: whether it is a sub-pipeline, and its open plain parentheses. */
    int subs[MAX_CALL_DEPTH];
    size_t parens[MAX_CALL_DEPTH];
    size_t levels = 1;
    subs[0] = sub;
    parens[0] = 0;
    char quote = 0;
    int start = 1, params = !sub; /* A body starts; a block may open with (params). */
    for (; i < n; ++i) {
        char c = s[i];
        if (c == '\\' && quote != '\'') {
            if (++i == n) break;
            if (s[i] == '\n') *escaped_newline = 1;
            start = params = 0;
            continue;
        }
        if (quote) { if (c == quote) quote = 0; continue; }
        if (isspace((unsigned char)c)) {
            if (c == '\n') start = 1, params = 0;
            continue;
        }
        if (start && c == '#') {
            while (i + 1 < n && s[i + 1] != '\n') ++i;
            continue;
        }
        if (params && c == '(') { /* Skip a parameter list that closes on its line. */
            size_t j = i + 1;
            while (j < n && s[j] != ')' && s[j] != '\n') ++j;
            params = 0;
            if (j < n && s[j] == ')') { i = j; continue; }
        }
        start = params = 0;
        int top = subs[levels - 1];
        int open_sub = c == '$' && i + 1 < n && s[i + 1] == '(';
        if (c == '{' || open_sub) {
            if (levels + 1 >= MAX_CALL_DEPTH) { *deep = 1; return n; }
            subs[levels] = open_sub;
            parens[levels++] = 0;
            i += open_sub;
            start = 1;
            params = !open_sub;
        } else if (c == '\'' || c == '"') {
            quote = c;
        } else if (top && c == '(') {
            ++parens[levels - 1];
        } else if (top && c == ')' && parens[levels - 1]) {
            --parens[levels - 1];
        } else if ((top && c == ')') || (!top && c == '}')) {
            if (!--levels) return i;
        }
    }
    *in_quote = quote != 0;
    return n;
}

/* Read the lexeme at s[i], i < n, not whitespace or '|'. Decode a word into
 * *text when text is non-NULL, and mark its quoted and escaped bytes in quoted
 * when quoted is non-NULL. */
static lexeme read_lexeme(const char *s, size_t i, size_t n, char **text, unsigned char *quoted)
{
    lexeme lx = {LEX_WORD, i, n, 1, 0, NULL};
    int sub = s[i] == '$' && i + 1 < n && s[i + 1] == '(';
    if (s[i] == '{' || sub) {
        lx.kind = sub ? LEX_SUB : LEX_BLOCK;
        int in_quote = 0, escaped_newline = 0;
        lx.close = closing(s, i + (sub ? 2 : 1), n, sub, &lx.deep, &in_quote, &escaped_newline);
        lx.end = lx.close < n ? lx.close + 1 : n;
        if (lx.deep) lx.problem = "blocks and sub-pipelines nested too deeply";
        else if (escaped_newline) lx.problem = "unfinished escape";
        else if (lx.close == n && in_quote) lx.problem = "unclosed quote";
        else if (lx.close == n) lx.problem = sub ? "unclosed '$('" : "unclosed '{'";
        else if (lx.end < n && !isspace((unsigned char)s[lx.end]) && s[lx.end] != '|')
            lx.problem = sub ? "expected a space after ')'" : "expected a space after '}'";
        return lx;
    }
    if (s[i] == '$') {
        lx.kind = LEX_REF;
        while (lx.end < n && !isspace((unsigned char)s[lx.end]) && s[lx.end] != '|') ++lx.end;
        return lx;
    }
    size_t used = 0, capacity = 0;
    char quote = 0;
    while (lx.end < n && (quote || (!isspace((unsigned char)s[lx.end]) && s[lx.end] != '|'))) {
        size_t at = lx.end;
        char c = s[lx.end++];
        int literal = 1; /* c is part of the word's text, not a quote mark. */
        int kept = 0; /* An unknown escape in double quotes keeps its backslash. */
        if (c == '\\' && quote != '\'') {
            lx.plain = 0;
            if (lx.end == n || s[lx.end] == '\n') { lx.problem = "unfinished escape"; break; }
            c = s[lx.end++];
            if (quote == '"' && c == 'n') c = '\n';
            else if (quote == '"' && c == 't') c = '\t';
            else kept = quote == '"' && !strchr("\\\"$", c);
        } else if (quote && c == quote) {
            quote = 0;
            literal = 0;
        } else if (!quote && (c == '\'' || c == '"')) {
            quote = c;
            literal = 0;
            lx.plain = 0;
        }
        if (quoted && (quote || !literal || lx.end - at == 2)) memset(quoted + at, 1, lx.end - at);
        if (text && literal) {
            if (used + 2 >= capacity) *text = cmdr_realloc(*text, capacity = capacity * 2 + 16, 1);
            if (kept) (*text)[used++] = '\\';
            (*text)[used++] = c;
        }
    }
    if (!lx.problem && quote) lx.problem = "unclosed quote";
    if (text) {
        if (!*text) *text = cmdr_realloc(NULL, 1, 1);
        (*text)[used] = '\0';
    }
    return lx;
}

/* Whether p ends a parameter: whitespace, ')', or the end of the text. */
static int param_end(const char *p)
{
    return !*p || isspace((unsigned char)*p) || *p == ')';
}

/* End of the comment at s[i], i < n: its line's end. A comment is '#' where a
 * line or a body starts; '#' elsewhere is text. */
static size_t comment_end(const char *s, size_t i, size_t n)
{
    while (i < n && s[i] != '\n') ++i;
    return i;
}

/* Check the reference at s[0, n), "$name" or "$MODULE.NAME". */
static int check_reference(const char *s, size_t n, char **error)
{
    if (n == 2 && s[1] == '_') return cmdr_error(error, "invalid reference '$_': nothing is bound to _");
    /* A reference may name a module's binding, so '.' joins identifiers. */
    size_t k = 0;
    for (size_t m; (m = identifier(s + 1 + k)) && 1 + (k += m) < n && s[1 + k] == '.';) ++k;
    if (n == 1 || 1 + k != n || s[n - 1] == '.')
        return cmdr_error(error, "invalid reference '%.*s': use $name, declared as "
                          "{ (name) ... } or bound by as; quote '$' for literal text", (int)n, s);
    return 0;
}

/* Parse the whole pipeline before performing any effects. A newline must be
 * next to '|' or the body's ends, so a missing '|' is an error, not an
 * argument; see docs/dev/multiline-blocks.md. base is line's place in the
 * whole line. */
static int parse(const char *line, size_t base, program *pg, char **error)
{
    *pg = (program){.stages = cmdr_realloc(NULL, 1, sizeof(stage)), .count = 1, .line = failure.line};
    pg->stages[0] = (stage){0};
    size_t n = strlen(line), i = 0;
    int line_start = 1, newline = 0, after_lexeme = 0;
    while (i < n) {
        stage *s = &pg->stages[pg->count - 1];
        if (isspace((unsigned char)line[i])) {
            if (line[i++] == '\n') line_start = newline = 1;
            continue;
        }
        if (line_start && line[i] == '#') {
            i = comment_end(line, i, n);
            continue;
        }
        line_start = 0;
        failing_at(CMDR_FAILURE_SYNTAX, base + i, base + i + 1);
        if (line[i] == '|') {
            if (!s->count) { cmdr_error(error, "expected a command before '|'"); goto fail; }
            pg->stages = cmdr_realloc(pg->stages, pg->count + 1, sizeof(stage));
            pg->stages[pg->count++] = (stage){0};
            newline = after_lexeme = 0;
            ++i;
            continue;
        }
        if (newline && after_lexeme) {
            cmdr_error(error, "newline inside a pipeline must be next to '|'");
            goto fail;
        }
        newline = 0;
        after_lexeme = 1;
        char *text = NULL;
        lexeme lx = read_lexeme(line, i, n, &text, NULL);
        failure.out.end = base + lx.end;
        word w = {0};
        if (lx.problem) {
            free(text);
            cmdr_error(error, "%s", lx.problem);
            goto fail;
        }
        if (lx.kind == LEX_WORD) {
            w.text = text;
        } else {
            free(text);
            if (lx.kind == LEX_REF) {
                if (check_reference(line + i, lx.end - i, error)) goto fail;
                w = (word){.text = cmdr_strndup(line + i + 1, lx.end - i - 1), .ref = 1};
            } else {
                size_t open = lx.kind == LEX_SUB ? 2 : 1;
                w = (word){.text = cmdr_strndup(line + i + open, lx.close - i - open),
                           .block = lx.kind == LEX_BLOCK, .sub = lx.kind == LEX_SUB};
            }
        }
        w.start = base + i;
        w.end = base + lx.end;
        s->words = cmdr_realloc(s->words, s->count + 1, sizeof(word));
        s->words[s->count++] = w;
        i = lx.end;
    }
    if (pg->count > 1 && !pg->stages[pg->count - 1].count) {
        cmdr_error(error, "expected a command after '|'");
        goto fail;
    }
    return 0;
fail:
    dispose(pg);
    return 1;
}

typedef int (*visitor)(const cmdr_token *, void *);

static int emit(visitor visit, void *data, cmdr_token_kind kind, size_t start, size_t end,
                int command, int plain)
{
    return visit(&(cmdr_token){kind, start, end, command, plain}, data);
}

/* Scan a pipeline in s[i, n), as parse reads it; a block's parameters are
 * read as compile_block reads them. Returns nonzero if visit stopped. */
static int scan(const char *s, size_t i, size_t n, unsigned char *quoted, visitor visit, void *data)
{
    int command = 1, line_start = 1;
    while (i < n) {
        if (isspace((unsigned char)s[i])) {
            if (s[i++] == '\n') line_start = 1;
            continue;
        }
        if (line_start && s[i] == '#') {
            size_t start = i;
            i = comment_end(s, i, n);
            if (emit(visit, data, CMDR_TOKEN_COMMENT, start, i, 0, 0)) return 1;
            continue;
        }
        line_start = 0;
        if (s[i] == '|') {
            if (emit(visit, data, CMDR_TOKEN_PIPE, i, i + 1, 0, 0)) return 1;
            command = 1;
            ++i;
            continue;
        }
        lexeme lx = read_lexeme(s, i, n, NULL, quoted);
        int nested = lx.kind == LEX_BLOCK || lx.kind == LEX_SUB;
        if (!nested || lx.deep) {
            cmdr_token_kind kind = lx.kind == LEX_REF ? CMDR_TOKEN_REFERENCE : CMDR_TOKEN_WORD;
            if (emit(visit, data, kind, i, lx.end, command, lx.plain && !nested)) return 1;
            command = 0;
            i = lx.end;
            continue;
        }
        int sub = lx.kind == LEX_SUB;
        size_t j = i + (sub ? 2 : 1);
        if (emit(visit, data, sub ? CMDR_TOKEN_SUB_OPEN : CMDR_TOKEN_BLOCK_OPEN, i, j, 0, 0)) return 1;
        while (!sub && j < lx.close && isspace((unsigned char)s[j])) ++j;
        if (!sub && j < lx.close && s[j] == '(') {
            if (emit(visit, data, CMDR_TOKEN_PARAMS_OPEN, j, j + 1, 0, 0)) return 1;
            for (++j; j < lx.close && s[j] != ')';) {
                if (isspace((unsigned char)s[j])) { ++j; continue; }
                size_t start = j;
                while (j < lx.close && !param_end(s + j) && s[j] != '=') ++j;
                if (emit(visit, data, CMDR_TOKEN_PARAM, start, j, 0, 1)) return 1;
                if (j < lx.close && s[j] == '=') { /* A default, an ordinary word. */
                    start = j;
                    while (j < lx.close && !param_end(s + j)) ++j;
                    if (emit(visit, data, CMDR_TOKEN_WORD, start, j, 0, 1)) return 1;
                }
            }
            if (j < lx.close) {
                if (emit(visit, data, CMDR_TOKEN_PARAMS_CLOSE, j, j + 1, 0, 0)) return 1;
                ++j;
            }
        }
        if (scan(s, j, lx.close, quoted, visit, data)) return 1;
        if (lx.close < n
            && emit(visit, data, sub ? CMDR_TOKEN_SUB_CLOSE : CMDR_TOKEN_BLOCK_CLOSE, lx.close,
                    lx.close + 1, 0, 0))
            return 1;
        command = 0;
        i = lx.end;
    }
    return 0;
}

void cmdr_scan(const char *text, size_t n, unsigned char *quoted,
               int (*visit)(const cmdr_token *, void *), void *data)
{
    if (quoted) memset(quoted, 0, n);
    scan(text, 0, n, quoted, visit, data);
}

const cmdr_command *cmdr_find(const cmdr *repl, const char *name)
{
    for (; repl; repl = repl->parent)
        for (size_t i = 0; i < repl->count; ++i)
            if (!strcmp(repl->commands[i].name, name)) return &repl->commands[i];
    return NULL;
}

/* Stage i receives the value of the stage before it. */
static int fed(const program *pg, size_t i)
{
    return i && !pg->stages[i - 1].let;
}

static int value_stage(const stage *s)
{
    return s->count == 1 && s->words[0].ref;
}

/* A stage's own errors point at all of it. */
static void failing_stage(cmdr_failure_kind kind, const stage *s)
{
    failing_at(kind, s->words[0].start, s->words[s->count - 1].end);
}

/* Names visible to a body, innermost last; a name's index is its slot. */
typedef struct {
    char *name;
    int used;
    size_t start; /* Its place in the line. */
} variable;

typedef struct {
    variable *names;
    size_t count;
} scope;

static void push_name(scope *sc, const char *name, size_t n, int used, size_t start)
{
    sc->names = cmdr_realloc(sc->names, sc->count + 1, sizeof(*sc->names));
    sc->names[sc->count++] = (variable){cmdr_strndup(name, n), used, start};
}

static void pop_names(scope *sc, size_t count)
{
    while (sc->count > count) free(sc->names[--sc->count].name);
}

/* The first name from outer that nothing refers to, or NULL. */
static const variable *unused_name(const scope *sc, size_t outer)
{
    for (size_t k = outer; k < sc->count; ++k)
        if (!sc->names[k].used) {
            failing_at(CMDR_FAILURE_NAME, sc->names[k].start,
                       sc->names[k].start + strlen(sc->names[k].name));
            return &sc->names[k];
        }
    return NULL;
}

static int compile_body(const cmdr *repl, const char *line, size_t base, scope *sc, program *pg,
                        char **error);
static size_t min_arity(const cmdr_code *code);
static size_t max_arity(const cmdr_code *code);
static int arity_error(const char *name, const cmdr_code *code, size_t argc, char **error);

/* Fail if command cannot take n arguments, a piped value included. */
static int check_count(const cmdr_command *command, size_t n, char **error)
{
    if (command->value)
        return n ? cmdr_error(error, "%s takes no arguments", command->name) : 0;
    if (command->block) {
        const cmdr_code *code = command->block->code;
        return n >= min_arity(code) && n <= max_arity(code) ? 0
            : arity_error(command->name, code, n, error);
    }
    const cmdr_args *args = &command->args;
    return !args->checked || (n >= args->min && n <= args->max) ? 0
        : cmdr_error(error, "usage: %s", command->usage ? command->usage : command->name);
}

/* Fail if the command at word at would call a block written in the stage with a
 * count it does not take. before is how many values precede the words. */
static int check_bodies(const cmdr_command *command, const stage *s, size_t at, size_t before,
                        char **error)
{
    if (!command->body.checked) return 0;
    size_t argc = before;
    cmdr_value *argv = cmdr_realloc(NULL, before + s->count, sizeof(*argv));
    for (size_t i = 0; i < before; ++i) argv[i] = (cmdr_value){0};
    for (size_t k = at + 1; k < s->count; ++k) {
        const word *w = &s->words[k];
        argv[argc++] = w->ref || w->sub ? (cmdr_value){0}
            : (cmdr_value){.kind = w->block ? CMDR_BLOCK : CMDR_TEXT, .text = w->text, .code = w->code};
    }
    int status = cmdr_check_bodies(command, argc, argv, error);
    free(argv);
    return status;
}

/* Append more to *error. */
static void extend(char **error, const char *more)
{
    char *inner = *error;
    cmdr_error(error, "%s%s", inner ? inner : "command failed", more);
    free(inner);
}

typedef struct {
    const cmdr *repl;
    const char *text;
    char name[64];
} call_search;

/* Find a plain word such as "(count", where count is a command. */
static int find_call(const cmdr_token *t, void *data)
{
    call_search *c = data;
    const char *p = c->text + t->start, *end = c->text + t->end;
    if (t->kind != CMDR_TOKEN_WORD || !t->plain || *p != '(') return 0;
    while (p < end && *p == '(') ++p;
    size_t n = 0;
    while (p + n < end && p[n] != ')') ++n;
    if (!n || n >= sizeof(c->name)) return 0;
    memcpy(c->name, p, n);
    c->name[n] = '\0';
    if (cmdr_find(c->repl, c->name)) return 1;
    c->name[0] = '\0';
    return 0;
}

typedef struct {
    const char *text;
    int after, found; /* The last token ends in ';'; a word follows one. */
} separator_search;

/* Find a plain word that ends in ';', with another word after it. */
static int find_separator(const cmdr_token *t, void *data)
{
    separator_search *s = data;
    if (s->after && t->kind == CMDR_TOKEN_WORD) return s->found = 1;
    s->after = t->plain && t->end > t->start && s->text[t->end - 1] == ';';
    return 0;
}

/* Say how to fix a failed line that holds "a; b", as in a shell, or
 * (COMMAND ...), which probably meant $(COMMAND ...). */
static void suggest(const cmdr *repl, const char *line, char **error)
{
    call_search c = {repl, line, ""};
    separator_search s = {.text = line};
    if (cmdr_interrupted()) return;
    cmdr_scan(line, strlen(line), NULL, find_separator, &s);
    if (s.found) extend(error, "; ';' does not end a command: put each on its own line");
    cmdr_scan(line, strlen(line), NULL, find_call, &c);
    if (!c.name[0]) return;
    char more[160];
    snprintf(more, sizeof(more), "; (%s ...) is plain text: write $(%s ...) for its result", c.name, c.name);
    extend(error, more);
}

/* Check the count of each stage of a compiled body and its sub-pipelines;
 * nested blocks were checked when they compiled. input is set if the first
 * stage receives a value. */
static int check_counts(const cmdr *repl, const program *pg, int input, char **error)
{
    for (size_t i = 0; i < pg->count; ++i) {
        const stage *s = &pg->stages[i];
        for (size_t k = 0; k < s->count; ++k)
            if (s->words[k].sub && check_counts(repl, s->words[k].pipeline, 0, error)) return 1;
        if (!s->count || value_stage(s)) continue;
        const cmdr_command *command = cmdr_find(repl, s->words[0].text);
        size_t piped = i ? (size_t)fed(pg, i) : (size_t)input;
        failing_stage(CMDR_FAILURE_ARGUMENTS, s);
        if (check_count(command, s->count - 1 + piped, error)
            || check_bodies(command, s, 0, piped, error)) {
            failing_command(command->name, command->usage);
            /* The count is right without the input: the block meant to ignore it. */
            char *ignored = NULL;
            if (!i && input && !check_count(command, s->count - 1, &ignored))
                extend(error, "; a block without parameters passes its input to its first command: "
                       "write { () ... } to ignore it, or { (x) ... } to name it");
            free(ignored);
            return 1;
        }
    }
    return 0;
}

/* Length of a default at p: "" or '' for empty text, else a bare word. */
static size_t default_length(const char *p, int *empty)
{
    *empty = (p[0] == '"' || p[0] == '\'') && p[1] == p[0];
    if (*empty) return 2;
    size_t n = 0;
    while (p[n] && !isspace((unsigned char)p[n]) && !strchr("'\"\\|${})", p[n])) ++n;
    return n;
}

/* Compile block source: "(a b=1)" parameters, appended to sc while the body
 * compiles, then a pipeline. Defaults are literal and trail the required
 * parameters; the first parameter has none. See docs/dev/defaults.md. */
static int compile_block(const cmdr *repl, const char *text, size_t base, scope *sc,
                         cmdr_code **out, char **error)
{
    cmdr_code *code = cmdr_realloc(NULL, 1, sizeof(*code));
    *code = (cmdr_code){.refs = 1, .scope = repl};
    size_t outer = sc->count;
    const char *p = text;
    int status = 0;
    while (isspace((unsigned char)*p)) ++p;
    if (*p == '(') {
        code->declared = 1;
        for (++p;;) {
            while (isspace((unsigned char)*p)) ++p;
            if (*p == ')') { ++p; break; }
            size_t start = base + (size_t)(p - text), length = 0;
            while (!param_end(p + length)) ++length;
            failing_at(CMDR_FAILURE_SYNTAX, start, start + length);
            /* _ takes an argument the block ignores: exempt from the unused
             * check, and never referenced, so it may repeat. */
            if (*p == '_' && (p[1] == '=' || param_end(p + 1))) {
                if (p[1] == '=') {
                    status = cmdr_error(error, "parameter _ cannot have a default");
                    break;
                }
                if (code->required < code->params) {
                    status = cmdr_error(error, "parameter _ has no default but follows one that does");
                    break;
                }
                push_name(sc, "_", 1, 1, start);
                ++code->required;
                ++code->params;
                ++p;
                continue;
            }
            size_t n = identifier(p), vn = 0;
            int has_default = n && p[n] == '=', empty = 0;
            if (has_default) vn = default_length(p + n + 1, &empty);
            const char *end = has_default ? p + n + 1 + vn : p + n;
            if (!n || (!has_default && !param_end(end))) {
                status = cmdr_error(error, "invalid parameter list in '{%s}'", text);
                break;
            }
            if (has_default && (!vn || !param_end(end))) {
                status = cmdr_error(error, "invalid default for $%.*s in '{%s}': use a word without "
                                    "spaces, quotes, or ')', or \"\" for empty text", (int)n, p, text);
                break;
            }
            /* A first parameter with a default would let a block run without
             * its input, the silent failure exact arity prevents. */
            if (has_default && !code->params) {
                status = cmdr_error(error, "parameter $%.*s: the first parameter cannot have a default",
                                    (int)n, p);
                break;
            }
            if (!has_default && code->required < code->params) {
                status = cmdr_error(error, "parameter $%.*s has no default but follows one that does",
                                    (int)n, p);
                break;
            }
            size_t k = outer;
            while (k < sc->count && (strlen(sc->names[k].name) != n || strncmp(sc->names[k].name, p, n))) ++k;
            if (k < sc->count) {
                status = cmdr_error(error, "parameter $%.*s is declared twice", (int)n, p);
                break;
            }
            push_name(sc, p, n, 0, start);
            if (has_default) {
                size_t k = code->params - code->required;
                code->defaults = cmdr_realloc(code->defaults, k + 1, sizeof(*code->defaults));
                code->defaults[k] = empty ? cmdr_strndup("", 0) : cmdr_strndup(p + n + 1, vn);
            } else {
                ++code->required;
            }
            ++code->params;
            p = end;
        }
    }
    if (!status) status = compile_body(repl, p, base + (size_t)(p - text), sc, &code->body, error);
    /* A binding made while a block runs would outlive the call, so names are
     * bound only by top-level lines. */
    for (size_t i = 0; !status && repl && i < code->body.count; ++i) {
        const stage *s = &code->body.stages[i];
        const cmdr_command *c = s->count && !s->words[0].ref ? cmdr_find(repl, s->words[0].text) : NULL;
        if (c && c->run && (!strcmp(c->name, "as") || !strcmp(c->name, "def"))) {
            failing_stage(CMDR_FAILURE_NAME, s);
            failing_command(c->name, c->usage);
            status = cmdr_error(error, "%s cannot run inside a block; bind names at the top level",
                                c->name);
        }
    }
    /* An unused parameter would never receive its argument, since only
     * { ... } pipes its input. */
    const variable *unused = !status && repl ? unused_name(sc, outer) : NULL;
    if (unused) {
        /* _ cannot have a default. */
        int required = (size_t)(unused - sc->names) - outer < code->required;
        status = cmdr_error(error, "parameter $%s is never used%s", unused->name, required
                            ? "; use it, or write _ in its place to ignore that argument" : "");
        dispose(&code->body);
    }
    /* After the unused check, whose error explains { (s) upper } better. */
    if (!status && repl && check_counts(repl, &code->body, !code->declared, error)) {
        status = 1;
        dispose(&code->body);
    }
    pop_names(sc, outer);
    if (status) {
        free_defaults(code);
        free(code);
    } else {
        *out = code;
    }
    return status;
}

/* Parse line, resolve references to slots, compile nested blocks, and check
 * command names, so errors precede any effects. With repl NULL, check syntax
 * only: names are not resolved. */
static int compile_body(const cmdr *repl, const char *line, size_t base, scope *sc, program *pg,
                        char **error)
{
    if (parse(line, base, pg, error)) return 1;
    size_t outer = sc->count; /* A let's name is visible to the stages after it. */
    const cmdr_command *let = cmdr_find(&cmdr_pure, "let");
    for (size_t i = 0; i < pg->count; ++i) {
        stage *s = &pg->stages[i];
        for (size_t j = 0; j < s->count; ++j) {
            word *w = &s->words[j];
            size_t k = sc->count;
            if (w->ref) failing_at(CMDR_FAILURE_NAME, w->start, w->end);
            while (w->ref && k && strcmp(sc->names[k - 1].name, w->text)) --k;
            if (w->ref && !k && !repl) {
                /* Syntax only. */
            } else if (w->ref && !k) {
                /* No block declares it: a binding, resolved where the line compiles. */
                const cmdr_command *c = cmdr_find(repl, w->text);
                if (c && c->value) {
                    w->constant = c->value;
                } else {
                    if (c) cmdr_error(error, "invalid reference '$%s': %s is a command, not a "
                                      "value; call it as a stage", w->text, w->text);
                    else cmdr_error(error, "invalid reference '$%s': no enclosing block "
                                    "declares it, and no binding names it", w->text);
                    goto fail;
                }
            } else if (w->ref) {
                sc->names[w->slot = k - 1].used = 1;
            }
            if (w->block && compile_block(repl, w->text, w->start + 1, sc, &w->code, error)) goto fail;
            if (w->sub) {
                /* In the enclosing scope, so $name means what it does beside it. */
                w->pipeline = cmdr_realloc(NULL, 1, sizeof(*w->pipeline));
                int failed = compile_body(repl, w->text, w->start + 2, sc, w->pipeline, error);
                /* Blank or only comments. */
                if (!failed && !w->pipeline->stages[0].count) {
                    dispose(w->pipeline);
                    failing_at(CMDR_FAILURE_SYNTAX, w->start, w->end);
                    failed = cmdr_error(error, "empty sub-pipeline $()");
                }
                if (failed) {
                    free(w->pipeline);
                    w->pipeline = NULL;
                    goto fail;
                }
            }
        }
        if (!s->count || value_stage(s)) continue;
        failing_at(CMDR_FAILURE_SYNTAX, s->words[0].start, s->words[0].end);
        if (s->words[0].ref || s->words[0].block || s->words[0].sub) {
            cmdr_error(error, "command name cannot be a %s", s->words[0].ref ? "reference"
                       : s->words[0].block ? "block" : "sub-pipeline; write the pipeline itself");
            goto fail;
        }
        if (repl && !cmdr_find(repl, s->words[0].text)) {
            failure.out.kind = CMDR_FAILURE_NAME;
            failing_command(s->words[0].text, NULL);
            cmdr_error(error, "unknown command: %s", s->words[0].text);
            goto fail;
        }
        /* let NAME, or let VALUE NAME; check_counts rejects other counts. */
        if (repl && s->count > 1 && cmdr_find(repl, s->words[0].text) == let) {
            const word *w = &s->words[s->count - 1];
            failing_at(CMDR_FAILURE_SYNTAX, w->start, w->end);
            if (w->ref || w->block || w->sub || !*w->text || identifier(w->text) != strlen(w->text)) {
                cmdr_error(error, "let: NAME must be a plain name");
                goto fail;
            }
            push_name(sc, w->text, strlen(w->text), 0, w->start);
            s->let = 1;
            ++pg->lets;
        }
    }
    const variable *unused = unused_name(sc, outer);
    if (unused) {
        const char *name = unused->name;
        /* Only a line of its own has base 0; as cannot run in a block or $(). */
        if (unused != &sc->names[sc->count - 1] || !pg->stages[pg->count - 1].let)
            cmdr_error(error, "let: $%s is never used", name);
        else if (base)
            cmdr_error(error, "let: $%s is never used; put | after let and use $%s in a later stage",
                       name, name);
        else
            cmdr_error(error, "let: $%s is never used; it lasts only to the end of its pipeline: put | "
                       "after it to go on, or write as in place of let to keep $%s for later lines",
                       name, name);
        goto fail;
    }
    pop_names(sc, outer);
    return 0;
fail:
    pop_names(sc, outer);
    dispose(pg);
    return 1;
}

/* A mismatch from a def called on a line names the call and its arguments,
 * in place of the def's name alone. */
static void frame(const cmdr *repl, const char *name, size_t argc, const cmdr_value *argv,
                  char **error)
{
    const cmdr_command *command = cmdr_find(repl, name);
    if (!command || !command->block || !*error) return;
    size_t n = strlen(name);
    const char *inner = *error;
    if (!strncmp(inner, name, n) && !strncmp(inner + n, ": ", 2)) inner += n + 2;
    text_buffer b = {0};
    append(&b, name, n);
    for (size_t i = 0; i < argc; ++i) {
        char *arg = cmdr_describe(&argv[i]);
        append(&b, " ", 1);
        append(&b, arg, strlen(arg));
        free(arg);
    }
    append(&b, ": ", 2);
    append(&b, inner, strlen(inner));
    free(*error);
    *error = b.data;
}

/* Record the failure of pg's stage s, unless a stage inside it did or it is
 * from an earlier line, as a def's body is. */
static void locate(const program *pg, const stage *s)
{
    if (failure.located || pg->line != failure.line) return;
    failing_stage(CMDR_FAILURE_ERROR, s);
    if (!s->words[0].ref) failure.command = s->words[0].text;
    failure.located = 1;
}

/* Run pg with input, which may be NULL, and env, the values of its scope's
 * names. Blocks it makes capture env. name labels a defined command's errors;
 * NULL otherwise. line is set for a line's own stages. */
static int evaluate(const cmdr *repl, const program *pg, const char *name, int line,
                    const cmdr_value *input, const cmdr_value *env, size_t envc,
                    cmdr_value *result, char **error)
{
    *result = (cmdr_value){0};
    /* Values that let names, after env's, in the order the stages bind them. */
    cmdr_value *bound = NULL;
    size_t borrowed = envc;
    if (pg->lets) {
        bound = cmdr_realloc(NULL, envc + pg->lets, sizeof(*bound));
        if (envc) memcpy(bound, env, envc * sizeof(*bound));
        env = bound;
    }
    /* Each stage receives the previous stage's result first. The first
     * receives the input, unless it replaces it with a value stage. */
    int have = input && !value_stage(&pg->stages[0]);
    int status = have ? cmdr_clone(input, result, error) : 0;
    for (size_t i = 0; !status && i < pg->count && pg->stages[i].count; ++i) {
        const stage *s = &pg->stages[i];
        failure.located = 0;
        /* Value stages call nothing, so cmdr_call's check would not run. */
        if (cmdr_interrupted()) status = cmdr_error(error, "interrupted");
        if (!status && value_stage(s)) {
            cmdr_free(result);
            const word *w = &s->words[0];
            status = cmdr_clone(w->constant ? w->constant : &env[w->slot], result, error);
            have = 1;
            if (!status) continue;
        }
        int piped = have;
        if (!status && piped && result->kind == CMDR_NONE)
            status = cmdr_error(error, "command '%s' received no pipeline value", s->words[0].text);
        if (status) {
            locate(pg, s);
            break;
        }
        size_t n = s->count - 1 + (size_t)piped, at = 0;
        cmdr_value *argv = cmdr_realloc(NULL, n, sizeof(*argv));
        /* Sub-pipelines' results, owned until the call returns. */
        cmdr_value *subs = cmdr_realloc(NULL, s->count, sizeof(*subs));
        size_t nsubs = 0;
        cmdr_value next = {0};
        if (piped) argv[at++] = *result;
        for (size_t j = 1; !status && j < s->count; ++j) {
            const word *w = &s->words[j];
            if (w->sub) { /* Left to right, before the call. */
                if (call_depth >= MAX_CALL_DEPTH) {
                    status = cmdr_error(error, "$(%s) is nested too deeply", w->text);
                    break;
                }
                ++call_depth;
                status = evaluate(repl, w->pipeline, NULL, 0, NULL, env, envc, &subs[nsubs], error);
                --call_depth;
                if (!status && subs[nsubs].kind == CMDR_NONE)
                    status = cmdr_error(error, "$(%s) returned no value", w->text);
                if (status) break;
                argv[at++] = subs[nsubs++];
                continue;
            }
            /* A block borrows env as its captured values; cmdr_clone copies them. */
            argv[at++] = w->constant ? *w->constant : w->ref ? env[w->slot] : w->block
                ? (cmdr_value){.kind = CMDR_BLOCK, .text = w->text, .code = w->code,
                               .items = (cmdr_value *)env, .count = envc}
                : (cmdr_value){.kind = CMDR_TEXT, .text = w->text};
        }
        if (!status) {
            if (trace) trace(trace_data, call_depth, s->words[0].text, n, argv, NULL, 0);
            status = cmdr_call(repl, s->words[0].text, n, argv, &next, error);
            if (trace) trace(trace_data, call_depth, s->words[0].text, n, argv, &next, status);
            if (status == CMDR_MISMATCH && line) frame(repl, s->words[0].text, n, argv, error);
            if (!status) failure.located = 0; /* It recovered from any failure inside. */
        }
        if (status) locate(pg, s);
        while (nsubs) cmdr_free(&subs[--nsubs]);
        free(subs);
        free(argv);
        cmdr_free(result);
        *result = next;
        have = 1;
        if (!status && s->let) { /* The next stage starts without input, as the first does. */
            bound[envc++] = *result;
            *result = (cmdr_value){0};
            have = 0;
        }
        if (status && name) { /* Name the defined command, giving a call chain. */
            char *inner = *error;
            cmdr_error(error, "%s: %s", name, inner ? inner : "command failed");
            free(inner);
        }
    }
    if (status) cmdr_free(result);
    while (envc > borrowed) cmdr_free(&bound[--envc]);
    free(bound);
    return status;
}

/* map looks up its COMMAND when it runs. Check a literal one in the line and its
 * sub-pipelines before anything runs; blocks are skipped, since a def's body may
 * name a command defined later. */
static int check_map(const cmdr *repl, const program *pg, char **error)
{
    const cmdr_command *map = cmdr_find(&cmdr_primitives, "map");
    for (size_t i = 0; i < pg->count; ++i) {
        const stage *s = &pg->stages[i];
        for (size_t k = 0; k < s->count; ++k)
            if (s->words[k].sub && check_map(repl, s->words[k].pipeline, error)) return 1;
        size_t at = fed(pg, i) ? 1 : 2;
        if (!s->count || s->words[0].ref || strcmp(s->words[0].text, "map")
            || cmdr_find(repl, "map") != map || at >= s->count)
            continue;
        const word *w = &s->words[at];
        if (w->ref || w->block || w->sub) continue;
        const cmdr_command *command = cmdr_find(repl, w->text);
        if (!command) {
            failing_at(CMDR_FAILURE_NAME, w->start, w->end);
            failing_command(w->text, NULL);
            return cmdr_error(error, "unknown command: %s", w->text);
        }
        /* It gets an item, then the words after it. */
        failing_stage(CMDR_FAILURE_ARGUMENTS, s);
        if (check_count(command, s->count - at, error) || check_bodies(command, s, at, 1, error)) {
            failing_command(command->name, command->usage);
            return 1;
        }
    }
    return 0;
}

/* Compile a whole line, which has no input. */
static int compile_line(const cmdr *repl, const char *line, program *pg, char **error)
{
    *error = NULL;
    scope sc = {0};
    int failed = compile_body(repl, line, 0, &sc, pg, error);
    free(sc.names);
    if (!failed && repl && (check_counts(repl, pg, 0, error) || check_map(repl, pg, error))) {
        dispose(pg);
        return 1;
    }
    return failed;
}

/* Run a checked line's bindings, and nothing else it does. A name or PATH
 * another stage computes is unknown here: as and def then bind nothing, and
 * an import or load is an error, since later names may come from it. */
static int declare(const cmdr *repl, const void *session, const program *pg, char **error)
{
    for (size_t i = 0; i < pg->count && pg->stages[i].count; ++i) {
        const stage *s = &pg->stages[i];
        const cmdr_command *c = s->words[0].ref ? NULL : cmdr_find(repl, s->words[0].text);
        if (!c || !c->run || c->user != session) continue;
        const char *name = c->name;
        int as = !strcmp(name, "as"), def = !strcmp(name, "def");
        /* as VALUE NAME and def NAME BLOCK; DOC is not evaluated. */
        size_t first = as && !fed(pg, i) ? 2 : 1, last = as ? first : def ? 1 : s->count - 1;
        int literal = as || !fed(pg, i);
        for (size_t k = first; k <= last; ++k)
            if (s->words[k].ref || s->words[k].sub || s->words[k].block) literal = 0;
        if (!literal && (as || def)) continue;
        failure.located = 0;
        if (!literal) {
            locate(pg, s);
            return cmdr_error(error, "%s: cannot check a computed argument", name);
        }
        cmdr_value *argv = cmdr_realloc(NULL, s->count, sizeof(*argv)), result;
        size_t n = 0;
        if (as) argv[n++] = (cmdr_value){.kind = CMDR_TEXT, .text = ""};
        for (size_t k = first; k <= last; ++k)
            argv[n++] = (cmdr_value){.kind = CMDR_TEXT, .text = s->words[k].text};
        if (def && s->words[2].block)
            argv[n++] = (cmdr_value){.kind = CMDR_BLOCK, .text = s->words[2].text,
                                     .code = s->words[2].code};
        int status = cmdr_call(repl, name, n, argv, &result, error);
        cmdr_free(&result);
        free(argv);
        if (status) {
            locate(pg, s);
            return status;
        }
    }
    return 0;
}

int cmdr_declare(const cmdr *repl, const void *session, const char *line, char **error)
{
    program pg;
    uint64_t outer = begin_line();
    int status = compile_line(repl, line, &pg, error), compiled = !status;
    if (compiled) status = declare(repl, session, &pg, error);
    finish_line(repl, line, status, 1, outer);
    if (status) suggest(repl, line, error);
    if (compiled) dispose(&pg);
    return status;
}

int cmdr_eval(const cmdr *repl, const char *line, cmdr_value *result, char **error)
{
    *result = (cmdr_value){0};
    program pg;
    uint64_t outer_line = begin_line();
    if (compile_line(repl, line, &pg, error)) {
        finish_line(repl, line, 1, 1, outer_line);
        suggest(repl, line, error);
        return 1;
    }
    /* A line, such as a module's run by import from a block, binds at its own top level. */
    unsigned outer = block_depth;
    block_depth = 0;
    int status = evaluate(repl, &pg, NULL, 1, NULL, NULL, 0, result, error);
    block_depth = outer;
    finish_line(repl, line, status, 0, outer_line);
    if (status) suggest(repl, line, error);
    dispose(&pg);
    return status;
}

int cmdr_check_syntax(const char *line, char **error)
{
    program pg;
    uint64_t outer = begin_line();
    int failed = compile_line(NULL, line, &pg, error);
    finish_line(NULL, line, failed, 1, outer);
    if (!failed) dispose(&pg);
    return failed;
}

/* A block without a parameter list takes exactly its piped input. One with
 * defaults takes its required parameters, then up to all of them. */
static size_t min_arity(const cmdr_code *code) { return code->declared ? code->required : 1; }
static size_t max_arity(const cmdr_code *code) { return code->declared ? code->params : 1; }

static int arity_error(const char *name, const cmdr_code *code, size_t argc, char **error)
{
    size_t lo = min_arity(code), hi = max_arity(code);
    char want[64];
    if (lo == hi) snprintf(want, sizeof(want), "%zu argument%s", lo, lo == 1 ? "" : "s");
    else snprintf(want, sizeof(want), "%zu to %zu arguments", lo, hi);
    if (name) return cmdr_error(error, "command '%s' expects %s, got %zu", name, want, argc);
    return cmdr_error(error, "block takes %s, got %zu", want, argc);
}

/* A block { () ... } ignores what the command that takes it passes. A def of
 * one still takes no arguments: there, they are the caller's mistake. */
static int ignores(const cmdr_code *code) { return code->declared && !code->params; }

int cmdr_block_arity(const cmdr_value *block, size_t argc, char **error)
{
    const cmdr_code *code = block->code;
    return ignores(code) || (argc >= min_arity(code) && argc <= max_arity(code)) ? 0
        : arity_error(NULL, code, argc, error);
}

/* Bind argv to the block's parameters, after its captured values. */
static int call_block(const cmdr_value *block, const char *name,
                      size_t argc, const cmdr_value *argv, cmdr_value *result, char **error)
{
    *result = (cmdr_value){0};
    const cmdr_code *code = block->code;
    if ((name || !ignores(code)) && (argc < min_arity(code) || argc > max_arity(code)))
        return arity_error(name, code, argc, error);
    /* Declared parameters appear only where named; only { ... } pipes its input. */
    const cmdr_value *env = block->items, *input = code->declared ? NULL : argv;
    cmdr_value *bound = NULL;
    if (code->params) {
        /* memcpy needs a non-NULL pointer even for zero bytes. */
        bound = cmdr_realloc(NULL, block->count + code->params, sizeof(*bound));
        if (block->count) memcpy(bound, block->items, block->count * sizeof(*bound));
        memcpy(bound + block->count, argv, argc * sizeof(*bound));
        /* argc >= required, so each omitted parameter has a default. The
         * default is borrowed from code, which outlives the call. */
        for (size_t i = argc; i < code->params; ++i)
            bound[block->count + i] = (cmdr_value){.kind = CMDR_TEXT,
                                                   .text = code->defaults[i - code->required]};
        env = bound;
    }
    ++block_depth;
    int status = evaluate(code->scope, &code->body, name, 0, input, env, block->count + code->params,
                          result, error);
    --block_depth;
    free(bound);
    return status;
}

int cmdr_run(const cmdr_value *block, size_t argc, const cmdr_value *argv,
             cmdr_value *result, char **error)
{
    *error = NULL;
    return call_block(block, NULL, argc, argv, result, error);
}

int cmdr_call(const cmdr *repl, const char *name, size_t argc,
              const cmdr_value *argv, cmdr_value *result, char **error)
{
    *result = (cmdr_value){0};
    *error = NULL;
    if (cmdr_interrupted()) return cmdr_error(error, "interrupted");
    const cmdr_command *command = cmdr_find(repl, name);
    if (!command) return cmdr_error(error, "unknown command: %s", name);
    /* Compiling catches as and def as a block's stages; this catches the rest,
     * such as map's COMMAND or a sub-pipeline inside a block. */
    if (block_depth && command->run && (!strcmp(name, "as") || !strcmp(name, "def")))
        return cmdr_error(error, "%s cannot run inside a block; bind names at the top level", name);
    for (size_t i = 0; command->text && i < argc; ++i)
        if (argv[i].kind == CMDR_LIST)
            return cmdr_error(error, "command '%s' expects text; use map or join for lists", name);
        else if (argv[i].kind != CMDR_TEXT)
            return cmdr_error(error, "command '%s' expects text, got a %s", name,
                              argv[i].kind == CMDR_DICT ? "dict" : "block");
    if (call_depth >= MAX_CALL_DEPTH)
        return cmdr_error(error, "command '%s' is nested too deeply "
                          "(possible cycle in composed commands)", name);
    if (command->value)
        return argc ? cmdr_error(error, "%s takes no arguments", name)
                    : cmdr_clone(command->value, result, error);
    ++call_depth;
    int status = command->run ? command->run(repl, command->user, argc, argv, result, error)
        : call_block(command->block, name, argc, argv, result, error);
    --call_depth;
    /* The last stage has no later call to catch it. */
    if (!status && cmdr_limiting && cmdr_over_memory()) status = cmdr_error(error, "interrupted");
    if (status) cmdr_free(result);
    return status;
}
