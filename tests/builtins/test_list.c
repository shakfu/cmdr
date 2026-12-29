/* Messages, which test.cmdr cannot check. */
#define _POSIX_C_SOURCE 200809L
#include "cmdr.h"
#include "ext_check.h"

int main(void)
{
    const cmdr *table = &cmdr_primitives;
    expect_error(table, "list a | list.set-at 2 x", 1, "list.set-at: index 2 out of range for 1 items");
    expect_error(table, "list a | list.set-at 0 x", 1, "out of range");
    expect_error(table, "list a | list.index-of b", CMDR_MISMATCH, "list.index-of: b is not an item");
    expect_error(table, "list a b | list.sort-by { (x) equals $x a }", 1, "list.sort-by item 2: ");
    expect_error(table, "list a | list.sort-by { (x) list $x }", 1, "list.sort-by item 1: the key must be text");
    expect_error(table, "list a | list.sort-n-by { (x) $x }", 1, "invalid finite number: a");
    expect_error(table, "list a | list.sort-by { (x y) concat $x $y }", 1, "list.sort-by: ");
    expect_error(table, "list a | list.sort-by x", 1, "list.sort-by: expected a block { ... }");
    expect_error(table, "list a b | list.group-by { (x) $x } extra", 1, "list.group-by: ");
    expect_error(table, "list a b | list.accumulate { (_ x) equals $x c }", 1, "list.accumulate item 2: ");
    expect_error(table, "list a b | list.accumulate { (x) $x }", 1, "list.accumulate: ");
    expect_error(table, "list 1 | list.batched 0", 1, "list.batched: N must be at least 1");
    expect_error(table, "list 1 | list.batched x", 1, "");
    expect_error(table, "list 1 | list.enumerate -1", 1, "");
    expect_error(table, "list.zip", 1, "usage: list.zip LIST_OR_LINES [LIST_OR_LINES ...]");
    expect_error(table, "list.flatten { text x }", 1, "list.flatten: expected a list or lines");
    expect_error(table, "list.zip $(list a) { text x }", 1, "list.zip: expected a list or lines");
    expect_error(table, "list a | list.index-of $(list a)", 1, "usage: list.index-of LIST_OR_LINES TEXT");
    /* A key block that returns nothing. */
    expect_error(table, "list a | list.sort-by { (x) for $x { (_) text a } }", 1, "list.sort-by item 1: block returned no value");
    puts("test_list: ok");
    return 0;
}
