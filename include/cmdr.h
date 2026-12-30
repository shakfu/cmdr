#ifndef CMDR_H
#define CMDR_H

#include <stddef.h>
#include <stdio.h>

/* The API version. CMakeLists.txt reads it from here. */
#define CMDR_VERSION_MAJOR 0
#define CMDR_VERSION_MINOR 5
#define CMDR_VERSION_PATCH 0
#define CMDR_VERSION "0.5.0"

/* Status for a predicate that does not hold, as opposed to an error (1).
 * keep, not, and try treat only this status as false. */
#define CMDR_MISMATCH 2

typedef enum { CMDR_NONE, CMDR_TEXT, CMDR_LIST, CMDR_BLOCK, CMDR_DICT } cmdr_kind;

typedef struct cmdr_code cmdr_code;

/* An owned value: text without NUL bytes, a list of values, a block, or a
 * dict. Its fields are private: read it with cmdr_kind_of and the accessors
 * below, and make one with the constructors. A zeroed value, {0}, is none.
 * The size is fixed, so values can live in arrays and on the stack. */
#ifdef CMDR_INTERNAL
/* libcmdr's own sources see the layout; src/cmdr.c checks that it matches the
 * public size and alignment. A block's text is its source, its items the
 * values it captured, and code its compiled form, shared by copies. A dict's
 * items alternate text keys and values. store owns items, which copies share;
 * NULL means they are borrowed, as a running block's captured values are. Two definitions of one tag
 * are safe only while no translation unit, LTO included, sees both. */
typedef struct cmdr_value {
    cmdr_kind kind;
    char *text;
    struct cmdr_value *items;
    size_t count;
    cmdr_code *code;
    struct cmdr_store *store;
} cmdr_value;
#else
typedef struct cmdr_value {
    void *reserved_[6];
} cmdr_value;
#endif

typedef struct cmdr cmdr;

/* argv is borrowed, including blocks' captured values; clone what you keep. A
 * piped value comes first. Set *result and return 0, or return nonzero
 * through cmdr_error. repl resolves names the command runs; user is the
 * command's user field. */
typedef int (*cmdr_fn)(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv,
                       cmdr_value *result, char **error);

/* How many arguments a command takes, a piped value included. A line that
 * gives another number fails before any stage runs. {0} leaves the count to
 * the command's own check. */
typedef struct {
    size_t min, max;
    int checked;
} cmdr_args;
#define CMDR_ANY ((size_t)-1)
#define CMDR_ARGS(min, max) {(min), (max), 1}

/* Where a command takes a block it calls: argument at, from 0, a piped value
 * included. The block receives count values, then each argument after it. A
 * line that writes a block there with other parameters, or writes text there,
 * fails before any stage runs. {0} leaves it to the command's own check. */
typedef struct {
    size_t at, count;
    int checked; /* 2 is libcmdr's own, for commands such as if. */
} cmdr_body;
#define CMDR_BODY(at, count) {(at), (count), 1}

typedef struct {
    const char *name;
    const char *usage;     /* Syntax shown by help; NULL shows the name. */
    const char *docstring; /* Description shown by help. */
    cmdr_fn run;           /* Set run, block, or value. */
    void *user;            /* Passed to run. */
    int text;              /* run accepts only text arguments. */
    const cmdr_value *block; /* A compiled block, as def makes. */
    /* A constant, as as makes: calling the command returns a copy, and $NAME
     * refers to it. It must outlive every line compiled against it. */
    const cmdr_value *value;
    cmdr_args args; /* For run; a block's and a value's are known. */
    cmdr_body body; /* For run. */
} cmdr_command;

/* A command table searched before its parent. */
struct cmdr {
    const cmdr_command *commands;
    size_t count;
    const cmdr *parent;
};

/* Commands written in C; composed ones are defs in prelude.cmdr. cmdr_pure
 * omits read, write, append, files, run, run-in, run-line, run-with, run-live,
 * run-all, and spawn. */
extern const cmdr cmdr_primitives, cmdr_pure;

/* Allocation failure calls the out-of-memory handler, then exits the process
 * with status 1. */
void *cmdr_realloc(void *p, size_t count, size_t size);
/* Set the handler, with the bytes requested, or SIZE_MAX on overflow. It may
 * log, save host state, or end the process itself. It must not longjmp: that
 * leaks the failing call's values and leaves its call depth counted. Set it
 * before any thread evaluates; NULL restores the default. */
void cmdr_set_out_of_memory(void (*handler)(void *data, size_t size), void *data);
char *cmdr_strndup(const char *text, size_t n);

/* Call fn around each command a pipeline runs: before, with result NULL, then
 * after, with its result and status. depth is the calls in progress. It is
 * process-wide; set it before any thread evaluates. NULL turns it off. */
typedef void (*cmdr_trace_fn)(void *data, unsigned depth, const char *name, size_t argc,
                              const cmdr_value *argv, const cmdr_value *result, int status);
void cmdr_set_trace(cmdr_trace_fn fn, void *data);

/* Set or clear the interrupt flag. While it is set, cmdr_call fails with
 * "interrupted", try does not catch it, and run stops its program with
 * SIGTERM, then SIGKILL a second later. It is process-wide, and safe to call
 * from a signal handler. The host clears it. cmdr_interrupted is also nonzero
 * while this thread's line is over a cmdr_session_limit, so a command that
 * loops or waits need only check it. run, run-in, and run-with need
 * SIGCHLD not ignored, and no host handler that reaps their children. */
void cmdr_interrupt(int on);
int cmdr_interrupted(void);

cmdr_kind cmdr_kind_of(const cmdr_value *value);
/* Text, or a block's source; NULL for other kinds. Borrowed. */
const char *cmdr_text_of(const cmdr_value *value);
/* A list's items or a dict's entries; 0 for other kinds. */
size_t cmdr_count(const cmdr_value *value);
/* List item i, borrowed; i must be below cmdr_count. */
const cmdr_value *cmdr_item(const cmdr_value *list, size_t i);
/* Move list item i out, leaving none in its place. */
cmdr_value cmdr_take(cmdr_value *list, size_t i);
/* Dict entry i's key and value, borrowed, in insertion order. */
const char *cmdr_dict_key(const cmdr_value *dict, size_t i);
const cmdr_value *cmdr_dict_value(const cmdr_value *dict, size_t i);

/* A copy of n bytes of text. */
cmdr_value cmdr_text(const char *text, size_t n);
/* Text that takes ownership of a NUL-terminated string from cmdr_realloc or
 * malloc; the value frees it. */
cmdr_value cmdr_text_owned(char *text);
cmdr_value cmdr_list(void);
cmdr_value cmdr_dict(void);
/* Move item into list, doubling its capacity when full. Other copies of list
 * do not change. */
void cmdr_push(cmdr_value *list, cmdr_value item);
void cmdr_free(cmdr_value *value);
/* Copies share a list's or dict's items, so this takes constant time for them.
 * Fails on values nested too deeply, which bounds recursion elsewhere. */
int cmdr_clone(const cmdr_value *value, cmdr_value *out, char **error);
/* Write text as is, list items each followed by a newline, and dict entries
 * as KEY, a tab, VALUE, and a newline. A dict that cmdr_renderable rejects
 * writes its other values as cmdr_describe does. */
void cmdr_render(const cmdr_value *value, FILE *out);
/* Fail unless every dict in value, at any depth, holds only text values, and
 * no key or value holds a tab or newline, so its rendering reads back. */
int cmdr_renderable(const cmdr_value *value, char **error);

/* Move value into dict under key, replacing an existing value in place or
 * appending a new entry. */
void cmdr_dict_put(cmdr_value *dict, const char *key, cmdr_value value);
/* The value under key, borrowed, or NULL. Lookup is linear in the entries. */
const cmdr_value *cmdr_dict_get(const cmdr_value *dict, const char *key);

/* Parse a finite decimal number, or fail with "invalid finite number: TEXT".
 * Numbers use '.' only while LC_NUMERIC is "C", so hosts must not change it. */
int cmdr_number(const char *text, double *value, char **error);
/* A number as arithmetic results print: the fewest digits, up to 17, that read
 * back as the same double. */
cmdr_value cmdr_number_value(double value);
/* Parse nonnegative decimal integer text, or fail. */
int cmdr_natural(const cmdr_value *value, size_t *n, char **error);

/* A short, one-line, malloc-owned description of value for a message. */
char *cmdr_describe(const cmdr_value *value);
/* Set *error to a formatted, malloc-owned message and return 1. */
int cmdr_error(char **error, const char *format, ...);

/* Fail if regex, a POSIX extended one, uses what macOS and glibc read
 * differently: escapes such as \d, "(?", or a repeated repetition such as *?.
 * regcomp checks the rest. */
int cmdr_check_regex(const char *regex, char **error);

const cmdr_command *cmdr_find(const cmdr *repl, const char *name);
int cmdr_call(const cmdr *repl, const char *name, size_t argc,
              const cmdr_value *argv, cmdr_value *result, char **error);
/* Evaluate a line, which has no input. */
int cmdr_eval(const cmdr *repl, const char *line, cmdr_value *result, char **error);
/* Check a line's syntax, nested blocks included, without resolving names or
 * checking for unused parameters; docs/grammar.ebnf marks what it checks. */
int cmdr_check_syntax(const char *line, char **error);

/* Why a line failed. The first three are found before any stage runs. */
typedef enum {
    CMDR_FAILURE_SYNTAX = 1,
    CMDR_FAILURE_NAME,        /* An unknown command or reference, or an unused name. */
    CMDR_FAILURE_ARGUMENTS,   /* A wrong number of arguments. */
    CMDR_FAILURE_ERROR,       /* A stage failed: status 1. */
    CMDR_FAILURE_MISMATCH,    /* CMDR_MISMATCH reached the line. */
    CMDR_FAILURE_INTERRUPTED, /* cmdr_interrupt was set. */
    CMDR_FAILURE_LIMIT        /* The line passed a cmdr_session_limit. */
} cmdr_failure_kind;

/* Where a line failed: the innermost stage written in it that did, not one in
 * the body of a def it calls. Lines and columns count from 1, columns in
 * bytes, and the end is exclusive. In a script, they count from its start;
 * start and end are always offsets into the pipeline. A line or column of 0 is
 * unknown. */
typedef struct {
    cmdr_failure_kind kind;
    int checked; /* The pipeline failed its check, so no stage of it ran. */
    size_t start, end;
    unsigned long line, column, end_line, end_column;
    char command[64], usage[256]; /* Cut to fit; "" if unknown. */
    char path[1024];              /* The script's, or an imported one's; else "". */
} cmdr_failure;

/* Copy this thread's last failure, whose message was *error, to *failure. Call
 * it after cmdr_eval, cmdr_check_syntax, or a cmdr_session function that
 * evaluates or checks fails. Return 0, or 1 if the failure was not in a line. */
int cmdr_last_failure(cmdr_failure *failure);

/* Call a block with argv bound to its parameters; omitted trailing
 * parameters take their defaults. Its commands resolve where it was written,
 * not in the caller. */
int cmdr_run(const cmdr_value *block, size_t argc, const cmdr_value *argv,
             cmdr_value *result, char **error);
/* Fail unless the block accepts argc arguments: at least its parameters
 * without defaults, at most all of them. { () ... } accepts and ignores any. */
int cmdr_block_arity(const cmdr_value *block, size_t argc, char **error);

/* Write value as cmdr_render does, ending with a newline, and flush. Nothing
 * is written for none. Returns nonzero if writing failed. */
int cmdr_print(const cmdr_value *value, FILE *out);
/* Append line, n bytes, to the pipeline being read, after a newline if the
 * text so far lacks one. Return 1 if the pipeline continues: its last token is
 * '|', a block or sub-pipeline is open outside quotes, or the line is blank or
 * a comment inside a continuation and became an empty line. */
int cmdr_join(char **pipeline, size_t *used, const char *line, size_t n);
/* Return 1 if rest, the source after a pipeline that cmdr_join ended, goes on
 * with it: its first line that is not blank or a comment starts with '|', and
 * pipeline does not end in an open quote. Join the lines up to that one too. A reader that runs each line as it arrives
 * cannot call this, so there a pipeline continues only by a trailing '|'. */
int cmdr_continues(const char *pipeline, const char *rest);

/* A token of cmdr source, as cmdr_scan reports it. A parameter's default is
 * a WORD that starts at its '='. */
typedef enum {
    CMDR_TOKEN_WORD, CMDR_TOKEN_REFERENCE, CMDR_TOKEN_PIPE, CMDR_TOKEN_COMMENT,
    CMDR_TOKEN_BLOCK_OPEN, CMDR_TOKEN_BLOCK_CLOSE, CMDR_TOKEN_PARAMS_OPEN, CMDR_TOKEN_PARAM,
    CMDR_TOKEN_PARAMS_CLOSE, CMDR_TOKEN_SUB_OPEN, CMDR_TOKEN_SUB_CLOSE
} cmdr_token_kind;

typedef struct {
    cmdr_token_kind kind;
    size_t start, end; /* Byte offsets into the scanned text. */
    int command;       /* A word or reference that starts a stage. */
    int plain;         /* A word without quotes or escapes, so its text is itself. */
} cmdr_token;

/* Split text[0, n) into tokens with the parser's rules, for highlighting and
 * completion. Unfinished input is not an error: an unclosed block, quote, or
 * sub-pipeline runs to the end. Calls visit per token in order, with a block's
 * tokens between its brackets; a nonzero return stops the scan. When quoted is
 * non-NULL, sets quoted[i] to 1 for each byte in quotes or escapes, else 0. */
void cmdr_scan(const char *text, size_t n, unsigned char *quoted,
               int (*visit)(const cmdr_token *, void *), void *data);

/* Format cmdr source. Multiline puts each pipeline, block, and sub-pipeline
 * on one line if it fits in 100 columns and holds no comment, and breaks the
 * others into one stage per line; flat writes each pipeline on one line,
 * moving its comments above it. Returns 0 and sets *out, which
 * the caller frees, or nonzero with *error naming the first bad line. */
int cmdr_format(const char *source, int flat, char **out, char **error);

/* help, def, as, import, from, script-file, script-dir, and script-args, and
 * load with effects, in front of a host's command table. A session is used by
 * one thread at a time; sessions on different threads are independent. */
typedef struct cmdr_session cmdr_session;

/* commands, usually ending in &cmdr_primitives, must outlive the session.
 * effects adds load, lets import and from search files, and adds the
 * prelude's file and program commands. Without it, import and from find only
 * modules from cmdr_session_add_module and cmdr_session_add_source; end
 * commands in &cmdr_pure for a session with no file or process access.
 * Scripts that load runs print their values to out; NULL discards them. */
cmdr_session *cmdr_session_open(const cmdr *commands, int effects, FILE *out);
/* Free the session's definitions. Blocks it made must not run afterwards. */
void cmdr_session_close(cmdr_session *session);
/* All commands, including later definitions; for lookup and completion. */
const cmdr *cmdr_session_commands(const cmdr_session *session);
/* Evaluate a line against the commands defined so far, so a later def does
 * not change what its blocks call. */
int cmdr_session_eval(cmdr_session *session, const char *line, cmdr_value *result,
                      char **error);
/* Limit each line that cmdr_session_eval evaluates, and each pipeline of a
 * script the session loads, to seconds of time and bytes of added heap; 0 is
 * no limit. A line over a limit fails as an interrupted one does: try does not
 * catch it, and its program is stopped. A line that another line evaluates
 * also counts toward that line's limits.
 *
 * Limits are checked between commands and while waiting for a program. They do
 * not stop one long command, such as a regex match or a blocking read, and a
 * command may pass bytes before it returns. The heap is the whole process's,
 * so other threads' allocations count. Return 0, or 1, setting nothing, if
 * bytes is not 0 and the platform cannot measure its heap: only macOS and
 * glibc can. */
int cmdr_session_limit(cmdr_session *session, double seconds, size_t bytes);
/* Evaluate a script's pipelines, printing values to the session's out. Stops
 * at the first failure, with *error starting "PATH:LINE: "; a NUL byte is a
 * failure. If PATH exists, script-file and script-dir return it and its
 * directory in code the script compiles, and script-args returns an empty
 * list. */
int cmdr_session_load(cmdr_session *session, FILE *in, const char *path, char **error);
/* cmdr_session_load, with argv as the script's script-args. */
int cmdr_session_load_args(cmdr_session *session, FILE *in, const char *path, size_t argc,
                           const char *const *argv, char **error);
/* Check a script without running it: each pipeline's syntax, names, and
 * argument counts, as cmdr_session_eval does before its first stage. Only def,
 * as, import, from, and load act, and the scripts the last three name are
 * checked, not run. A name as binds stands for empty text. Afterwards the
 * session holds those names, so use it only to check, then close it. */
int cmdr_session_check(cmdr_session *session, FILE *in, const char *path, char **error);
/* Evaluate a script held in memory, as cmdr_session_load does; name is its
 * path in messages. */
int cmdr_session_source(cmdr_session *session, const char *source, const char *name,
                        char **error);
/* Make commands importable as module NAME, as a C extension is: import NAME
 * binds NAME.COMMAND for each, and from NAME import COMMAND binds COMMAND.
 * commands must outlive the session. A host's module wins over a file. */
void cmdr_session_add_module(cmdr_session *session, const char *name, const cmdr *commands);
/* Make source importable as module NAME, as a file of that source would be.
 * path names it in messages; both must outlive the session. help shows its
 * first line, if a comment, as the module's description. */
void cmdr_session_add_source(cmdr_session *session, const char *name, const char *source,
                             const char *path);
/* Load the standard prelude, embedded by the build: src/prelude.cmdr, then
 * src/prelude-effects.cmdr in a session with effects. Then the host's own
 * tables go in front of it, so they shadow it; later definitions shadow them. */
int cmdr_session_prelude(cmdr_session *session, char **error);

#ifdef CMDR_INTERNAL
/* The list.* and dict commands, which end cmdr_primitives and cmdr_pure. */
#ifdef __GNUC__
__attribute__((visibility("hidden")))
#endif
extern const cmdr cmdr_list_commands, cmdr_dict_commands;
/* Give value its own items, before changing them in place. */
#ifdef __GNUC__
__attribute__((visibility("hidden")))
#endif
void cmdr_unshare(cmdr_value *value);
/* Fail if command would reject a block it is given for its parameter count.
 * An argument unknown until the line runs is none. */
#ifdef __GNUC__
__attribute__((visibility("hidden")))
#endif
int cmdr_check_bodies(const cmdr_command *command, size_t argc, const cmdr_value *argv,
                      char **error);
/* Check line as cmdr_eval does, then run only its bindings: def, as, and
 * session's import, from, and load. */
#ifdef __GNUC__
__attribute__((visibility("hidden")))
#endif
int cmdr_declare(const cmdr *repl, const void *session, const char *line, char **error);
/* Place the last failure in the script path, whose failing pipeline starts at
 * line first. in_line is 0 if the failure was not in evaluating it. */
#ifdef __GNUC__
__attribute__((visibility("hidden")))
#endif
void cmdr_place_failure(const char *path, unsigned long first, int in_line);
/* The limits on this thread's line. */
typedef struct {
    double deadline;  /* On the monotonic clock; 0 for none. */
    size_t ceiling;   /* Of heap bytes in use; 0 for none. */
    size_t step, spent; /* Bytes to allocate between measurements, and since the last. */
    int over;         /* CMDR_OVER_TIME or CMDR_OVER_MEMORY, once passed. */
} cmdr_limits;
enum { CMDR_OVER_TIME = 1, CMDR_OVER_MEMORY };
/* Heap bytes in use, or 0 if unknown. */
#ifdef __GNUC__
__attribute__((visibility("hidden")))
#endif
size_t cmdr_heap(void);
#ifdef __GNUC__
__attribute__((visibility("hidden")))
#endif
double cmdr_now(void);
/* Tighten the line's limits, saving them in *outer; end_limits restores them,
 * and names the limit in *error if one set here was passed. */
#ifdef __GNUC__
__attribute__((visibility("hidden")))
#endif
void cmdr_begin_limits(double seconds, size_t bytes, cmdr_limits *outer);
#ifdef __GNUC__
__attribute__((visibility("hidden")))
#endif
void cmdr_end_limits(double seconds, size_t bytes, const cmdr_limits *outer, int status,
                     char **error);
/* Set once any session has a limit; until then no line looks for one. */
#ifdef __GNUC__
__attribute__((visibility("hidden")))
#endif
extern _Atomic int cmdr_limiting;
/* The limit passed, or 0. */
#ifdef __GNUC__
__attribute__((visibility("hidden")))
#endif
int cmdr_over_limit(void);
#ifdef __GNUC__
__attribute__((visibility("hidden")))
#endif
int cmdr_over_memory(void);
/* The line's deadline, or INFINITY. */
#ifdef __GNUC__
__attribute__((visibility("hidden")))
#endif
double cmdr_deadline(void);
#endif

#endif
