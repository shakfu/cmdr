/* Exact 64-bit integers. A result out of range is an error, never rounded. */
#include "cmdr.h"

#include <ctype.h>
#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define COMMAND(name) \
    static int name(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv, \
                    cmdr_value *result, char **error)

/* Parse all of text, an optional '-' and digits; base 16 allows 0x. */
static int integer(const char *text, int base, int64_t *out, char **error)
{
    const char *p = text + (*text == '-');
    if (base == 16 && p[0] == '0' && (p[1] == 'x' || p[1] == 'X')) p += 2;
    const char *digits = p;
    while (base == 16 ? isxdigit((unsigned char)*p) : isdigit((unsigned char)*p)) ++p;
    if (p == digits || *p) return cmdr_error(error, "invalid %sinteger: %s", base == 16 ? "hex " : "", text);
    errno = 0;
    long long n = strtoll(text, NULL, base);
    if (errno || n < INT64_MIN || n > INT64_MAX) return cmdr_error(error, "not a 64-bit integer: %s", text);
    *out = n;
    return 0;
}

static int print(int64_t n, cmdr_value *result)
{
    char text[24];
    *result = cmdr_text(text, (size_t)snprintf(text, sizeof(text), "%" PRId64, n));
    return 0;
}

/* user is the operation: + - * / % or a comparison, < > l (<=) g (>=). */
COMMAND(binary)
{
    static const struct { char op; const char *name; } names[] = {
        {'+', "add"}, {'-', "sub"}, {'*', "mul"}, {'/', "div"}, {'%', "mod"},
        {'<', "lt"}, {'>', "gt"}, {'l', "le"}, {'g', "ge"}};
    char op = *(const char *)user;
    size_t k = 0;
    while (names[k].op != op) ++k;
    const char *name = names[k].name;
    if (argc != 2) return cmdr_error(error, "usage: int.%s A B", name);
    const char *a_text = cmdr_text_of(&argv[0]), *b_text = cmdr_text_of(&argv[1]);
    int64_t a, b, r = 0;
    if (integer(a_text, 10, &a, error) || integer(b_text, 10, &b, error)) return 1;
    if (op == '<' || op == '>' || op == 'l' || op == 'g') {
        if (op == '<' ? a < b : op == '>' ? a > b : op == 'l' ? a <= b : a >= b) return print(a, result);
        cmdr_error(error, "int.%s: %s is not %s %s", name, a_text,
                   op == '<' ? "less than" : op == '>' ? "greater than" : op == 'l' ? "at most" : "at least", b_text);
        return CMDR_MISMATCH;
    }
    int overflow = 0;
    if (op == '+') overflow = __builtin_add_overflow(a, b, &r);
    else if (op == '-') overflow = __builtin_sub_overflow(a, b, &r);
    else if (op == '*') overflow = __builtin_mul_overflow(a, b, &r);
    else if (!b) return cmdr_error(error, "int.%s: division by zero", name);
    else if (b == -1) overflow = op == '/' && __builtin_sub_overflow((int64_t)0, a, &r);
    else { /* Round down, as Python's // and % do. */
        r = op == '/' ? a / b : a % b;
        if (a % b && (a % b < 0) != (b < 0)) r += op == '/' ? -1 : b;
    }
    return overflow ? cmdr_error(error, "int.%s: %s and %s exceed 64 bits", name, a_text, b_text)
                    : print(r, result);
}

COMMAND(hex_command)
{
    if (argc != 1) return cmdr_error(error, "usage: int.hex N");
    int64_t n;
    if (integer(cmdr_text_of(&argv[0]), 10, &n, error)) return 1;
    char text[24];
    uint64_t magnitude = n < 0 ? 0 - (uint64_t)n : (uint64_t)n;
    *result = cmdr_text(text, (size_t)snprintf(text, sizeof(text), "%s0x%" PRIx64, n < 0 ? "-" : "", magnitude));
    return 0;
}

COMMAND(from_hex_command)
{
    if (argc != 1) return cmdr_error(error, "usage: int.from-hex TEXT");
    int64_t n;
    return integer(cmdr_text_of(&argv[0]), 16, &n, error) || print(n, result);
}

#define BINARY(n, op, d) {.name = n, .usage = n " A B", .args = CMDR_ARGS(2, 2), .docstring = d, \
                          .run = binary, .user = (void *)op, .text = 1}
static const cmdr_command commands[] = {
    BINARY("add", "+", "Add"),
    BINARY("sub", "-", "Subtract B from A"),
    BINARY("mul", "*", "Multiply"),
    BINARY("div", "/", "Divide A by B, rounding down"),
    BINARY("mod", "%", "Return A modulo B, with B's sign"),
    BINARY("lt", "<", "Return A if less than B"),
    BINARY("gt", ">", "Return A if greater than B"),
    BINARY("le", "l", "Return A if at most B"),
    BINARY("ge", "g", "Return A if at least B"),
    {.name = "hex", .usage = "hex N", .args = CMDR_ARGS(1, 1), .docstring = "Return N in hex, such as 0xff",
     .run = hex_command, .text = 1},
    {.name = "from-hex", .usage = "from-hex TEXT", .args = CMDR_ARGS(1, 1),
     .docstring = "Return the integer hex TEXT gives; 0x is optional", .run = from_hex_command, .text = 1},
};
const cmdr cmdr_ext_int = {commands, sizeof(commands) / sizeof(commands[0]), NULL};
