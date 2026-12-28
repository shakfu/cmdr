#include "cmdr.h"

#include <math.h>
#include <stdio.h>

#define COMMAND(name) \
    static int name(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv, \
                    cmdr_value *result, char **error)

/* A list longer than this is more likely a typo than a loop. */
#define SEQ_LIMIT 10000000

COMMAND(seq_command)
{
    if (argc < 2 || argc > 3) return cmdr_error(error, "usage: num.seq FIRST LAST [STEP]");
    double first, last, step = 1;
    if (cmdr_number(cmdr_text_of(&argv[0]), &first, error) || cmdr_number(cmdr_text_of(&argv[1]), &last, error)
        || (argc == 3 && cmdr_number(cmdr_text_of(&argv[2]), &step, error)))
        return 1;
    if (step == 0) return cmdr_error(error, "num.seq: STEP must be nonzero");
    /* The tolerance keeps LAST when rounding leaves it a hair past, as in 0 0.3 0.1. */
    double span = (last - first) / step;
    if (!isfinite(span)) return cmdr_error(error, "num.seq: too many items");
    double count = span < 0 ? 0 : floor(span + 1e-9) + 1;
    if (count > SEQ_LIMIT)
        return cmdr_error(error, "num.seq: %.0f items exceeds %d", count, SEQ_LIMIT);
    *result = cmdr_list();
    /* Multiply rather than add, so error does not accumulate. */
    for (size_t i = 0; i < (size_t)count; ++i)
        cmdr_push(result, cmdr_number_value(first + (double)i * step));
    return 0;
}

/* The remainder has B's sign, so num.mod -1 3 is 2. */
COMMAND(mod_command)
{
    if (argc != 2) return cmdr_error(error, "usage: num.mod A B");
    double a, b;
    if (cmdr_number(cmdr_text_of(&argv[0]), &a, error) || cmdr_number(cmdr_text_of(&argv[1]), &b, error)) return 1;
    if (b == 0) return cmdr_error(error, "num.mod: division by zero");
    double r = fmod(a, b);
    if (r != 0 && (r < 0) != (b < 0)) r += b;
    *result = cmdr_number_value(r);
    return 0;
}

static int unary(double (*f)(double), const char *name, size_t argc, const cmdr_value *argv,
                 cmdr_value *result, char **error)
{
    if (argc != 1) return cmdr_error(error, "usage: %s NUMBER", name);
    double x;
    if (cmdr_number(cmdr_text_of(&argv[0]), &x, error)) return 1;
    /* Adding 0 turns -0, as from num.ceil -0.5, into 0. */
    *result = cmdr_number_value(f(x) + 0.0);
    return 0;
}
COMMAND(floor_command) { return unary(floor, "num.floor", argc, argv, result, error); }
COMMAND(ceil_command) { return unary(ceil, "num.ceil", argc, argv, result, error); }
COMMAND(sqrt_command)
{
    double x;
    if (argc == 1 && cmdr_number(cmdr_text_of(&argv[0]), &x, error)) return 1;
    if (argc == 1 && x < 0) return cmdr_error(error, "num.sqrt: %s is below 0", cmdr_text_of(&argv[0]));
    return unary(sqrt, "num.sqrt", argc, argv, result, error);
}

COMMAND(pow_command)
{
    if (argc != 2) return cmdr_error(error, "usage: num.pow BASE EXPONENT");
    double a, b;
    if (cmdr_number(cmdr_text_of(&argv[0]), &a, error) || cmdr_number(cmdr_text_of(&argv[1]), &b, error)) return 1;
    double r = pow(a, b);
    if (!isfinite(r))
        return cmdr_error(error, "num.pow: %s to the power %s is not a finite number",
                          cmdr_text_of(&argv[0]), cmdr_text_of(&argv[1]));
    *result = cmdr_number_value(r + 0.0);
    return 0;
}

/* With DIGITS, printf rounds the double's exact value, as Python's round does. */
COMMAND(round_command)
{
    if (argc < 1 || argc > 2) return cmdr_error(error, "usage: num.round NUMBER [DIGITS]");
    if (argc == 1) return unary(round, "num.round", argc, argv, result, error);
    double x;
    size_t digits;
    if (cmdr_number(cmdr_text_of(&argv[0]), &x, error) || cmdr_natural(&argv[1], &digits, error)) return 1;
    if (digits > 300) digits = 300;
    char text[640]; /* 309 digits before the point, at most. */
    snprintf(text, sizeof(text), "%.*f", (int)digits, x);
    if (cmdr_number(text, &x, error)) return 1;
    *result = cmdr_number_value(x + 0.0);
    return 0;
}
COMMAND(abs_command) { return unary(fabs, "num.abs", argc, argv, result, error); }

#define TEXT(n, u, lo, hi, d, f) {.name = n, .usage = u, .args = CMDR_ARGS(lo, hi), .docstring = d, .run = f, .text = 1}
static const cmdr_command commands[] = {
    TEXT("seq", "seq FIRST LAST [STEP]", 2, 3, "List numbers from FIRST to LAST", seq_command),
    TEXT("mod", "mod A B", 2, 2, "Return A modulo B, with B's sign", mod_command),
    TEXT("floor", "floor NUMBER", 1, 1, "Round down", floor_command),
    TEXT("ceil", "ceil NUMBER", 1, 1, "Round up", ceil_command),
    TEXT("round", "round NUMBER [DIGITS]", 1, 2, "Round to an integer, halves away from zero, or to DIGITS decimals", round_command),
    TEXT("pow", "pow BASE EXPONENT", 2, 2, "Raise BASE to EXPONENT", pow_command),
    TEXT("sqrt", "sqrt NUMBER", 1, 1, "Return the square root", sqrt_command),
    TEXT("abs", "abs NUMBER", 1, 1, "Return the absolute value", abs_command),
};
const cmdr cmdr_ext_num = {commands, sizeof(commands) / sizeof(commands[0]), NULL};
