#define _POSIX_C_SOURCE 200809L
#include "cmdr.h"
#include "extensions.h"
#include "../ext/utf8/utf8.h"

#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#ifdef CMDR_EDITOR
#include "editor.h"
#endif

/* exit was called: main returns exit_status. */
static int exiting, exit_status;

/* exit [STATUS]: end cmdr. The interrupt flag stops the line and the script,
 * since try and retry do not catch it. */
static int exit_command(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv,
                        cmdr_value *result, char **error)
{
    size_t n = 0;
    if (argc > 1) return cmdr_error(error, "usage: exit [STATUS]");
    if (argc && cmdr_natural(&argv[0], &n, error)) return 1;
    if (n > 255) return cmdr_error(error, "exit: STATUS %zu is above 255", n);
    exiting = 1;
    exit_status = (int)n;
    cmdr_interrupt(1);
    return cmdr_error(error, "exit");
}

/* Only the executable has exit; a library host decides when it ends. */
static const cmdr_command commands[] = {
    {.name = "exit", .usage = "exit [STATUS]", .args = CMDR_ARGS(0, 1),
     .docstring = "End cmdr with STATUS, 0 to 255; default 0", .run = exit_command, .text = 1},
};
static const cmdr table = {commands, 1, &cmdr_primitives};

static int errors_json;

/* A JSON string, with each invalid UTF-8 byte as U+FFFD. */
static void put_json(const char *key, const char *text, FILE *out)
{
    const unsigned char *p = (const unsigned char *)text, *end = p + strlen(text);
    fprintf(out, "\"%s\": \"", key);
    while (p < end) {
        size_t n = utf8_length(p, end);
        if (!n) fputs("\\ufffd", out);
        else if (*p == '"' || *p == '\\') fprintf(out, "\\%c", *p);
        else if (*p < 0x20 || *p == 0x7f) fprintf(out, "\\u%04x", *p);
        else fwrite(p, 1, n, out);
        p += n ? n : 1;
    }
    fputc('"', out);
}

/* Report error on stderr. f says where it arose, or is NULL if no line did.
 * path is the file being run, or NULL. With --errors json, write one object a
 * line, leaving out what is unknown. */
static void report(const char *path, const char *error, const cmdr_failure *f)
{
    static const char *const kinds[] = {"error", "syntax", "name", "arguments", "error", "mismatch",
                                        "interrupted", "limit"};
    if (!error) error = "command failed";
    if (!errors_json) { fprintf(stderr, "cmdr: %s\n", error); return; }
    /* file and line hold the "PATH:LINE: " that a script's message starts with. */
    size_t n = path ? strlen(path) : 0;
    if (n && !strncmp(error, path, n) && error[n] == ':') {
        size_t digits = strspn(error + n + 1, "0123456789");
        if (digits && !strncmp(error + n + 1 + digits, ": ", 2)) error += n + digits + 3;
        else if (error[n + 1] == ' ') error += n + 2;
    }
    fprintf(stderr, "{\"kind\": \"%s\", ", kinds[f ? f->kind : 0]);
    put_json("message", error, stderr);
    if (f) fprintf(stderr, ", \"phase\": \"%s\"", f->checked ? "check" : "run");
    if (f && f->path[0]) path = f->path;
    if (path) { fputs(", ", stderr); put_json("file", path, stderr); }
    if (f && f->line) fprintf(stderr, ", \"line\": %lu", f->line);
    if (f && f->column)
        fprintf(stderr, ", \"column\": %lu, \"end_line\": %lu, \"end_column\": %lu", f->column,
                f->end_line, f->end_column);
    if (f && f->command[0]) { fputs(", ", stderr); put_json("command", f->command, stderr); }
    if (f && f->usage[0]) { fputs(", ", stderr); put_json("usage", f->usage, stderr); }
    fputs("}\n", stderr);
}

/* report the last failure; first is the pipeline's line, if no script holds it. */
static void report_failure(const char *path, const char *error, unsigned long first)
{
    cmdr_failure f;
    if (cmdr_last_failure(&f)) f = (cmdr_failure){.kind = CMDR_FAILURE_ERROR, .line = 1};
    if (!f.path[0] && f.line) {
        f.line += first - 1;
        f.end_line += first - 1;
    }
    report(path, error, &f);
}

static void report_errno(const char *path)
{
    char *error;
    cmdr_error(&error, "%s: %s", path, strerror(errno));
    report(path, error, NULL);
    free(error);
}

/* Evaluate the pipeline that starts at line first of the input. */
static int evaluate(cmdr_session *session, const char *line, unsigned long first)
{
    cmdr_value value;
    char *error;
    int status = cmdr_session_eval(session, line, &value, &error);
    if (!status) status = cmdr_renderable(&value, &error);
    fflush(stdout); /* Keep errors in order with earlier output. */
    if (status && !exiting) report_failure(NULL, error, first);
    else if (!status && cmdr_print(&value, stdout)) { report(NULL, "output failed", NULL); status = 1; }
    cmdr_free(&value);
    free(error);
    return status;
}

/* Run a script with arguments, or the standard prelude when path is NULL. */
static int load(cmdr_session *session, const char *path, size_t argc, char **argv)
{
    char *error;
    int status;
    if (!path) {
        status = cmdr_session_prelude(session, &error);
    } else {
        FILE *file = fopen(path, "r");
        if (!file) { report_errno(path); return 1; }
        fcntl(fileno(file), F_SETFD, FD_CLOEXEC); /* Programs it runs do not inherit it. */
        status = cmdr_session_load_args(session, file, path, argc, (const char *const *)argv,
                                        &error);
        fclose(file);
    }
    fflush(stdout);
    if (status && !exiting) report_failure(path, error, 1);
    free(error);
    return status;
}

/* Make each extension importable: its C commands as module _NAME, and each
 * of its scripts as a module named after the file, which imports _NAME.
 * Returns the names, which the session borrows until it closes. */
static char **add_extensions(cmdr_session *session)
{
    size_t n = 0, k = 0;
    while (cmdr_extensions[n].commands) ++n;
    while (cmdr_extension_scripts[k].path) ++k;
    char **names = cmdr_realloc(NULL, n + k + 1, sizeof(*names));
    for (size_t i = 0; i < n; ++i) {
        const char *origin = strrchr(cmdr_extensions[i].origin, '/') + 1; /* "ext/NAME" */
        names[i] = cmdr_realloc(NULL, strlen(origin) + 2, 1);
        sprintf(names[i], "_%s", origin);
        cmdr_session_add_module(session, names[i], cmdr_extensions[i].commands);
    }
    for (size_t i = 0; i < k; ++i) {
        const char *path = cmdr_extension_scripts[i].path, *base = strrchr(path, '/') + 1;
        names[n + i] = cmdr_strndup(base, strlen(base) - strlen(".cmdr"));
        cmdr_session_add_source(session, names[n + i], cmdr_extension_scripts[i].source, path);
    }
    names[n + k] = NULL;
    return names;
}

/* Evaluate -c's lines in turn, as a script's, stopping at the first failure. */
static int evaluate_lines(cmdr_session *session, const char *text)
{
    char *pipeline = NULL;
    size_t used = 0;
    unsigned long number = 0, first = 1;
    int status = 0;
    while (!status && *text) {
        size_t n = strcspn(text, "\n");
        n += text[n] == '\n';
        ++number;
        if (!used) first = number;
        if (!cmdr_join(&pipeline, &used, text, n) && used && !cmdr_continues(pipeline, text + n)) {
            used = 0;
            status = evaluate(session, pipeline, first);
        }
        text += n;
    }
    if (!status && used) status = evaluate(session, pipeline, first); /* Ends in a continuation. */
    free(pipeline);
    return status;
}

/* The whole of in, or NULL on a read error; *size is its length. */
static char *read_all(FILE *in, size_t *size)
{
    size_t used = 0, capacity = 4096, n;
    char *text = cmdr_realloc(NULL, capacity, 1);
    while ((n = fread(text + used, 1, capacity - used - 1, in)) > 0)
        if ((used += n) + 1 == capacity) text = cmdr_realloc(text, capacity *= 2, 1);
    text[used] = '\0';
    if (ferror(in)) { free(text); return NULL; }
    *size = used;
    return text;
}

/* Replace path's contents through a temporary file and a rename, so a failed
 * write leaves it whole. */
static int replace_file(const char *path, const char *text)
{
    struct stat info;
    char *temp = cmdr_realloc(NULL, strlen(path) + sizeof(".XXXXXX"), 1);
    sprintf(temp, "%s.XXXXXX", path);
    int fd = stat(path, &info) ? -1 : mkstemp(temp), status = fd < 0;
    if (!status) {
        FILE *out = fdopen(fd, "w");
        status = !out || fchmod(fd, info.st_mode & 07777) || fputs(text, out) < 0;
        if (out ? fclose(out) : close(fd)) status = 1;
        if (status || rename(temp, path)) { status = 1; unlink(temp); }
    }
    if (status) fprintf(stderr, "cmdr: %s: %s\n", path, strerror(errno));
    free(temp);
    return status;
}

/* cmdr --fmt: print each FILE formatted, rewrite it with -w, or with --check
 * list those that would change. No FILE, or -, is stdin. */
static int format_main(int argc, char **argv)
{
    int flat = 0, write = 0, check = 0, i = 1;
    for (; i < argc && argv[i][0] == '-' && argv[i][1]; ++i) {
        if (!strcmp(argv[i], "--flat")) flat = 1;
        else if (!strcmp(argv[i], "-w")) write = 1;
        else if (!strcmp(argv[i], "--check")) check = 1;
        else break;
    }
    int stdin_only = i == argc;
    for (int k = i; k < argc; ++k)
        if (argv[k][0] == '-' && (argv[k][1] || write)) stdin_only = -1;
    if ((write && check) || stdin_only < 0 || (write && stdin_only)) {
        fprintf(stderr, "usage: cmdr --fmt [--flat] [--check | -w] [FILE ...]\n");
        return 2;
    }
    int status = 0;
    for (int k = i; k < argc || (stdin_only && k == i); ++k) {
        const char *path = stdin_only || !strcmp(argv[k], "-") ? NULL : argv[k];
        FILE *in = path ? fopen(path, "r") : stdin;
        size_t size = 0;
        char *source = in ? read_all(in, &size) : NULL, *out, *error;
        if (in && in != stdin) fclose(in);
        if (!source) {
            fprintf(stderr, "cmdr: %s: %s\n", path ? path : "stdin", strerror(errno));
            status = 1;
            continue;
        }
        /* Formatting would stop at a NUL, and -w would write the rest away. */
        if (memchr(source, '\0', size)) {
            fprintf(stderr, "cmdr: %s: NUL byte\n", path ? path : "stdin");
            free(source);
            status = 1;
            continue;
        }
        if (cmdr_format(source, flat, &out, &error)) {
            fprintf(stderr, "cmdr: %s:%s\n", path ? path : "stdin", error);
            free(error);
            status = 1;
        } else if (check) {
            if (strcmp(source, out)) { puts(path ? path : "stdin"); status = 1; }
        } else if (write) {
            if (strcmp(source, out) && replace_file(path, out)) status = 1;
        } else if (fputs(out, stdout) < 0) {
            status = 1;
        }
        free(source);
        free(out);
    }
    if (fflush(stdout)) status = 1;
    return status;
}

/* --trace: "+ COMMAND ARGS" before each call, "= RESULT" after, on stderr. */
static void trace_call(void *data, unsigned depth, const char *name, size_t argc,
                       const cmdr_value *argv, const cmdr_value *result, int status)
{
    fflush(stdout); /* In order with output so far. */
    fprintf(stderr, "%*s%s", (int)depth * 2, "", result ? "=" : "+");
    if (!result) fprintf(stderr, " %s", name);
    for (size_t i = 0; i < (result ? 1 : argc); ++i) {
        char *text = cmdr_describe(result ? result : &argv[i]);
        fprintf(stderr, " %s", status == CMDR_MISMATCH ? "mismatch" : status ? "error" : text);
        free(text);
    }
    fputc('\n', stderr);
}

/* cmdr --check: check each FILE in its own session, running none. */
static int check_main(const char *prelude, int argc, char **argv)
{
    int status = 0;
    for (int i = 0; i < argc; ++i) {
        cmdr_session *session = cmdr_session_open(&table, 1, NULL);
        char **modules = add_extensions(session), *error = NULL;
        int failed = load(session, prelude, 0, NULL);
        FILE *in = failed ? NULL : fopen(argv[i], "r");
        if (in) {
            failed = cmdr_session_check(session, in, argv[i], &error);
            fclose(in);
            if (failed) report_failure(argv[i], error, 1);
            free(error);
        } else if (!failed) {
            report_errno(argv[i]);
            failed = 1;
        }
        if (failed) status = 1;
        cmdr_session_close(session);
        for (char **name = modules; *name; ++name) free(*name);
        free(modules);
    }
    return status;
}

/* The whole pipeline is `quit` or `exit`, ignoring surrounding blanks. */
static int quits(const char *pipeline)
{
    char word[6];
    int end = 0;
    return sscanf(pipeline, " %5s %n", word, &end) == 1 && !pipeline[end]
        && (!strcmp(word, "quit") || !strcmp(word, "exit"));
}

/* SIGINT or SIGTERM: the running line fails with "interrupted", stopping its
 * program, and main exits by the first such signal after closing the session.
 * At an interactive prompt, SIGINT only drops the pipeline. Without
 * SA_RESTART, so the signal also ends a blocking read or wait. */
static volatile sig_atomic_t received;

static void interrupt(int number)
{
    if (!received) received = number;
    cmdr_interrupt(1);
}

/* Evaluate one pipeline per line from stdin, continuing after failures. */
static int run(cmdr_session *session, const char *banner)
{
    int interactive = isatty(STDIN_FILENO);
    char *line = NULL, *pipeline = NULL;
    size_t capacity = 0, used = 0;
    unsigned long number = 0, first = 1;
    int status = 0;
    int color = 0;
#ifdef CMDR_EDITOR
    editor *ed = interactive ? editor_open(cmdr_session_commands(session)) : NULL;
    color = ed && editor_color(ed);
#endif
    if (interactive) printf(color ? "\x1b[1;36m%s\x1b[0m\n" : "%s\n", banner); /* Bold cyan. */
    for (;;) {
        const char *prompt = used ? "...> " : "cmdr> ";
        ssize_t n;
#ifdef CMDR_EDITOR
        /* On a plain terminal linenoise reads without checking the flag first. */
        if (color) {
            n = editor_read(ed, editor_prompt(ed, used != 0), &line, &capacity);
        } else
#endif
        {
            if (interactive) { fputs(prompt, stdout); fflush(stdout); }
            /* A SIGINT before the read sets only the flag; the read would block. */
            n = cmdr_interrupted() ? -1 : getline(&line, &capacity, stdin);
        }
        /* Ctrl-C at an interactive prompt drops the pipeline: a key (-2) to the
         * editor in raw mode, else SIGINT, which ends a cooked read with EINTR. */
        if (cmdr_interrupted() ? interactive && received != SIGTERM : n == -2) {
            if (n != -2) { putchar('\n'); clearerr(stdin); }
            cmdr_interrupt(0);
            received = 0;
            used = 0;
            continue;
        }
        if (cmdr_interrupted()) break;
        ++number;
        if (!used) first = number;
        if (n >= 0 && memchr(line, '\0', (size_t)n)) {
            report(NULL, "NUL byte", &(cmdr_failure){.kind = CMDR_FAILURE_ERROR, .line = number});
            status = 1;
            used = 0;
            continue;
        }
        if (n >= 0 && cmdr_join(&pipeline, &used, line, (size_t)n)) continue;
#ifdef CMDR_EDITOR
        if (ed && used && editor_continues(ed, pipeline)) continue; /* The rest of a paste. */
#endif
        if (!used) break;
        used = 0;
        if (interactive && quits(pipeline)) break;
#ifdef CMDR_EDITOR
        if (ed) editor_remember(ed, pipeline);
#endif
        size_t blanks = strspn(pipeline, " \t");
        if (pipeline[blanks] == '|') { /* Each line runs as it arrives; a script can look ahead. */
            report(NULL, "a line here cannot start with '|', since the line before it has run; "
                   "end that line with '|'",
                   &(cmdr_failure){.kind = CMDR_FAILURE_SYNTAX, .checked = 1, .line = first, .end_line = first,
                                   .column = blanks + 1, .end_column = blanks + 2});
            status = 1;
        } else if (evaluate(session, pipeline, first)) {
            status = 1;
        }
        if (cmdr_interrupted()) break;
        if (n < 0) break;
    }
    if (ferror(stdin) && !cmdr_interrupted()) {
        report_errno("stdin");
        status = 1;
    }
#ifdef CMDR_EDITOR
    editor_close(ed);
#endif
    free(line);
    free(pipeline);
    return status;
}

static void print_usage(FILE *out)
{
    fputs("usage: cmdr [--user] [--trace] [--errors json] [--limit-time SECONDS]\n"
          "            [-c PIPELINE | FILE [ARG ...]]\n"
          "       cmdr [--user] [--errors json] --check FILE ...\n"
          "       cmdr --fmt [--flat] [--check | -w] [FILE ...]\n"
          "       cmdr --help | --version\n"
          "\n"
          "cmdr -c help lists the commands, the modules, and the syntax.\n"
          "cmdr -c 'help NAME' describes one command or module.\n", out);
}

int main(int argc, char **argv)
{
    if (argc == 2 && (!strcmp(argv[1], "--help") || !strcmp(argv[1], "-h"))) {
        print_usage(stdout);
        return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "--version")) {
        printf("cmdr %s\n", CMDR_VERSION);
        return 0;
    }
    if (argc > 1 && !strcmp(argv[1], "--fmt")) return format_main(argc - 1, argv + 1);
    /* --user replaces the standard prelude with ~/.cmdr/prelude.cmdr. */
    int user = 0, trace = 0;
    double seconds = 0; /* --limit-time; 0 for none. */
    for (int used; argc > 1; argc -= used, argv += used) {
        used = 1;
        if (!user && !strcmp(argv[1], "--user")) user = 1;
        else if (!trace && !strcmp(argv[1], "--trace")) trace = 1;
        else if (!errors_json && argc > 2 && !strcmp(argv[1], "--errors") && !strcmp(argv[2], "json")) errors_json = used = 2;
        else if (!seconds && argc > 2 && !strcmp(argv[1], "--limit-time")) {
            char *error = NULL;
            if (cmdr_number(argv[2], &seconds, &error) || !(seconds > 0)) {
                fprintf(stderr, "cmdr: --limit-time: %s is not a number of seconds above 0\n", argv[2]);
                free(error);
                return 2;
            }
            used = 2;
        }
        else break;
    }
    int command = argc > 1 && !strcmp(argv[1], "-c");
    int check = !trace && !seconds && argc > 2 && !strcmp(argv[1], "--check") && argv[2][0] != '-';
    if ((command && argc != 3) || (!command && !check && argc > 1 && argv[1][0] == '-')) {
        print_usage(stderr);
        return 2;
    }
    char *path = NULL;
    if (user) {
        const char *home = getenv("HOME");
        if (!home || !*home) { fprintf(stderr, "cmdr: --user: HOME is not set\n"); return 1; }
        path = cmdr_realloc(NULL, strlen(home) + sizeof("/.cmdr/prelude.cmdr"), 1);
        sprintf(path, "%s/.cmdr/prelude.cmdr", home);
    }
    /* A shell ignores SIGINT for background jobs; keep that, as sh does.
     * SIGTERM's default would end cmdr and leave its program running. */
    struct sigaction action = {.sa_handler = interrupt}, old;
    sigemptyset(&action.sa_mask);
    for (int i = 0; i < 2; ++i) {
        int sig = i ? SIGTERM : SIGINT;
        if (!sigaction(sig, NULL, &old) && old.sa_handler != SIG_IGN) sigaction(sig, &action, NULL);
    }
    /* An ignored SIGCHLD survives exec and makes the kernel reap children,
     * so run's waitpid would fail. */
    signal(SIGCHLD, SIG_DFL);
    if (check) {
        int failed = check_main(path, argc - 2, argv + 2);
        free(path);
        return failed;
    }
    cmdr_session *session = cmdr_session_open(&table, 1, stdout);
    char **modules = add_extensions(session);
    int status = load(session, path, 0, NULL);
    if (trace) cmdr_set_trace(trace_call, NULL); /* Not the prelude. */
    if (seconds) cmdr_session_limit(session, seconds, 0);
    if (!status) {
        if (command) {
            status = evaluate_lines(session, argv[2]);
        } else if (argc == 1) {
            const char *prelude = path ? path : "standard";
            char *banner = cmdr_realloc(NULL, strlen(prelude) + sizeof("cmdr  (prelude: )") + strlen(CMDR_VERSION), 1);
            sprintf(banner, "cmdr %s (prelude: %s)", CMDR_VERSION, prelude);
            status = run(session, banner);
            free(banner);
        } else {
            status = load(session, argv[1], (size_t)argc - 2, argv + 2);
        }
    }
    cmdr_session_close(session);
    for (char **name = modules; *name; ++name) free(*name);
    free(modules);
    free(path);
    if (exiting && !received) return fflush(stdout) ? 1 : exit_status;
    if (cmdr_interrupted()) { /* So a calling shell sees the interrupt and stops. */
        int sig = received ? received : SIGINT; /* An extension may set the flag. */
        fflush(stdout);
        signal(sig, SIG_DFL);
        raise(sig);
    }
    return status ? 1 : 0;
}
