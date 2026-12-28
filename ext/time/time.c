#define _XOPEN_SOURCE 700 /* POSIX-2008 with XSI, for strptime. */
#include "cmdr.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define COMMAND(name) \
    static int name(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv, \
                    cmdr_value *result, char **error)

/* Longer output is more likely a runaway format than a date. */
#define FORMAT_LIMIT 65536

COMMAND(now_command)
{
    if (argc) return cmdr_error(error, "usage: time.now");
    char text[32];
    snprintf(text, sizeof(text), "%lld", (long long)time(NULL));
    *result = cmdr_text(text, strlen(text));
    return 0;
}

/* strftime in local time or UTC: [EPOCH] FORMAT, so a piped time comes first. */
static int format(int utc, const char *name, size_t argc, const cmdr_value *argv,
                  cmdr_value *result, char **error)
{
    if (argc < 1 || argc > 2) return cmdr_error(error, "usage: %s [EPOCH] FORMAT", name);
    time_t when = time(NULL);
    if (argc == 2) {
        double x;
        if (cmdr_number(cmdr_text_of(&argv[0]), &x, error)) return 1;
        if (x != floor(x))
            return cmdr_error(error, "%s: EPOCH must be an integer: %s", name, cmdr_text_of(&argv[0]));
        /* 2^62 fits time_t on every platform with 64-bit time. */
        if (fabs(x) > 4611686018427387904.0)
            return cmdr_error(error, "%s: EPOCH out of range: %s", name, cmdr_text_of(&argv[0]));
        when = (time_t)x;
    }
    struct tm parts;
    if (!utc) tzset(); /* localtime_r need not read TZ itself. */
    if (!(utc ? gmtime_r(&when, &parts) : localtime_r(&when, &parts)))
        return cmdr_error(error, "%s: EPOCH out of range: %lld", name, (long long)when);
    /* A leading byte makes a successful result nonempty, since strftime
     * returns 0 both for empty output and for a buffer too small. Leading, so
     * a trailing % or %E cannot consume it. */
    const char *spec = cmdr_text_of(&argv[argc - 1]);
    size_t n = strlen(spec);
    char *marked = cmdr_realloc(NULL, n + 2, 1);
    marked[0] = 'x';
    memcpy(marked + 1, spec, n + 1);
    char *text = NULL;
    size_t written = 0;
    for (size_t size = 64; size <= FORMAT_LIMIT && !written; size *= 2) {
        text = cmdr_realloc(text, size, 1);
        written = strftime(text, size, marked, &parts);
    }
    free(marked);
    if (!written) {
        free(text);
        return cmdr_error(error, "%s: output exceeds %d bytes", name, FORMAT_LIMIT);
    }
    memmove(text, text + 1, written); /* Drop the leading byte; keep the NUL. */
    *result = cmdr_text_owned(text);
    return 0;
}
COMMAND(local_command) { return format(0, "time.local", argc, argv, result, error); }
COMMAND(utc_command) { return format(1, "time.utc", argc, argv, result, error); }

/* Days from 1970-01-01 to a proleptic Gregorian date; month is 0 to 11. */
static long long days_from_civil(long long year, int month, int day)
{
    year -= month < 2; /* Years start in March, so a leap day ends one. */
    long long era = (year >= 0 ? year : year - 399) / 400, of_era = year - era * 400;
    long long of_year = (153 * ((month + 10) % 12) + 2) / 5 + day - 1;
    return era * 146097 + of_era * 365 + of_era / 4 - of_era / 100 + of_year - 719468;
}

/* strptime to epoch seconds: all of TEXT must match FORMAT. */
static int parse(int utc, const char *name, size_t argc, const cmdr_value *argv,
                 cmdr_value *result, char **error)
{
    if (argc != 2) return cmdr_error(error, "usage: %s TEXT FORMAT", name);
    const char *text = cmdr_text_of(&argv[0]), *spec = cmdr_text_of(&argv[1]);
    /* Platforms disagree on whether these move the result. */
    for (const char *p = spec; (p = strchr(p, '%')) && p[1]; p += 2)
        if (strchr("zZs", p[1])) return cmdr_error(error, "%s: FORMAT cannot use %%%c", name, p[1]);
    struct tm parts = {.tm_year = 70, .tm_mday = 1};
    const char *end = strptime(text, spec, &parts);
    if (!end || *end) return cmdr_error(error, "%s: %s does not match %s", name, text, spec);
    static const int lengths[] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    long long year = parts.tm_year + 1900LL;
    int leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    if (parts.tm_mday > lengths[parts.tm_mon] + (parts.tm_mon == 1 && leap))
        return cmdr_error(error, "%s: %s is not a date", name, text);
    long long epoch;
    if (utc) {
        epoch = days_from_civil(year, parts.tm_mon, parts.tm_mday) * 86400
            + parts.tm_hour * 3600LL + parts.tm_min * 60LL + parts.tm_sec;
    } else {
        parts.tm_isdst = -1;
        struct tm check;
        time_t when = mktime(&parts);
        /* -1 is also a valid time, so check that it reads back. */
        if (when == (time_t)-1 && (!localtime_r(&when, &check) || check.tm_min != parts.tm_min))
            return cmdr_error(error, "%s: %s is out of range", name, text);
        epoch = (long long)when;
    }
    char out[32];
    *result = cmdr_text(out, (size_t)snprintf(out, sizeof(out), "%lld", epoch));
    return 0;
}
COMMAND(parse_command) { return parse(0, "time.parse", argc, argv, result, error); }
COMMAND(parse_utc_command) { return parse(1, "time.parse-utc", argc, argv, result, error); }

static double monotonic(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)t.tv_sec + (double)t.tv_nsec / 1e9;
}

/* In slices, so an interrupt ends it, as retry's wait does. */
COMMAND(sleep_command)
{
    if (argc != 1) return cmdr_error(error, "usage: time.sleep SECONDS");
    double seconds;
    if (cmdr_number(cmdr_text_of(&argv[0]), &seconds, error)) return 1;
    if (seconds < 0) return cmdr_error(error, "time.sleep: SECONDS %s is below 0", cmdr_text_of(&argv[0]));
    double deadline = monotonic() + seconds, left;
    while (!cmdr_interrupted() && (left = deadline - monotonic()) > 0) {
        double d = left < 0.05 ? left : 0.05;
        nanosleep(&(struct timespec){(time_t)d, (long)((d - (double)(time_t)d) * 1e9)}, NULL);
    }
    if (cmdr_interrupted()) return cmdr_error(error, "time.sleep: interrupted");
    return 0;
}

#define TEXT(n, u, lo, hi, d, f) {.name = n, .usage = u, .args = CMDR_ARGS(lo, hi), .docstring = d, .run = f, .text = 1}
static const cmdr_command commands[] = {
    TEXT("now", "now", 0, 0, "Return the time in epoch seconds", now_command),
    TEXT("local", "local [EPOCH] FORMAT", 1, 2, "Format a time with strftime, in local time", local_command),
    TEXT("utc", "utc [EPOCH] FORMAT", 1, 2, "Format a time with strftime, in UTC", utc_command),
    TEXT("parse", "parse TEXT FORMAT", 2, 2, "Return the epoch seconds of a local time, read with strptime", parse_command),
    TEXT("parse-utc", "parse-utc TEXT FORMAT", 2, 2, "Return the epoch seconds of a UTC time, read with strptime", parse_utc_command),
    TEXT("sleep", "sleep SECONDS", 1, 1, "Wait SECONDS, a number; Ctrl-C ends the wait", sleep_command),
};
const cmdr cmdr_ext_time = {commands, sizeof(commands) / sizeof(commands[0]), NULL};
