/* Checks for the embedding API: host commands, sessions, scripts, threads. */
#define _POSIX_C_SOURCE 200809L
#include "cmdr.h"

#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define CHECK(cond) do { \
    if (!(cond)) { \
        fprintf(stderr, "%s:%d: check failed: %s\n", __FILE__, __LINE__, #cond); \
        abort(); \
    } \
} while (0)

/* Count calls through user and mark the text. */
static int bang(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv,
                cmdr_value *result, char **error)
{
    if (argc != 1) return cmdr_error(error, "usage: bang TEXT");
    ++*(int *)user;
    size_t n = strlen(cmdr_text_of(&argv[0]));
    char *text = cmdr_realloc(NULL, n + 2, 1);
    text[0] = '!';
    memcpy(text + 1, cmdr_text_of(&argv[0]), n + 1);
    *result = cmdr_text_owned(text);
    return 0;
}

/* Evaluate source, which must succeed, and return its value as printed. */
static char *eval(cmdr_session *session, const char *source)
{
    cmdr_value value;
    char *error, *text = NULL;
    size_t size = 0;
    int status = cmdr_session_eval(session, source, &value, &error);
    if (status) fprintf(stderr, "%s: %s\n", source, error);
    CHECK(status == 0 && error == NULL);
    FILE *out = open_memstream(&text, &size);
    CHECK(out && !cmdr_print(&value, out));
    fclose(out);
    cmdr_free(&value);
    return text;
}

static void expect(cmdr_session *session, const char *source, const char *printed)
{
    char *text = eval(session, source);
    if (strcmp(text, printed)) fprintf(stderr, "%s: got '%s'\n", source, text);
    CHECK(!strcmp(text, printed));
    free(text);
}

static void expect_error(cmdr_session *session, const char *source, int status,
                         const char *message)
{
    cmdr_value value;
    char *error;
    CHECK(cmdr_session_eval(session, source, &value, &error) == status);
    CHECK(cmdr_kind_of(&value) == CMDR_NONE && error && strstr(error, message));
    free(error);
}

static void host_commands(void)
{
    int calls = 0;
    cmdr_value greeting = cmdr_text("hi", 2);
    const cmdr_command commands[] = {
        {.name = "bang", .usage = "bang TEXT", .docstring = "Mark text", .run = bang,
         .user = &calls, .text = 1},
        {.name = "upper", .run = bang, .user = &calls, .text = 1}, /* Shadows. */
        {.name = "greeting", .value = &greeting},
    };
    const cmdr table = {commands, 3, &cmdr_primitives};
    cmdr_session *session = cmdr_session_open(&table, 1, NULL);
    expect(session, "list 'a b' '' 'a|b' | map bang", "!a b\n!\n!a|b\n");
    CHECK(calls == 3);
    expect(session, "upper x", "!x\n");
    expect(session, "lower X", "x\n");
    /* A host's constant is a command and a $NAME, as an as binding is. */
    expect(session, "greeting", "hi\n");
    expect(session, "text $greeting there", "hi there\n");
    expect_error(session, "greeting x", 1, "greeting takes no arguments");
    expect(session, "help | filter 'Mark text' | count", "1\n");
    expect_error(session, "bang", 1, "usage: bang TEXT");
    expect_error(session, "list a | bang", 1, "command 'bang' expects text");
    /* The whole line compiles first, so nothing runs. */
    expect_error(session, "bang a | bogus", 1, "unknown command: bogus");
    CHECK(calls == 4);
    /* A host table can omit the primitives. */
    cmdr_session *bare = cmdr_session_open(&(cmdr){commands, 1, NULL}, 0, NULL);
    expect_error(bare, "text a", 1, "unknown command: text");
    expect(bare, "bang a", "!a\n");
    cmdr_session_close(bare);
    cmdr_session_close(session);
    /* Host commands shadow the prelude too; a later def shadows them. */
    const cmdr_command last[] = {{.name = "last", .run = bang, .user = &calls, .text = 1}};
    session = cmdr_session_open(&(cmdr){last, 1, &cmdr_primitives}, 1, NULL);
    char *error;
    CHECK(!cmdr_session_prelude(session, &error) && !error);
    expect(session, "last x", "!x\n");
    expect(session, "list a b | first", "a\n");
    expect(session, "def last { (x) upper $x }", "");
    expect(session, "last x", "X\n");
    cmdr_session_close(session);
    cmdr_free(&greeting);
}

static void definitions(void)
{
    cmdr_session *a = cmdr_session_open(&cmdr_primitives, 1, NULL);
    cmdr_session *b = cmdr_session_open(&cmdr_primitives, 1, NULL);
    char *error;
    CHECK(!cmdr_session_prelude(a, &error) && !error);
    expect(a, "list x y | last", "y\n");
    expect_error(b, "list x y | last", 1, "unknown command: last");
    /* Definitions are lexical: g keeps the f it was defined with. */
    expect(a, "def f { upper }", "");
    expect(a, "def g { f }", "");
    expect(a, "def f { lower }", "");
    expect(a, "g aB", "AB\n");
    expect(a, "f aB", "ab\n");
    expect_error(b, "f x", 1, "unknown command: f");
    /* The live view sees later definitions; the evaluated scope did not. */
    CHECK(cmdr_find(cmdr_session_commands(a), "g"));
    CHECK(!cmdr_find(cmdr_session_commands(b), "g"));
    cmdr_value value, arg = cmdr_text("q", 1);
    CHECK(!cmdr_call(cmdr_session_commands(a), "g", 1, &arg, &value, &error));
    CHECK(!strcmp(cmdr_text_of(&value), "Q"));
    cmdr_free(&value);
    cmdr_free(&arg);
    expect_error(a, "text a | equals b", CMDR_MISMATCH, "equals: a differs from b");
    /* An as binding is a command with a value, which $NAME refers to. */
    expect(a, "list p q | as pair", "");
    expect(a, "pair | count", "2\n");
    expect(a, "list $pair x | count", "2\n");
    CHECK(cmdr_find(cmdr_session_commands(a), "pair")->value);
    CHECK(!cmdr_find(cmdr_session_commands(a), "g")->value);
    cmdr_session_close(a);
    cmdr_session_close(b);
}

static void scripts(void)
{
    char *text = NULL;
    size_t size = 0;
    FILE *out = open_memstream(&text, &size);
    CHECK(out);
    cmdr_session *session = cmdr_session_open(&cmdr_primitives, 1, out);
    char *error;
    const char good[] = "# defs\ndef shout { upper |\n  # note\n  text ! }\ntext a | shout\n";
    FILE *in = fmemopen((void *)good, sizeof(good) - 1, "r");
    CHECK(!cmdr_session_load(session, in, "good.cmdr", &error) && !error);
    fclose(in);
    const char bad[] = "text b\n\nbogus\ntext unreachable\n";
    in = fmemopen((void *)bad, sizeof(bad) - 1, "r");
    CHECK(cmdr_session_load(session, in, "bad.cmdr", &error) == 1);
    fclose(in);
    CHECK(!strcmp(error, "bad.cmdr:3: unknown command: bogus"));
    free(error);
    const char open[] = "text c |";
    in = fmemopen((void *)open, sizeof(open) - 1, "r");
    CHECK(cmdr_session_load(session, in, "open.cmdr", &error) == 1);
    fclose(in);
    CHECK(strstr(error, "open.cmdr:1: expected a command after '|'"));
    free(error);
    expect(session, "text z | shout", "Z !\n");
    fclose(out);
    CHECK(!strcmp(text, "A !\nb\n"));
    free(text);
    cmdr_session_close(session);
}

/* A script file loaded with arguments sees them through script-args. */
static void script_args(void)
{
    char path[] = "/tmp/cmdr-test-XXXXXX";
    int fd = mkstemp(path);
    CHECK(fd >= 0);
    const char source[] = "def given { () script-args | join , }\n";
    CHECK(write(fd, source, sizeof(source) - 1) == (ssize_t)(sizeof(source) - 1));
    FILE *in = fdopen(fd, "r");
    CHECK(in && !fseek(in, 0, SEEK_SET));
    cmdr_session *session = cmdr_session_open(&cmdr_primitives, 1, NULL);
    char *error;
    const char *argv[] = {"a", "b c"};
    CHECK(!cmdr_session_load_args(session, in, path, 2, argv, &error) && !error);
    fclose(in);
    unlink(path);
    expect(session, "given", "a,b c\n");
    cmdr_session_close(session);
}

/* A host's argument range is checked before the line runs, and help lists the
 * host's table once. */
static void argument_ranges(void)
{
    static const cmdr_command commands[] = {
        {.name = "one", .usage = "one TEXT", .run = bang, .args = CMDR_ARGS(1, 1), .text = 1},
        {.name = "own", .usage = "own TEXT", .run = bang, .text = 1},
    };
    static const cmdr table = {commands, 2, &cmdr_primitives};
    cmdr_session *session = cmdr_session_open(&table, 1, NULL);
    char *error;
    CHECK(!cmdr_session_prelude(session, &error) && !error);
    expect_error(session, "fail ran | one a", 1, "usage: one TEXT");
    expect_error(session, "fail ran | own a", 1, "ran"); /* Unchecked without a range. */
    expect(session, "help | lines | keep { starts-with 'one ' } | count", "1\n");
    cmdr_session_close(session);
}

/* A check binds names but runs nothing. */
static void check_script(void)
{
    cmdr_session *session = cmdr_session_open(&cmdr_primitives, 1, stdout);
    char *error;
    char source[] = "fail ran | as x\nlist $x | count\ndef f { (a) $a }\nf\n";
    FILE *in = fmemopen(source, sizeof(source) - 1, "r");
    CHECK(in && cmdr_session_check(session, in, "s", &error) == 1);
    CHECK(error && !strcmp(error, "s:4: command 'f' expects 1 argument, got 0"));
    free(error);
    if (in) fclose(in);
    cmdr_session_close(session);
}

static void sandbox(void)
{
    cmdr_session *session = cmdr_session_open(&cmdr_pure, 0, NULL);
    char *error;
    CHECK(!cmdr_session_prelude(session, &error) && !error);
    expect(session, "path-basename a/b.c | path-stem", "b\n");
    const char *denied[] = {"read x", "run true", "files", "load x", "sh true", "cat x",
                            "run-with $(list) true", "run-live true", "run-line true", "run-all $(list) 1", "spawn $(list) true"};
    for (size_t i = 0; i < sizeof(denied) / sizeof(denied[0]); ++i)
        expect_error(session, denied[i], 1, "unknown command");
    expect(session, "help | filter load | count", "0\n");
    /* Without effects, import finds only the host's modules. */
    expect_error(session, "import fs", 1, "import fs: not a module this host provides");
    cmdr_session_add_source(session, "greet", "def hi { () text hello }\n", "greet.cmdr");
    expect(session, "import greet", "");
    expect(session, "greet.hi", "hello\n");
    cmdr_session_close(session);
    /* The effects prelude needs the effect primitives. */
    session = cmdr_session_open(&cmdr_pure, 1, NULL);
    CHECK(cmdr_session_prelude(session, &error) == 1);
    CHECK(strstr(error, "prelude-effects.cmdr:4: unknown command: read"));
    free(error);
    cmdr_session_close(session);
}

static int marker;

static void quit_with_42(void *data, size_t size)
{
    _exit(size == SIZE_MAX && data == &marker ? 42 : 3);
}

static void returns(void *data, size_t size) {}

/* Fail an allocation in a child; return its exit status. */
static int exhaust(void (*handler)(void *, size_t))
{
    pid_t pid = fork();
    CHECK(pid >= 0);
    if (!pid) {
        cmdr_set_out_of_memory(handler, &marker);
        cmdr_realloc(NULL, SIZE_MAX, 2);
        _exit(0);
    }
    int status;
    CHECK(waitpid(pid, &status, 0) == pid && WIFEXITED(status));
    return WEXITSTATUS(status);
}

static void out_of_memory(void)
{
    CHECK(exhaust(quit_with_42) == 42);
    CHECK(exhaust(returns) == 1);
    CHECK(exhaust(NULL) == 1);
    /* A zero size allocates, as a zero count does, instead of dividing by it. */
    void *p = cmdr_realloc(NULL, 4, 0);
    CHECK(p != NULL);
    free(p);
}

/* cmdr_push grows lists from empty, from a full allocation, and from a
 * clone; ASan reports a write past any of them. */
static void lists(void)
{
    enum { N = 1000 };
    cmdr_value grown = cmdr_list();
    for (int i = 0; i < N; ++i) cmdr_push(&grown, cmdr_text("x", 1));
    CHECK(cmdr_count(&grown) == N && !strcmp(cmdr_text_of(cmdr_item(&grown, N - 1)), "x"));
    /* Four items fill the first allocation, so the fifth grows a full one. */
    cmdr_value whole = cmdr_list();
    for (int i = 0; i < 4; ++i) cmdr_push(&whole, cmdr_text("w", 1));
    cmdr_push(&whole, cmdr_text("v", 1));
    CHECK(cmdr_count(&whole) == 5 && !strcmp(cmdr_text_of(cmdr_item(&whole, 4)), "v"));
    cmdr_value copy;
    char *error = NULL;
    CHECK(!cmdr_clone(&grown, &copy, &error));
    for (int i = 0; i < N; ++i) cmdr_push(&copy, cmdr_text("y", 1));
    CHECK(cmdr_count(&copy) == 2 * N && !strcmp(cmdr_text_of(cmdr_item(&copy, 2 * N - 1)), "y"));
    cmdr_free(&grown);
    cmdr_free(&whole);
    cmdr_free(&copy);
}

/* Each thread nests a chain of defs and meets the other at the bottom, so
 * both are deep at once. A shared depth would exceed the limit. */
enum { CHAIN = 100 };

typedef struct {
    int status;
} party;

/* A mutex and condition, not semaphores: macOS lacks sem_timedwait. */
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t arrival = PTHREAD_COND_INITIALIZER;
static int arrived;

static int meet(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv,
                cmdr_value *result, char **error)
{
    struct timespec deadline;
    clock_gettime(CLOCK_REALTIME, &deadline);
    deadline.tv_sec += 10;
    pthread_mutex_lock(&lock);
    ++arrived;
    pthread_cond_broadcast(&arrival);
    while (arrived < 2 && pthread_cond_timedwait(&arrival, &lock, &deadline) != ETIMEDOUT) {}
    int met = arrived >= 2;
    pthread_mutex_unlock(&lock);
    if (!met) return cmdr_error(error, "meet: the other thread did not arrive");
    *result = cmdr_text("met", 3);
    return 0;
}

static void *deep(void *arg)
{
    party *p = arg;
    const cmdr_command commands[] = {{.name = "meet", .run = meet, .user = p}};
    const cmdr table = {commands, 1, &cmdr_primitives};
    cmdr_session *session = cmdr_session_open(&table, 1, NULL);
    char line[64];
    expect(session, "def d0 { () meet }", "");
    for (int i = 1; i < CHAIN; ++i) {
        snprintf(line, sizeof(line), "def d%d { () d%d }", i, i - 1);
        expect(session, line, "");
    }
    snprintf(line, sizeof(line), "d%d", CHAIN - 1);
    cmdr_value value;
    char *error;
    p->status = cmdr_session_eval(session, line, &value, &error);
    if (p->status) fprintf(stderr, "%s\n", error);
    cmdr_free(&value);
    free(error);
    cmdr_session_close(session);
    return NULL;
}

static void threads(void)
{
    party a = {-1}, b = {-1};
    pthread_t ta, tb;
    CHECK(!pthread_create(&ta, NULL, deep, &a) && !pthread_create(&tb, NULL, deep, &b));
    CHECK(!pthread_join(ta, NULL) && !pthread_join(tb, NULL));
    CHECK(a.status == 0 && b.status == 0);
}

/* Set the interrupt flag, as a SIGINT handler would while a line runs. */
static int stop(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv,
                cmdr_value *result, char **error)
{
    cmdr_interrupt(1);
    *result = cmdr_text("", 0);
    return 0;
}

/* The flag fails every later call, try does not catch it, and it stays set
 * until the host clears it. */
static void interrupts(void)
{
    const cmdr_command commands[] = {{.name = "stop", .run = stop}};
    const cmdr table = {commands, 1, &cmdr_pure};
    cmdr_session *session = cmdr_session_open(&table, 0, NULL);
    expect_error(session, "stop | upper", 1, "interrupted");
    CHECK(cmdr_interrupted());
    expect_error(session, "text a", 1, "interrupted");
    cmdr_interrupt(0);
    expect_error(session, "try { () stop | upper } caught", 1, "interrupted");
    cmdr_interrupt(0);
    expect(session, "try { () text a | equals b } caught", "caught\n");
    /* A value stage calls no command, so it checks the flag itself. */
    expect(session, "text a | as v", "");
    cmdr_interrupt(1);
    expect_error(session, "$v", 1, "interrupted");
    cmdr_interrupt(0);
    cmdr_session_close(session);
}

static void *interrupt_soon(void *arg)
{
    struct timespec pause = {0, 100 * 1000 * 1000};
    nanosleep(&pause, NULL);
    cmdr_interrupt(1);
    return NULL;
}

static double seconds(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)t.tv_sec + (double)t.tv_nsec / 1e9;
}

/* Whether every child was reaped. On macOS, a posix_spawnp that misses in a
 * PATH directory leaves a child that the kernel soon removes, so wait a second. */
static int no_children(void)
{
    for (int i = 0; i < 100; ++i) {
        pid_t left = waitpid(-1, NULL, WNOHANG);
        if (left) return left < 0 && errno == ECHILD;
        nanosleep(&(struct timespec){0, 10 * 1000 * 1000}, NULL);
    }
    return 0;
}

/* An interrupt from another thread, with no signal to the waiting thread,
 * stops the program it waits for, with or without a timeout, and reaps it. */
static void interrupt_waits(void)
{
    cmdr_session *session = cmdr_session_open(&cmdr_primitives, 1, NULL);
    const char *lines[] = {"run sleep 30", "run-in / sleep 30",
                           "list timeout 60 | run-with sleep 30"};
    for (size_t i = 0; i < sizeof(lines) / sizeof(*lines); ++i) {
        pthread_t t;
        double start = seconds();
        CHECK(!pthread_create(&t, NULL, interrupt_soon, NULL));
        expect_error(session, lines[i], 1, "sleep: interrupted");
        CHECK(!pthread_join(t, NULL));
        CHECK(seconds() - start < 5);
        CHECK(no_children());
        cmdr_interrupt(0);
    }
    /* Cleared, the pipe no longer wakes a wait. */
    expect(session, "run sh -c 'sleep 0.2; echo done'", "done\n");
    cmdr_session_close(session);
}

/* Return the block argument, so the test can call it through the API. */
static int keep_block(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv,
                      cmdr_value *result, char **error)
{
    if (argc != 1 || cmdr_kind_of(&argv[0]) != CMDR_BLOCK)
        return cmdr_error(error, "usage: keep-block BLOCK");
    return cmdr_clone(&argv[0], result, error);
}

/* A block with a default accepts 1 or 2 arguments; cmdr_run fills the second. */
static void block_defaults(void)
{
    const cmdr_command commands[] = {{.name = "keep-block", .run = keep_block}};
    const cmdr table = {commands, 1, &cmdr_primitives};
    cmdr_session *session = cmdr_session_open(&table, 1, NULL);
    cmdr_value block, out;
    char *error;
    CHECK(!cmdr_session_eval(session, "keep-block { (a b=2) text $a $b }", &block, &error));
    CHECK(cmdr_kind_of(&block) == CMDR_BLOCK);
    CHECK(!cmdr_block_arity(&block, 1, &error) && !cmdr_block_arity(&block, 2, &error));
    CHECK(cmdr_block_arity(&block, 0, &error) && strstr(error, "block takes 1 to 2 arguments, got 0"));
    free(error);
    CHECK(cmdr_block_arity(&block, 3, &error));
    free(error);
    cmdr_value args[] = {cmdr_text("x", 1), cmdr_text("y", 1)};
    CHECK(!cmdr_run(&block, 1, args, &out, &error) && !strcmp(cmdr_text_of(&out), "x 2"));
    cmdr_free(&out);
    CHECK(!cmdr_run(&block, 2, args, &out, &error) && !strcmp(cmdr_text_of(&out), "x y"));
    cmdr_free(&out);
    cmdr_free(&args[0]);
    cmdr_free(&args[1]);
    cmdr_free(&block);
    cmdr_session_close(session);
}

typedef struct {
    char kinds[64]; /* One letter per token. */
    size_t count, stop;
} tokens;

static int record(const cmdr_token *t, void *data)
{
    tokens *ts = data;
    static const char letters[] = "wr|#{}(p)$]";
    ts->kinds[ts->count++] = (char)(t->command && t->kind == CMDR_TOKEN_WORD ? 'c' : letters[t->kind]);
    return ts->count == ts->stop;
}

/* Kinds of text's tokens, with c for a word that starts a stage. */
static const char *kinds(const char *text, unsigned char *quoted, size_t stop)
{
    static tokens ts;
    ts = (tokens){.stop = stop};
    cmdr_scan(text, strlen(text), quoted, record, &ts);
    ts.kinds[ts.count] = '\0';
    return ts.kinds;
}

/* cmdr_scan reads tokens as the parser does, and tolerates unfinished input. */
static void scanning(void)
{
    CHECK(!strcmp(kinds("# a | b", NULL, 0), "#"));
    CHECK(!strcmp(kinds("text a#b $x | upper", NULL, 0), "cwr|c"));
    CHECK(!strcmp(kinds("each { (x y=1) text $x } | join ,", NULL, 0), "c{(ppw)cr}|cw"));
    CHECK(!strcmp(kinds("text $(upper (a)) b", NULL, 0), "c$cw]w"));
    /* A comment runs to its line's end, so it hides a '}' on that line. */
    CHECK(!strcmp(kinds("each { # note }", NULL, 0), "c{#"));
    CHECK(!strcmp(kinds("each { # note\n}", NULL, 0), "c{#}"));
    /* Unclosed: the block and the quote run to the end. */
    CHECK(!strcmp(kinds("each { (x) upper | text \"a } b", NULL, 0), "c{(p)c|cw"));
    CHECK(!strcmp(kinds("text $(upper", NULL, 0), "c$c"));
    /* Escaped and quoted pipes are text. */
    CHECK(!strcmp(kinds("text a\\|b 'c|d'", NULL, 0), "cww"));
    CHECK(!strcmp(kinds("a b c", NULL, 2), "cw"));
    unsigned char quoted[16];
    const char *line = "x 'a b' c\\d";
    kinds(line, quoted, 0);
    const char *want = "00111110011";
    for (size_t i = 0; i < strlen(line); ++i) CHECK(quoted[i] == want[i] - '0');
    /* A comment is '#' where a line starts, in a block too. */
    CHECK(!strcmp(kinds("each {\n  # note\n  upper\n}", NULL, 0), "c{#c}"));
    CHECK(!strcmp(kinds("each { text a #b }", NULL, 0), "c{cww}"));
}

/* Lines join while a '|' ends them, or a block or sub-pipeline is open
 * outside quotes; a newline separates them. */
static void joining(void)
{
    char *pipeline = NULL;
    size_t used = 0;
    CHECK(cmdr_join(&pipeline, &used, "each { (x)", 10));
    CHECK(cmdr_join(&pipeline, &used, "  # note", 8));
    CHECK(cmdr_join(&pipeline, &used, "  text $x", 9));
    CHECK(cmdr_join(&pipeline, &used, "  | upper $(", 12));
    CHECK(cmdr_join(&pipeline, &used, "    text b", 10));
    CHECK(!cmdr_join(&pipeline, &used, ") }\n", 4));
    CHECK(!strcmp(pipeline, "each { (x)\n\n  text $x\n  | upper $(\n    text b\n) }\n"));
    used = 0;
    CHECK(!cmdr_join(&pipeline, &used, "each { text \"a\n", 15));
    used = 0;
    CHECK(!cmdr_join(&pipeline, &used, "text a\\\n", 8));
    /* A '|' that starts the next line continues, past blank and comment lines. */
    CHECK(cmdr_continues("text a\n", "\n # note |\n\t| upper\n"));
    CHECK(!cmdr_continues("text a\n", "text b\n| upper\n") && !cmdr_continues("text a\n", "# | x\n"));
    CHECK(!cmdr_continues("# note\n", "| upper\n") && !cmdr_continues("\n", "| upper\n"));
    CHECK(!cmdr_continues("text \"a\n", "| b\"\n") && !cmdr_continues("text 'a\n", "# c\n| b'\n"));
    free(pipeline);
}

static void syntax_and_format(void)
{
    char *error, *out;
    /* Names are not resolved; structure is checked. */
    CHECK(!cmdr_check_syntax("nonesuch $nobody { (x) also-none }", &error));
    CHECK(cmdr_check_syntax("each { text a\nupper }", &error));
    CHECK(!strcmp(error, "newline inside a pipeline must be next to '|'"));
    free(error);
    CHECK(cmdr_check_syntax("each { (b=1 a) upper }", &error));
    free(error);
    CHECK(!cmdr_format("list a |\n  each { (x) upper $x }\n", 0, &out, &error));
    CHECK(!strcmp(out, "list a | each { (x) upper $x }\n"));
    free(out);
    CHECK(!cmdr_format("", 1, &out, &error));
    CHECK(!strcmp(out, ""));
    free(out);
    CHECK(cmdr_format("text a\ntext {b\n", 1, &out, &error));
    CHECK(!out);
    CHECK(!strcmp(error, "2: unclosed '{'"));
    free(error);
}

/* A host command that takes a block, and one that evaluates a line. */
static int nested(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv,
                  cmdr_value *result, char **error)
{
    (void)user;
    (void)argc;
    return cmdr_eval(repl, cmdr_text_of(&argv[0]), result, error);
}

static void failures(void)
{
    static const cmdr_command commands[] = {
        {.name = "pair", .usage = "pair VALUE BLOCK", .run = bang, .args = CMDR_ARGS(2, 2), .body = CMDR_BODY(1, 2)},
        {.name = "eval", .run = nested, .args = CMDR_ARGS(1, 1), .text = 1},
    };
    const cmdr table = {commands, 2, &cmdr_primitives};
    static const struct {
        const char *line;
        cmdr_failure_kind kind;
        int checked;
        size_t start, end;
        unsigned long at, column;
        const char *command, *usage;
    } cases[] = {
        {"text a | pair { upper }", CMDR_FAILURE_ARGUMENTS, 1, 9, 23, 1, 10, "pair", "pair VALUE BLOCK"},
        {"text a |\n  uper", CMDR_FAILURE_NAME, 1, 11, 15, 2, 3, "uper", ""},
        {"text a | {", CMDR_FAILURE_SYNTAX, 1, 9, 10, 1, 10, "", ""},
        {"text a | with {\n  equals b }", CMDR_FAILURE_MISMATCH, 0, 18, 26, 2, 3, "equals", "equals TEXT EXPECTED"},
        /* Positions in a line that a command evaluates are not in the outer one. */
        {"text uper | eval", CMDR_FAILURE_ERROR, 0, 12, 16, 1, 13, "eval", "eval"},
        /* A failure try recovered from is not the line's. */
        {"try { () fail a } b | sub 1", CMDR_FAILURE_ERROR, 0, 22, 27, 1, 23, "sub", "sub A B"},
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        cmdr_value value;
        char *error;
        cmdr_failure f;
        CHECK(cmdr_eval(&table, cases[i].line, &value, &error));
        CHECK(!cmdr_last_failure(&f));
        CHECK(f.kind == cases[i].kind && f.checked == cases[i].checked);
        CHECK(f.start == cases[i].start && f.end == cases[i].end);
        CHECK(f.line == cases[i].at && f.column == cases[i].column);
        CHECK(!strcmp(f.command, cases[i].command) && !strcmp(f.usage, cases[i].usage));
        CHECK(!f.path[0]);
        free(error);
        CHECK(!cmdr_eval(&table, "text a", &value, &error));
        CHECK(cmdr_last_failure(&f));
        cmdr_free(&value);
    }
}

static int session_eval(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv,
                        cmdr_value *result, char **error)
{
    (void)repl;
    (void)argc;
    return cmdr_session_eval(user, cmdr_text_of(&argv[0]), result, error);
}

/* line fails with a limit's message and kind, once, soon, and with its program reaped. */
static void over(cmdr_session *session, const char *line, const char *limit)
{
    cmdr_value value;
    char *error;
    cmdr_failure f;
    double start = seconds();
    CHECK(cmdr_session_eval(session, line, &value, &error) == 1);
    int named = error && !strncmp(error, limit, strlen(limit)) && !strstr(error + strlen(limit), "limit of");
    if (!named) fprintf(stderr, "%s: %s\n", line, error ? error : "no error");
    CHECK(named);
    CHECK(!cmdr_last_failure(&f) && f.kind == CMDR_FAILURE_LIMIT && f.line == 1);
    CHECK(seconds() - start < 5);
    CHECK(no_children());
    CHECK(!cmdr_interrupted());
    free(error);
    expect(session, "text ok", "ok\n"); /* The next line starts afresh. */
}

/* Under ASan the measured heap does not shrink when memory is freed. */
#if defined(__SANITIZE_ADDRESS__)
enum { HEAP_SHRINKS = 0 };
#elif defined(__has_feature)
#if __has_feature(address_sanitizer)
enum { HEAP_SHRINKS = 0 };
#else
enum { HEAP_SHRINKS = 1 };
#endif
#else
enum { HEAP_SHRINKS = 1 };
#endif

static void limits(void)
{
    cmdr_command commands[] = {{.name = "eval", .run = session_eval, .args = CMDR_ARGS(1, 1), .text = 1}};
    const cmdr table = {commands, 1, &cmdr_primitives};
    char *out_text = NULL;
    size_t out_size = 0;
    FILE *out = open_memstream(&out_text, &out_size);
    cmdr_session *session = cmdr_session_open(&table, 1, out);
    commands[0].user = session;
    const char *time = "time limit of 0.2 seconds reached: ";
    CHECK(!cmdr_session_limit(session, 0.2, 0));
    over(session, "run sleep 30", time);
    over(session, "list timeout 60 | run-with sleep 30", time);
    over(session, "list $(list $(list) sleep 30) $(list $(list) sleep 30) | run-all 1", time);
    over(session, "repeat 1000000 { () repeat 1000000 { () text a } }", time);
    over(session, "retry 9 every 60 { () fail a }", time);
    over(session, "try { () run sleep 30 } { (e) text $e }", time);
    /* One command that would write a terabyte. */
    over(session, "repeat 20 { () text a } | fold a { (s _) concat $s $s } | with { (m) replace $m a $m }", time);
    over(session, "text 'run sleep 30' | eval", time);
    over(session, "try { () text 'run sleep 30' | eval } caught", time);
    /* Each pipeline of a script has the whole limit. */
    const char *script = "run sleep 0.6\nrun sleep 0.6\ntext done\n";
    char *error;
    CHECK(!cmdr_session_limit(session, 1, 0));
    /* A program's own timeout, when shorter, is still a value. */
    expect(session, "list timeout 0.05 | run-with sleep 30 | nth 1", "timeout\n");
    CHECK(!cmdr_session_source(session, script, "s", &error) && !error);
    fflush(out);
    CHECK(strstr(out_text, "done\n"));
    CHECK(!cmdr_session_limit(session, 0, 0));
    expect(session, "run sh -c 'sleep 0.3; echo done'", "done\n");

    if (HEAP_SHRINKS && !cmdr_session_limit(session, 0, 10000000)) { /* 1 where the heap is not measured. */
        const char *memory = "memory limit of 10000000 bytes reached: ";
        cmdr_value ignored;
        CHECK(!cmdr_session_eval(session, "repeat 20 { () text a } | fold a { (s _) concat $s $s } | as mega", &ignored, &error));
        over(session, "repeat 50 { () text a } | fold a { (s _) concat $s $s } | length", memory);
        over(session, "try { () repeat 50 { () text a } | fold a { (s _) concat $s $s } } caught", memory);
        over(session, "repeat 1000000 { () text aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa } | count", memory);
        /* One command that would make a terabyte, as a line's last stage. */
        over(session, "replace $mega a $mega", memory);
        over(session, "text 'replace $mega a $mega' | eval", memory);
        over(session, "run sh -c 'yes | head -c 50000000'", memory);
        /* Memory in use counts, not all that was allocated: 500 MB here. */
        expect(session, "repeat 500 { () concat $mega b | length } | count", "500\n");
    } else {
        puts("test_api: memory limits not measured here");
    }
    cmdr_session_close(session);
    fclose(out);
    free(out_text);
}

int main(void)
{
    host_commands();
    definitions();
    block_defaults();
    scripts();
    script_args();
    argument_ranges();
    check_script();
    sandbox();
    out_of_memory();
    lists();
    threads();
    interrupts();
    interrupt_waits();
    scanning();
    joining();
    syntax_and_format();
    failures();
    limits();
    puts("test_api: ok");
    return 0;
}
