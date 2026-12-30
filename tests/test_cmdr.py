"""Integration checks for value boundaries, effects, and error recovery."""
import json
import os
import re
import shutil
import signal
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(os.environ.get("CMDR_BIN", ROOT / "cmdr")).resolve()
CLASH = os.environ.get("CMDR_CLASH_BIN")
PROBE = os.environ.get("CMDR_PROBE_BIN")


def quote(text):
    return '"' + str(text).replace('\\', '\\\\').replace('"', '\\"') + '"'


class Commands(unittest.TestCase):
    def run_line(self, source, expected=None, error=None):
        result = subprocess.run(
            [str(BINARY), "-c", source], capture_output=True, text=True, timeout=20
        )
        self.assertEqual(bool(result.returncode), bool(error), result.stderr)
        if expected is not None:
            self.assertEqual(result.stdout, expected)
        if error:
            self.assertIn(error, result.stderr)
        return result

    def test_text_and_arithmetic(self):
        cases = [
            ('text "  Hello World  " | trim | lower | replace world C', 'hello C\n'),
            ('add 2 3 | mul 4 | sub 1 | div 2', '9.5\n'),
            # The fewest digits that read back as the same double.
            ('div 1 3', '0.3333333333333333\n'), ('add 0.1 0.2', '0.30000000000000004\n'),
            ('mul 1e300 10', '1e+301\n'), ('add +1 1e2', '101\n'),
            # Subnormal results read back; glibc sets ERANGE for them.
            ('div 1e-300 1e10 | add 0', '9.99999999999997e-311\n'),
            ('mul -1 0', '0\n'), ('mul -1 0 | equals 0', '0\n'),
            ('text "" | length', '0\n'),
            ('text "hello world" | take 5', 'hello\n'),
            ('text "hello world" | drop 6', 'world\n'),
            ('text "hello world" | drop 6 | take 3', 'wor\n'),
            ('take abc 99', 'abc\n'), ('drop abc 99', '\n'),
            ('take abc 0', '\n'), ('drop abc 0', 'abc\n'),
            ('text "a"b"c"', 'abc\n'),
            ('text a\\ b c', 'a b c\n'),
            ('text "a b" "c d" | length', '7\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)

    def test_large_pipeline_line(self):
        # One line with many tokens must stay fast and correct (regression:
        # the parser used to allocate line-sized buffers per token).
        source = 'text ' + ' '.join(['x'] * 20000) + ' | length'
        self.run_line(source, '39999\n')

    def test_lists(self):
        cases = [
            ('list "a\\nb" "c" | count', '2\n'),
            ('list "" "" | count', '2\n'),
            ('list | count', '0\n'),
            ('list "hello world" "a|b" "" | map upper | join ,', 'HELLO WORLD,A|B,\n'),
            ('split "pear,apple,pear,banana" , | sort | uniq | join ", "', 'apple, banana, pear\n'),
            ('split "a,,b," , | join :', 'a::b:\n'),
            ('split "a\\nb,c" , | count', '2\n'),
            ('split "" , | count', '0\n'),
            ('split , , | count', '2\n'),
            ('list "a\\nb" "a\\nc" "d" | filter a | count', '2\n'),
            ('list a b c | head 2 | tail 1 | join :', 'b\n'),
            ('list a b c | head 0 | count', '0\n'),
            ('list a b c | tail 0 | count', '0\n'),
            ('list a b c | tail 99 | count', '3\n'),
            ('list a b c | head 99 | count', '3\n'),
            ('list a a b a | uniq | join ,', 'a,b,a\n'),
            ('list a b | filter z | count', '0\n'),
            ('list a b | filter "" | count', '2\n'),
            ('list | map upper | count', '0\n'),
            ('list a b | map list | count', '2\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)

    def test_legacy_lines(self):
        cases = [
            ('text "b\\na\\na\\n" | sort | uniq | upper', 'A\nB\n'),
            # Text in gives text out; lists stay lists.
            ('text "b\\na" | sort | length', '4\n'),
            ('text "a\\nb\\n" | filter b | head 1 | tail 1 | length', '2\n'),
            ('list b a | sort | count', '2\n'),
            ('text "a\\n\\nb\\n" | count', '3\n'),
            ('text "\\n" | count', '1\n'),
            ('text "" | count', '0\n'),
            ('text "a\\nb" | count', '2\n'),
            ('text "a\\nb" | map upper | join ,', 'A,B\n'),
            ('text "a\\n\\nb\\n" | lines | map length | join ,', '1,0,1\n'),
            ('text "" | lines | count', '0\n'),
            ('list "a\\nb" c | lines | count', '2\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)
        self.run_line('list b a | sort | length', error='expects text')

    def test_paths(self):
        cases = [
            ('path-basename /a/b.txt', 'b.txt\n'), ('path-dirname /a/b.txt', '/a\n'),
            ('path-basename /a/b/', 'b\n'), ('path-dirname /a/b/', '/a\n'),
            ('path-basename /', '/\n'), ('path-dirname /', '/\n'),
            ('path-basename ////', '/\n'), ('path-dirname ////', '/\n'),
            ('path-basename ""', '.\n'), ('path-dirname ""', '.\n'),
            ('path-dirname name', '.\n'), ('path-dirname a//b', 'a\n'),
            ('list /a/b /c/d | map path-basename | join ,', 'b,d\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)

    def test_files_and_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            contents = {'a.log': 'one\ntwo\n', 'b.log': 'three', 'c\nd.log': 'four\nfive'}
            for name, text in contents.items():
                (directory / name).write_text(text)
            (directory / 'subdir').mkdir()
            (directory / '.hidden').write_text('hidden')
            (directory / 'broken').symlink_to(directory / 'missing')
            self.run_line(f'files {quote(directory)} | count', '4\n')
            self.run_line(f'files {quote(directory)} | filter .log | map read | count', '3\n')
            self.run_line(f'files {quote(directory)} | filter .log | map read | map length | join ,', '8,5,9\n')
            self.run_line(f'files {quote(directory)} | filter .log | map path-basename | map length | join ,', '5,5,7\n')
            self.run_line(f'files {quote(directory / "subdir")} | count', '0\n')
            self.run_line(f'files {quote(directory / "missing")}', error='files ')
            self.run_line(f'files {quote(directory / "a.log")}', error='Not a directory')

    def test_effects_preserve_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'output'
            q = quote(path)
            self.run_line(f'text one | write {q} | upper', 'ONE\n')
            self.assertEqual(path.read_text(), 'one')
            self.run_line(f'text two | append {q} | length', '3\n')
            self.assertEqual(path.read_text(), 'onetwo')
            self.run_line(f'list "a\\nb" c | write {q} | count', '2\n')
            self.assertEqual(path.read_text(), 'a\nb\nc\n')
            self.run_line(f'list x y | write {q} | map upper | join ,', 'X,Y\n')
            self.assertEqual(path.read_text(), 'x\ny\n')
            self.run_line(f'list a b | map append {q} | count', '2\n')
            self.assertEqual(path.read_text(), 'x\ny\nab')
            self.run_line(f'text "" | write {q}', '\n')
            self.assertEqual(path.read_bytes(), b'')
            self.run_line(f'text x | append {quote(path / "bad")}', error='append ')

    def test_recovery(self):
        cases = [
            ("try { () div 1 0 } fallback | upper", 'FALLBACK\n'),
            ("try { () text success } fallback", 'success\n'),
            ("text hello | try { upper } fallback", 'HELLO\n'),
            ("text x | try { equals y } no", 'no\n'),
            ("list a b | try { map upper } fallback | join ,", 'A,B\n'),
            ("list hello world | each { try { upper } fallback } | join ,", 'HELLO,WORLD\n'),
            ("try { () list a } '' | count", '1\n'),
            # A fallback block is a handler: it receives the error message.
            ("text x | try { equals y } { upper }", 'EQUALS: X DIFFERS FROM Y\n'),
            ("try { () read /nonexistent } { (e) concat 'caught: ' $e }", 'caught: read /nonexistent: No such file or directory\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)
        # Syntax, names, and arity are checked, not recovered.
        errors = [
            ("try { () unknown } x", 'unknown command: unknown'),
            ("try { () text x | } y", "expected a command after '|'"),
            ("try { text x } ok", 'try: block takes 1 argument, got 0'),
            # Naming the item as the fallback stops it being piped; arity
            # reports the missing input instead of returning the fallback.
            ("list 1 x | each { (n) try { add 1 } $n }", 'cmdr: try: block takes 1 argument, got 0'),
            ("list a | each { try { unknown } x }", 'unknown command: unknown'),
            ("text x | try upper y", 'try: expected a block'),
        ]
        for source, error in errors:
            with self.subTest(source=source):
                self.run_line(source, error=error)
        self.run_line("list 1 x 3 | each { (n) try $n { add 1 } $n } | join ,", '2,x,4\n')
        with tempfile.TemporaryDirectory() as tmp:
            # A failed stage stops the pipeline before later effects.
            path = Path(tmp) / 'must-not-exist'
            self.run_line(f"run false | write {quote(path)}", error='status 1')
            self.assertFalse(path.exists())
            # Block errors are found before the first stage runs.
            self.run_line(f"text x | write {quote(path)} | each {{ (s) text $t }}", error="'$t'")
            self.assertFalse(path.exists())
            existing = Path(tmp) / 'exists'
            existing.write_text('a\nb')
            missing = Path(tmp) / 'missing'
            self.run_line(f'list {quote(existing)} {quote(missing)} | each {{ try {{ read }} "" }} '
                          '| map length | join ,', '3,0\n')

    def test_failures(self):
        cases = [
            ('take abc -1', 'nonnegative integer'),
            ('drop abc 1.5', 'nonnegative integer'),
            ('take abc ""', 'nonnegative integer'),
            ('take abc 9999999999999999999999999', 'nonnegative integer'),
            ('list a b | upper', 'use map or join'),
            ('upper { lower }', "command 'upper' expects text, got a block"),
            ('list | map missing', 'unknown command'),
            ('list a b | map add 1', 'map item 1 (add): invalid finite number: a'),
            ('list a | map list | join ,', 'join: expected text, got a list'),
            ('list a | with { (l) list $l | sort }', 'sort: expected text, got a list'),
            ('run false', 'status 1'),
            ('split x ""', 'nonempty'),
            ('div 1 0', 'division by zero'),
            ('add 0x10 1', 'invalid finite number: 0x10'),
            ('add -0X1 1', 'invalid finite number: -0X1'),
            ('add " 1" 2', 'invalid finite number:  1'),
            ('add inf 1', 'invalid finite number: inf'),
            ('text x |', 'expected a command'),
            ('text x | | upper', 'expected a command before'),
            ('text "a', 'unclosed quote'),
            ("text a\\", 'unfinished escape'),
            ('import json; help json', "usage: import NAME [as ALIAS]; ';' does not end a command: put each on its own line"),
            ('upper a; upper b', "usage: upper TEXT; ';' does not end a command"),
        ]
        for source, error in cases:
            with self.subTest(source=source):
                self.run_line(source, error=error)
        for source in ['map', 'files a b', 'path-basename', 'path-dirname', 'take a', 'drop a',
                       'append a', 'write a', 'try', 'try a', 'text a | try a b c']:
            with self.subTest(source=source):
                self.run_line(source, error='usage:')

    def test_references(self):
        cases = [
            ("text x | try { (s) text pre $s } no", 'pre x\n'),
            ("text x | try { (s) text $s $s } no", 'x x\n'),
            ("list a b | each { (s) text [ $s ] } | join ,", '[ a ],[ b ]\n'),
            ("list a | each { (item-2 x_y) text $item-2 $x_y } b", 'a b\n'),
            ("text a$1 \\$1 '$1' \"$2\" _", 'a$1 $1 $1 $2 _\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)
        errors = [
            ('text $x', "invalid reference '$x': no enclosing block declares it"),
            ('text $1', "invalid reference '$1'"),
            ('text $_', "invalid reference '$_'"),
            ('text $1x', "invalid reference '$1x'"),
            ('text $', "invalid reference '$'"),
            ('text $a.', "invalid reference '$a.'"),
            ('text $a..b', "invalid reference '$a..b'"),
            # A name is visible only inside the block that declares it.
            ('list a | each { (s) text $s } | text $s', "invalid reference '$s'"),
            ('list a | each { (s) $s x }', 'command name cannot be a reference'),
            ('{ upper } x', 'command name cannot be a block'),
            ('list a | each { (1x) upper }', 'invalid parameter list'),
            ('list a | each { (s }', 'invalid parameter list'),
        ]
        for source, error in errors:
            with self.subTest(source=source):
                self.run_line(source, error=error)

    def test_combinators_and_predicates(self):
        cases = [
            ("list a bb '' | keep { nonempty } | join ,", 'a,bb\n'),
            ("list a bb c | keep { contains b } | join ,", 'bb\n'),
            ("list a b | keep { not { equals a } } | join ,", 'b\n'),
            ("list a b c | keep { (s v) not $s { equals $v } } b | join ,", 'a,c\n'),
            ("list a b c | keep { (s v) equals $s $v } b | join ,", 'b\n'),
            ("list | keep { nonempty } | count", '0\n'),
            # keep preserves the input representation, like filter.
            ('text "x\\ny\\n" | keep { equals y }', 'y\n'),
            ('text "x\\ny\\n" | keep { equals y } | length', '2\n'),
            ("list 'a b' c | each { (s p) text $p $s } pre | join ,", 'pre a b,pre c\n'),
            ("list a b | each { (s) upper $s | text [ $s ] } | join ,", 'A [ a ],B [ b ]\n'),
            ("list a b | each { (s) list $s } | count", '2\n'),
            ("list a b | each { try { equals a } no } | join ,", 'a,no\n'),
            ("text '' | not { nonempty } | length", '0\n'),
            ("text abc | contains b | upper", 'ABC\n'),
            ("text '   ' | trim | try { nonempty | upper } none", 'none\n'),
            ("text ' hi ' | trim | try { nonempty | upper } none", 'HI\n'),
            # Inner blocks see enclosing names; an inner name shadows.
            ("list a,b c | each { (r) split $r , | each { (f) text $f in $r } | join ';' } | join ' '",
             'a in a,b;b in a,b c in c\n'),
            ("list a | each { (x y) split $y , | each { (x) text $x $y } | join + | text $x } b,c",
             'b b,c+c b,c a\n'),
            ("list { upper } { (a) lower $a } | count", '2\n'),
            # Declared parameters appear only where named, so a block can
            # start from something other than its input.
            ("text ERROR | try { (w) text 'an ERROR' | contains $w | count } no", '1\n'),
            ("list a | each { (s) $s | text $s }", 'a a\n'),
            ("text '{' \"}\" \\{", '{ } {\n'),
            ("list a | each { text \"a }\" '{' }", 'a a } {\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)
        errors = [
            # Invalid bodies fail instead of acting as false (or true for not).
            ('list a | keep { nonemtpy }', 'unknown command: nonemtpy'),
            ('list | keep { bogus }', 'unknown command: bogus'),
            ("list a | keep { (s v) equals $s $v }", 'keep: block takes 2 arguments, got 1'),
            ("list a | each { (s) upper }",
             'parameter $s is never used; use it, or write _ in its place to ignore that argument'),
            # An unused parameter would never receive its argument.
            ("text a | try { (s) upper } no", 'parameter $s is never used'),
            ("list a | each { (s) each { (t) text $s } }", 'parameter $t is never used'),
            ("list a | keep { equals b } b", 'keep: block takes 1 argument, got 2'),
            ('list a | keep nonempty', 'keep: expected a block'),
            ('text a | not { bogus }', 'unknown command: bogus'),
            # Errors below the top-level body are errors too, not false.
            ("list a | keep { not equals a }", 'cmdr: not: expected a block'),
            ("list a | keep { read }", 'keep item 1: read a'),
            ("text a | not { try { bogus } x }", 'unknown command: bogus'),
            ("list a | each { text a | }", "expected a command after '|'"),
            ('text x | not { nonempty }', "not: x satisfies { nonempty }"),
            ("list a b | each { equals a }", 'each item 2: equals'),
            ("list a | each { text a", "unclosed '{'"),
            ("text {a}b", "expected a space after '}'"),
            ("text { upper }", "expects text"),
            ("list a | each " + "{ " * 200 + "}" * 200, 'blocks and sub-pipelines nested too deeply'),
            ('text "" | nonempty', 'nonempty: empty text'),
            ('list | nonempty', 'nonempty: empty list'),
            ('text a | equals b', "equals: a differs from b"),
            # Descriptions quote text that is not one word, and stay short.
            ("text 'a b' | equals ''", "equals: 'a b' differs from ''"),
            ('text "x\\ny" | equals ' + 'z' * 40, "differs from " + 'z' * 32 + "..."),
            ('text "x\\ny" | equals x', r"equals: 'x\ny' differs from x"),
            ('list a b c d e f g | not { nonempty }', 'not: [a, b, c, d, e, ... 7 items] satisfies'),
            # A cut keeps the final newline in view.
            (f"text \"{'a' * 40}\\n\" | matches 'a$'", f"matches: '{'a' * 32}...\\n' does not match"),
            (f"text {'a' * 40} | matches b", f"matches: {'a' * 32}... does not match"),
            ('text acd | contains b', "contains: b not found in acd"),
            ('list a | equals a', "command 'equals' expects text"),
        ]
        for source, error in errors:
            with self.subTest(source=source):
                self.run_line(source, error=error)

    def test_double_quote_escapes(self):
        # Known escapes are decoded; an unknown one keeps its backslash, as in Python.
        for source, expected in [(r'text "a\nb\tc"', 'a\nb\tc'), (r'text "\\ \" \$x"', '\\ " $x'),
                                 (r'text "\.py$ \1 \d \| \{ \'"', r'\.py$ \1 \d \| \{ ' + "\\'"),
                                 (r'text "\\.\\n"', r'\.\n'), (r"text '\.\n\\'", r'\.\n\\'),
                                 (r'text a\.b\|c\n', 'a.b|cn'), (r'text ' + r'"\é"', r'\é'),
                                 ('text "' + r'\.' * 40 + '"', r'\.' * 40),  # The buffer grows by two.
                                 (r'list src/q/py a.py | keep { matches "\.py$" } | join ,', 'a.py'),
                                 (r'text a.b | with { (x) concat "\." $x }', r'\.a.b')]:
            with self.subTest(source=source):
                self.run_line(source, expected + '\n')
        self.assertEqual(self.run_input('import re\nre.replace ab "(a)(b)" "\\2\\1"\n').stdout, 'ba\n')

    def test_separator_hint(self):
        # Only a failed line with a word after a plain "x;" gets it.
        for source in ["upper a 'b;' c", 'upper a b;', r'upper a \; b', 'upper a b; | upper']:
            with self.subTest(source=source):
                self.assertNotIn("';' does not", self.run_input(source + '\n').stderr)
        self.run_line('text a; b', 'a; b\n')

    def test_sub_pipeline(self):
        # $(PIPELINE) is an argument: PIPELINE's result, computed before the
        # stage's command, left to right, with no input.
        cases = [
            ("text $(text a | upper) and $(text b)", 'A and b\n'),
            ("text a | text $(text b) $(text c)", 'a b c\n'),
            ("list $(list a b) c | count", '2\n'),               # A list stays one argument.
            ("text $(text (a))", '(a)\n'),                       # Parentheses balance.
            ("text $(text $(upper x) y)", 'X y\n'),              # Nesting.
            ("text $(text 'a)b')", 'a)b\n'),                    # Quotes hide ')'.
            ("text '$(x)' \\$(x)", '$(x) $(x)\n'),             # Quoting is literal.
            # It sees the enclosing block's parameters, and blocks in it capture them.
            ("list a b | each { (x) text $(upper $x) } | join ,", 'A,B\n'),
            ("text a | with { (s) text $(list x | each { (y) text $y $s } | join '') }", 'x a\n'),
            # A mismatch inside it keeps its status, so keep treats it as false.
            ("list a b | keep { (x) text $(equals $x a) } | join ,", 'a\n'),
            # Arithmetic over two computed values.
            ("add $(list a b c | count) $(list d e | count)", '5\n'),
            # A sub-pipeline may span lines, broken next to '|' or its brackets.
            ("text $(\n  text a\n  | upper\n) b\ntext c", 'A b\nc\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)
        errors = [
            ("$(text a)", 'command name cannot be a sub-pipeline; write the pipeline itself'),
            ("text $()", 'empty sub-pipeline $()'),
            ("text $(\n  # x\n)", 'empty sub-pipeline $()'),
            ("text $(text a", "unclosed '$('"),
            ("text $(text a)b", "expected a space after ')'"),
            ("text $(bogus) x", 'unknown command: bogus'),       # Checked with its line.
            ("text $(read /nonexistent) x", 'read /nonexistent'),
            ("import fs\ntext $(import num) x", '$(import num) returned no value'),
            ("list a | each { (x) text $(text $y) }", "invalid reference '$y'"),
        ]
        for source, error in errors:
            with self.subTest(source=source):
                self.run_line(source, error=error)
        # Inside a def, and with bindings: $name means what it does beside it.
        result = self.run_input("text a.wav | as a\n"
                                "def shout { (x) text $(upper $x) $a }\n"
                                "shout b\n")
        self.assertEqual(result.stdout, 'B a.wav\n', result.stderr)
        # An earlier effect has run when a later sub-pipeline fails, as with stages.
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'log'
            self.run_line(f"text $(text x | write {quote(str(log))}) $(read /nonexistent)",
                          error='read /nonexistent')
            self.assertEqual(log.read_text(), 'x')
            # A comment-only one is a compile error, so the write before it never runs.
            self.run_line(f"text $(text y | write {quote(str(log))}) $(\n  # x\n)",
                          error='empty sub-pipeline $()')
            self.assertEqual(log.read_text(), 'x')

    def test_concat_format_try_retry(self):
        cases = [
            # concat: text adds itself, a list its items.
            ("concat a b c", 'abc\n'),
            ("list a b | concat", 'ab\n'),
            ("concat '### ' x $(list y z)", '### xyz\n'),
            ("concat | length", '0\n'),
            ('text "a\\nb\\n" | concat | length', '4\n'),
            # format: {} in order, {N} by position from 0, {{ and }} are braces.
            ("format '{} has {} lines.' notes.txt 3", 'notes.txt has 3 lines.\n'),
            ("format '{0} and {0}, {1}' a b", 'a and a, b\n'),
            ("format 'braces: {{x}}'", 'braces: {x}\n'),
            ("text '{} + {}' | format 1 2", '1 + 2\n'),          # A piped template.
            ("format plain", 'plain\n'),
            # try's handler block receives the error message.
            ("text a | try { equals b } { (e) text got $e }", 'got equals: a differs from b\n'),
            ("try { () text ok } { (e) text $e }", 'ok\n'),
            # retry: the first success; with every, no wait before it.
            ("retry 3 every 5 { () text ok }", 'ok\n'),
            ("retry 2 { (a b) text $a $b } p q", 'p q\n'),
            ("list a b | keep { (x) retry 2 { () equals $x a } } | join ,", 'a\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)
        errors = [
            ("concat a $(list x | each { (y) list $y })", 'concat: argument 2 holds a list'),
            ("concat { upper }", 'concat: argument 1 is a block'),
            ("try { () read /x } { (a b) text $a $b }", 'try: block takes 2 arguments, got 1'),
            ("format '{}' a b", 'format: argument 1 is unused'),
            ("format '{} {}' a", 'format: field 1 has no argument; 1 given'),
            ("format '{} {0}' a", 'format: cannot mix {} and {N}'),
            ("format 'a } b'", "format: a single '}' in the template; write }} for a brace"),
            ("format 'a { b'", "format: '{' without '}' in the template; write {{ for a brace"),
            ("format '{x}' a", "format: invalid field '{x}'; use {} or {N}"),
            ("format '{}' $(list a b)", 'format: argument 0 is a list; join it first'),
            ("format", 'usage: format TEMPLATE'),
            ("try { () read /x } { (e) bogus }", 'unknown command: bogus'),
            ("try { () read /x } { (e) add $e 1 }", 'invalid finite number: read /x'),
            ("retry 3 { () equals a b }", 'retry: 3 attempts failed: equals: a differs from b'),
            ("retry 0 { () text x }", 'retry: N 0 is not 1 to 10000000'),
            ("retry 2 every -1 { () text x }", 'retry: SECONDS -1 is below 0'),
            ("retry 2 every x { () text x }", 'invalid finite number: x'),
            ("retry 2 every 1", 'usage: retry N [every SECONDS] BLOCK'),
        ]
        for source, error in errors:
            with self.subTest(source=source):
                self.run_line(source, error=error)
        # every waits between attempts: two waits for three attempts.
        start = time.monotonic()
        self.run_line("retry 3 every 0.2 { () equals a b }", error='3 attempts failed')
        self.assertGreaterEqual(time.monotonic() - start, 0.4)
        # An interrupt ends the wait, and cmdr exits by SIGINT.
        proc = subprocess.Popen([str(BINARY), '-c', 'retry 100 every 10 { () equals a b }'],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(0.5)
        start = time.monotonic()
        proc.send_signal(signal.SIGINT)
        out, err = proc.communicate(timeout=5)
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(proc.returncode, -signal.SIGINT, err)
        self.assertIn('interrupted', err)
        # A mismatch keeps its status, so not treats a failed retry as false.
        self.run_line("text z | not { (x) retry 2 { () equals $x a } }", 'z\n')

    def test_if(self):
        # if [VALUE] COND THEN [elif COND THEN ...] [else ELSE]: the THEN of
        # the first COND that holds, else ELSE, each with VALUE.
        cases = [
            ("text a | if { equals a } { (x) text yes $x } else { (x) text no $x }", 'yes a\n'),
            ("text b | if { equals a } { (x) text yes $x } else { (x) text no $x }", 'no b\n'),
            ("text b | if { equals a } { (_) text A } elif { equals b } { (_) text B } else { (_) text C }", 'B\n'),
            ("text c | if { equals a } { (_) text A } elif { equals b } { (_) text B } else { (_) text C }", 'C\n'),
            ("if { () equals a a } { () text yes }", 'yes\n'),
            # Only the chosen branch runs: the other would fail.
            ("text 5 | if { gt 3 } { (n) mul $n 2 } else { (_) read /nonexistent }", '10\n'),
            # Without else, the last mismatch is the result, so keep drops the item.
            ("list a.wav b.txt | keep { if { ends-with .wav } { (f) $f } } | join ,", 'a.wav\n'),
            # Keywords count only after a THEN, so a value may be the word else.
            ("text else | if { equals else } { (x) text got $x }", 'got else\n'),
            # A block may be the value.
            ("if { upper } { (b) $b } { (_) text matched }", 'matched\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)
        errors = [
            ("text z | if { equals a } { (_) text A } elif { equals b } { (_) text B }", 'equals: z differs from b'),
            # An error in COND is not a mismatch, unlike try.
            ("text a | if { add 1 } { (_) text x } else { (_) text y }", 'invalid finite number: a'),
            # Every branch is checked before COND runs.
            ("text a | if { equals b } { (_) bogus } else { (_) text ok }", 'unknown command: bogus'),
            ("text a | if { equals b } { (_ y) text $y } else { (_) text ok }", 'if: block takes 2 arguments, got 1'),
            ("text a | if { equals a } { (_) text A } els { (_) text B }", 'if: expected elif or else, got els'),
            ("text a | if { equals a } { (_) text A } else { (_) text B } else { (_) text C }", 'if: else must come last'),
            ("text a | if { equals a } { (_) text A } elif { equals b }", 'if: expected a block for THEN'),
            ("text a | if { equals a }", 'if: expected a block for THEN'),
            ("if", 'usage: if [VALUE] COND THEN'),
        ]
        for source, error in errors:
            with self.subTest(source=source):
                self.run_line(source, error=error)
        # A mismatch keeps its status, so not and keep treat it as false.
        self.run_line("text z | not { if { equals a } { (_) text A } }", 'z\n')

    def test_ignored_parameter(self):
        # _ takes an argument the block ignores: exempt from the unused check,
        # never referenced, and repeatable.
        cases = [
            ("list a b | each { (_) text x } | join ,", 'x,x\n'),
            ("list 1 2 3 | fold 0 { (acc _) add $acc 1 }", '3\n'),
            ("text a | with { (_ y) text $y } b", 'b\n'),
            ("text a | with { (_ _ z) text $z } b c", 'c\n'),
            ("list a b | keep { (_) equals 1 1 } | join ,", 'a,b\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)
        errors = [
            ("list a | each { (_) text $_ }", "invalid reference '$_': nothing is bound to _"),
            ("list a | each { (_=1) text x }", 'parameter _ cannot have a default'),
            ("list a | each { (x y=1 _) text $x }", 'parameter _ has no default but follows one that does'),
            ("list a | each { (_x) text x }", 'invalid parameter list'),
            # _ still counts toward the block's arity.
            ("text a | with { (_ y) text $y }", 'with: block takes 2 arguments, got 1'),
        ]
        for source, error in errors:
            with self.subTest(source=source):
                self.run_line(source, error=error)
        result = self.run_input("def second { (_ x) text $x }\nhelp second\nsecond a b\n")
        self.assertEqual(result.stdout, 'second _ X\ndef: (_ x) text $x\nb\n', result.stderr)

    def test_with_fold_or(self):
        cases = [
            # with binds a computed value, so it can be any argument.
            ("text foobar | with { (s) length bar | with { (n) drop $s $n } }", 'bar\n'),
            ("list a b | with { (l k) count $l | text $k } items", '2 items\n'),
            # A mismatch passes through with, so keep still treats it as false.
            ("list a b | keep { with { equals a } } | join ,", 'a\n'),
            ("list 1 2 3 | fold 0 { (a x) add $a $x }", '6\n'),
            ("list a b c | fold '' { (a x) list $x $a | join '' }", 'cba\n'),
            ("list 1 2 | fold 0 { (a x k) add $a $x $k } 10", '23\n'),
            ("list | fold init { (a x) text $a $x }", 'init\n'),
            # repeat calls a block N times with only its ARGs: no counter to use.
            ("repeat 3 { () text x } | join ,", 'x,x,x\n'),
            ("repeat 2 { (a b) text $a $b } p q | join ,", 'p q,p q\n'),
            ("repeat 0 { () text x } | count", '0\n'),
            ("repeat 2 { () list a b } | count", '2\n'),
            ("text 2 | repeat { () text y } | join ,", 'y,y\n'),
            ('text "1\\n2\\n" | fold 0 { (a x) add $a $x }', '3\n'),
            # or falls back only on a mismatch.
            ("text a | or { equals b } other", 'other\n'),
            ("text a | or { equals a } other", 'a\n'),
            ("or { () equals a b } other", 'other\n'),
            ("text a | check { equals a } 'not a'", 'a\n'),
            # check keeps the mismatch status, so keep still treats it as false.
            ("list a b | keep { check { equals a } 'not a' } | join ,", 'a\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)
        errors = [
            ("text a | with { (x y) text $x $y }", 'with: block takes 2 arguments, got 1'),
            ("text a | with upper", 'with: expected a block'),
            ("list 1 2 | fold 0 { (a) add $a 1 }", 'fold: block takes 1 argument, got 2'),
            ("repeat 2 { text x }", 'repeat: block takes 1 argument, got 0'),
            ("repeat 2 upper", 'repeat: expected a block'),
            ("repeat x { () text x }", 'invalid nonnegative integer: x'),
            ("repeat -1 { () text x }", 'invalid nonnegative integer: -1'),
            ("repeat 10000001 { () text x }", 'repeat: 10000001 exceeds 10000000'),
            ("repeat 2 { () add 1 x }", 'repeat call 1: invalid finite number: x'),
            ("repeat 3 { () equals a b }", 'repeat call 1: '),
            ("import random\nrepeat 2 { () random.seed 1 }", 'repeat call 1: block returned no value'),
            ("list 1 x | fold 0 { (a x) add $a $x }", 'fold item 2: invalid finite number: x'),
            ("list nonexistent | fold 0 { (a x) read $x | text $a }", 'fold item 1: read nonexistent'),
            # An error is not a mismatch, so or does not hide it.
            ("text a | or { add 1 } other", 'invalid finite number: a'),
            ("text a | or { bogus } other", 'unknown command: bogus'),
            ("or { equals a } other", 'or: block takes 1 argument, got 0'),
            # check replaces a mismatch message, not an error.
            ("text b | check { equals a } 'b is not a'", 'cmdr: b is not a\n'),
            ("text a | check { add 1 } 'never shown'", 'invalid finite number: a'),
            ("text a | check { equals a } { upper }", 'check: expected text, got a block'),
        ]
        for source, error in errors:
            with self.subTest(source=source):
                self.run_line(source, error=error)

        # A def's call still prefixes the message.
        result = self.run_input("def is-a { (s) text $s 'is not a' | with { (m) check $s { equals a } $m } }\n"
                                "text b | is-a\n")
        self.assertIn('is-a b: b is not a', result.stderr)

    def test_audit_primitives(self):
        cases = [
            # or calls a block FALLBACK with the mismatch message, as try does.
            ("text a | or { equals b } { (m) text got $m }", 'got equals: a differs from b\n'),
            ("text a | or { equals b } other", 'other\n'),
            ("list a b | nth 1", 'a\n'),
            ("list a b | nth 01", 'a\n'),
            ("or { () list a b | nth 0 } miss", 'miss\n'),
            ("or { () list a b | nth 3 } miss", 'miss\n'),
            ("list a b | nth -1", 'b\n'),
            ('text "a\\nb\\n" | nth -2', 'a\n'),
            ("or { () list a b | nth -3 } miss", 'miss\n'),
            ("or { () list a b | nth -0 } miss", 'miss\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)
        errors = [
            # An error skips the handler block.
            ("text a | or { add 1 } { (m) text got $m }", 'invalid finite number: a'),
            ("text a | or { equals b } { (m n) text $m $n }", 'or: block takes 2 arguments, got 1'),
            ("list a b | nth 1.0", 'invalid nonnegative integer: 1.0'),
            ("list a b | nth -x", 'invalid integer: -x'),
            ("replace abc '' x", 'replace: OLD is empty'),
            ("replace abc", 'usage: replace TEXT OLD NEW'),
        ]
        for source, error in errors:
            with self.subTest(source=source):
                result = self.run_line(source, error=error)
                self.assertNotIn('got', result.stdout)

    def test_matches_and_sort_n(self):
        cases = [
            ("text abc123 | matches '^[a-z]+[0-9]+$'", 'abc123\n'),
            ("list a1 b c2 | keep { matches '[0-9]' } | join ,", 'a1,c2\n'),
            ("list ab ba | keep { matches '\\<a' } | join ,", 'ab\n'),
            ("list 10 9 100 -1 2.5 | sort-n | join ,", '-1,2.5,9,10,100\n'),
            ('text "10\\n9\\n" | sort-n', '9\n10\n'),
            ("list | sort-n | count", '0\n'),
            ("list | sort | count", '0\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)
        self.run_line("text abc | matches '^[0-9]'", error="matches: abc does not match '^[0-9]'")
        self.run_line("text abc | not { matches '^[0-9]' }", 'abc\n')
        self.run_line("text abc | matches '('", error="matches: invalid regex '('")
        self.run_line("list 1 x | sort-n", error='invalid finite number: x')

        # The same on glibc and macOS: a bracket's backslash is literal,
        # and constructs only one of them reads are errors.
        for source, expected in [("text '\\' | matches '^[\\]$'", '\\\n'),
                                 ("text 'a\\t' | matches '^a[\\\\t]+$'", 'a\\t\n'),
                                 ("text a.b | matches 'a[\\.]b'", 'a.b\n'),
                                 ("text 'a}?' | matches 'a}?'", 'a}?\n'),
                                 ("text ']a' | matches '^[]?*+]a{1}$'", ']a\n'),
                                 ("text a+?1 | matches '[[:alpha:]]\\+\\?[0-9]{1,2}'", 'a+?1\n'),
                                 ("text 'aa b' | matches '(a)\\1\\sb\\b'", 'aa b\n')]:
            with self.subTest(source=source):
                self.run_line(source, expected)
        for regex, error in [('\\d', '\\d is not portable; use [0-9]'), ('[a]\\x61', '\\x is not portable'),
                             ('a\\n', '\\n is not portable; split the text with lines first'),
                             # A bracket has no escapes: [\\t] would match a t.
                             ('[ \\t]+$', '\\t in [...] is not an escape; write [:blank:] there, as [[:blank:]]'),
                             ('[^]\\d]', 'write 0-9 there, as [0-9]'), ('[[:alpha:]\\w]', 'write [:alnum:]_'),
                             ('[\\n]', 'write [:space:]'), ('[a\\q]', 'write \\\\ for a backslash'),
                             ('(?i)a', '(? is not portable'), ('a+?', '? after a repetition'),
                             ('a{1,2}?', '? after a repetition'), ('a**', '* after a repetition')]:
            for command in ['matches', 're.find', 're.replace']:
                with self.subTest(regex=regex, command=command):
                    extra = ' x' if command == 're.replace' else ''
                    self.run_line(f"import re\ntext a | {command} '{regex}'{extra}", error=error)

    def test_argument_counts_before_effects(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'out'
            for tail, error in [('upper a', 'usage: upper TEXT'), ('take', 'usage: take TEXT N'),
                                ('map take', 'usage: take TEXT N'), ('hz', 'hz takes no arguments'),
                                ('two', "command 'two' expects 2 arguments, got 1"),
                                ('each { take }', 'usage: take TEXT N'),
                                ('concat $(upper)', 'usage: upper TEXT'),
                                ('fs.size x', 'usage: fs.size PATH'),
                                ('size x', 'usage: size PATH')]:
                with self.subTest(tail=tail):
                    self.run_line('import fs\nfrom fs import size\ntext 1 | as hz\n'
                                  'def two { (a b) text $a $b }\n'
                                  f'text x | write {quote(path)} | {tail}', error=error)
                    self.assertFalse(path.exists())
        self.run_line('def f { (a) upper $a b }', error='usage: upper TEXT')
        one, two = 'block takes 1 argument, got 2', 'block takes 2 arguments, got 1'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'out'
            for tail, error in [
                ('each { (a b) concat $a $b }', f'each: {two}'), ('each { (a) $a } y', f'each: {one}'),
                ('keep { (a b) concat $a $b }', f'keep: {two}'), ('for { (a b) concat $a $b }', f'for: {two}'),
                ('not { (a b) equals $a $b }', f'not: {two}'), ('with { (a b) concat $a $b }', f'with: {two}'),
                ('fold 0 { (a) $a }', f'fold: {one}'), ('each upper', 'each: expected a block'),
                ('with { (_) repeat 3 { (a) $a } }', 'repeat: block takes 1 argument, got 0'),
                ('with { (_) retry 3 every 1 { (a) $a } }', 'retry: block takes 1 argument, got 0'),
                ('try { upper } { (a b) concat $a $b }', f'try: {two}'),
                ('if { equals a } { (a) $a } else { (a b) concat $a $b }', f'if: {two}'),
                ('with { (_) if { () text a } { (b) $b } }', 'if: block takes 1 argument, got 0'),
                ('map with { (a b) concat $a $b }', f'with: {two}'),
                ('concat $(list a | each { (a b) concat $a $b })', f'each: {two}'),
                ('every { (a b) concat $a $b }', f'every: {two}'),
                ('list.sort-by { (a b) concat $a $b }', f'list.sort-by: {two}'),
                ('list.accumulate { (a) $a }', f'list.accumulate: {one}'),
                ('dict.map { (a) $a }', f'dict.map: {one}'),
                ('fs.each-line { (a b) concat $a $b }', f'fs.each-line: {two}'),
                ('fs.fold-lines 0 { (a) $a }', f'fs.fold-lines: {one}'),
            ]:
                with self.subTest(tail=tail):
                    self.run_line('import fs\nfrom fs import each-line as every\n'
                                  f'text x | write {quote(path)} | {tail}', error=error)
                    self.assertFalse(path.exists())
        # A block that arrives as a value is checked when the command runs.
        self.run_line('def twice { (x b) with $x $b | with $b }\ntwice a { (p q) concat $p $q }', error=f'with: {two}')
        self.run_line('text a | if { equals a } $(text x)', error='if: expected a block for THEN')
        # A first value stage replaces the input, so the next stage is piped.
        self.run_line('text a | each { (x) $x | upper }', 'A\n')

    def test_fail_and_exit(self):
        self.run_line('fail "no target"', error='cmdr: no target\n')
        self.run_line('or { () fail boom } x', error='boom')
        self.run_line('try { () fail boom } { (e) text got $e }', 'got boom\n')
        for source, code, out in [('exit', 0, ''), ('text a\nexit 3\ntext b', 3, 'a\n'),
                                  ('try { () exit 4 } x', 4, ''), ('retry 3 { () exit 5 }', 5, ''),
                                  ('list 1 2 | each { (n) io.tee $n | exit 6 $(text) }', 1, ''),
                                  ('list 7 8 | each { (n) if $n { equals 7 } { exit } }', 7, '')]:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as directory:
                script = Path(directory) / 's.cmdr'
                script.write_text('import io\n' + source + '\n')
                for args, text in [([str(script)], None), (['-c', script.read_text()], None),
                                   ([], script.read_text())]:
                    result = self.run_input(text, *args)
                    self.assertEqual((result.returncode, result.stdout), (code, out))
                    self.assertEqual(bool(result.stderr), code == 1)
        self.run_line('exit 256', error='exit: STATUS 256 is above 255')
        self.run_line('exit -1', error='invalid nonnegative integer: -1')

    def test_let(self):
        cases = [
            ('list 3 4 | let xs | count $xs | let n | sum $xs | div $n', '3.5\n'),
            ('let 5 n | add $n $n', '10\n'),
            # let passes nothing on: the next stage has only its own arguments.
            ('let 10 a | add 2 3 | mul $a', '50\n'),
            ('text a | let x | list b | push $x | join ,', 'b,a\n'),
            ('text a | let x | $x | concat b', 'ab\n'),
            ('text a | with { let x | list | push $x | count }', '1\n'),
            ('let a x | map $(list b c) concat $x | join ,', 'ba,ca\n'),
            ('let a x | let b y | concat $x $y', 'ab\n'),
            ('def two { () text 2 }\nlet 1 x | two | add $x', '3\n'),
            ('let a x | as $x y\ny', 'a\n'),
            # Visible in nested blocks and $(...), which may hold a let too.
            ('list 1 2 | each { let n | mul $n 10 | let m | text $(text $n | let k | concat $k $k) $m } | join ,',
             '11 10,22 20\n'),
            ('text a | let x | with $x { (y) list $y | each { (z) concat $x $y $z } }', 'aaa\n'),
            # The latest let of a name wins, and hides a parameter.
            ('text a | with { (x) upper $x | let x | concat $x $x }', 'AA\n'),
            # A block that captured a let outlives it.
            ('def later { (v) $v | let kept | list $kept $kept | with { (l) each $l { (i) concat $i $kept } } }\nlater b', 'bb\nbb\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)
        with tempfile.TemporaryDirectory() as directory:
            out = quote(Path(directory) / 'out')
            for source, error in [
                (f'write a {out} | let x | upper', 'let: $x is never used'),
                (f'write a {out} | text b | let x',
                 'put | after it to go on, or write as in place of let to keep $x for later lines'),
                (f'write a {out} | text b | with {{ let x }}', 'put | after let and use $x in a later stage'),
                (f'write a {out} | text $(text b | let x)', 'put | after let and use $x in a later stage'),
                (f'write a {out} | text $x | let x', "invalid reference '$x'"),
                (f'write a {out} | concat $(text b | let x | concat $x) $x', "invalid reference '$x'"),
                (f'write a {out} | let $(text x)', 'let: NAME must be a plain name'),
                (f'write a {out} | let _ | upper', 'let: NAME must be a plain name'),
                (f'write a {out} | let', 'usage: let VALUE NAME'),
                # The next stage's count excludes let's value.
                (f'write a {out} | text b | let x | upper | concat $x', 'usage: upper'),
                (f'let b x | map $(write a {out}) uper $x', 'unknown command: uper'),
                (f'write a {out} | text b | let x | each {{ concat $x }}', 'usage: each'),
            ]:
                with self.subTest(source=source):
                    self.run_line(source, error=error)
                    self.assertFalse((Path(directory) / 'out').exists())
        # A def named let is an ordinary command.
        self.run_line('def let { (v n) text $n $v }\ntext a | let x | upper', 'X A\n')

    def test_shared_lists(self):
        # Copies share storage; a change to one never shows in another.
        self.run_line('list a | push b | as x\npush $x c | join ,\npush $x d | join ,\n$x | join ,',
                      'a,b,c\na,b,d\na,b\n')
        self.run_line('list c a b | as x\nsort $x | join ,\n$x | join ,\nkeep $x { not { equals a } } | join ,\n$x | join ,',
                      'a,b,c\nc,a,b\nc,b\nc,a,b\n')
        self.run_line('list a b | as x\nlist.set-at $x 1 z | join ,\nlist.zip $x $x | count\n$x | join ,',
                      'z,b\n2\na,b\n')
        self.run_line('list a | fold b { (acc _) list $acc $acc } | as y\nlist $y $y | push c | count\n$y | count', '3\n2\n')
        # Quadratic copying took minutes for this.
        self.run_line('import num\nnum.range 200000 | fold $(list) { (a x) push $a $x } | count', '200000\n')
        self.run_line('import num\nnum.range 2000 | fold a { (a _) list $a } | count', error='value is nested too deeply')

    def test_for(self):
        self.run_line('import io\nlist a b | for { (x s) io.print $(concat $x $s) } !\ntext end', 'a!\nb!\nend\n')
        self.run_line('list 1 x | for { add 1 }', error='for item 2: invalid finite number: x')
        self.run_line('list a | for { equals b }', error='for item 1: equals: a differs from b')
        self.run_line('list a | for { upper } | upper', error='received no pipeline value')

    def test_run_line(self):
        self.run_line('run-line echo a | concat b', 'ab\n')
        self.run_line('run-line printf a', 'a\n')
        self.run_line('run-line echo', '\n')
        for source, error in [('run-line printf "a\\nb"', 'expected one line of output, got 2'),
                              ('run-line true', 'expected one line of output, got 0'),
                              ('run-line false', 'run false: exited with status 1')]:
            with self.subTest(source=source):
                self.run_line(source, error=error)

    def test_run_with_env_and_files(self):
        with tempfile.TemporaryDirectory() as directory:
            source, copy = Path(directory) / 'in', Path(directory) / 'copy'
            source.write_bytes(bytes(range(256)) * 40)
            self.run_line(f'list stdin-file {quote(source)} out {quote(copy)} capture 0 | run-with sh -c "cat; echo e >&2"'
                          ' | each { trim } | join ,', '0,,e\n')
            self.assertEqual(copy.read_bytes(), source.read_bytes())
            self.run_line('list stdin-file /no/such | run-with cat', error='run-with: /no/such: No such file')
        result = subprocess.run([str(BINARY), '-c', 'dict FOO new BAR "a b=c" | as e\n'
                                 "list env $e | run-with sh -c 'echo $FOO,$BAR,$KEEP' | nth 2\n"
                                 "list $(list $(list env $e) sh -c 'echo $FOO') | run-all 1 | first | nth 2\n"
                                 "run sh -c 'echo $FOO'"], capture_output=True, text=True, timeout=20,
                                env={**os.environ, 'FOO': 'old', 'KEEP': 'kept'})
        self.assertEqual(result.stdout, 'new,a b=c,kept\nnew\nold\n', result.stderr)
        for options, error in [('env x', 'env must be a dict'), ('env $(dict A=B c)', "env: invalid name 'A=B'"),
                               ('env $(dict A $(list))', 'env: A is not text'), ('capture 0', 'capture 0 needs out'),
                               ('stdin a stdin-file b', 'exclude each other'), ('capture 2 out f', 'capture must be 0 or 1')]:
            with self.subTest(options=options):
                self.run_line(f'list {options} | run-with true', error=error)

    def test_trace(self):
        result = self.run_input('', '--trace', '-c', 'list a b | keep { equals b } | first | upper')
        self.assertEqual((result.returncode, result.stdout), (0, 'B\n'))
        lines = result.stderr.splitlines()
        self.assertEqual(lines[:7], ['+ list a b', '= [a, b]', '+ keep [a, b] { equals b }', '  + equals a b',
                                     '  = mismatch', '  + equals b b', '  = b'])
        self.assertEqual(lines[-2:], ['+ upper b', '= B'])
        result = self.run_input('', '--trace', '-c', 'text a | add 1')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, '+ text a\n= a\n+ add a 1\n= error\ncmdr: invalid finite number: a\n')
        self.assertEqual(self.run_input('', '--trace', '--check', 'x').returncode, 2)

    def test_run_live(self):
        self.assertEqual(self.run_input('hey\n', '-c', 'text a\nrun-live cat\ntext b').stdout,
                         'a\nhey\nb\n')
        self.run_line('list a b | each { (x) run-live echo $x | $x } | count', 'a\nb\n2\n')
        self.run_line('run-live sh -c "exit 7"', error='run-live sh: exited with status 7')
        self.run_line('run-live no-such-program', error='run-live no-such-program: No such file')
        self.run_line('run-live echo a | upper',
                      error="command 'upper' received no pipeline value")

    def test_run_with_live(self):
        # The program has cmdr's stdin, stdout, and stderr; only its status returns.
        result = self.run_input('hey\n', '-c', "text a\nlist live 1 | run-with sh -c 'cat; echo e >&2; exit 3' | join '|'")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, 'a\nhey\n3||\n', 'e\n'))
        self.run_line("list live 1 | run-with sh -c 'kill -9 $$' | first", '137\n')
        self.run_line('list live 1 timeout 0.2 | run-with sleep 5 | first', 'timeout\n')
        self.run_line("list live 1 dir / env $(dict A b) group 0 | run-with sh -c 'pwd; echo $A' | first", '/\nb\n0\n')
        self.run_line('list live 0 | run-with echo a | nth 2', 'a\n')
        self.run_line('list live 1 | run-with no-such-program', error='No such file')
        for option in ['stdin a', 'stdin-file /dev/null', 'out f', 'err f', 'group 1']:
            with self.subTest(option=option):
                self.run_line(f'list {option} live 1 | run-with true',
                              error=f'run-with: live and {option.split()[0]} exclude each other')
        self.run_line('list live 2 | run-with true', error='run-with: live must be 0 or 1')
        self.run_line('list $(list $(list live 1) true) | run-all 1', error='run-all: unknown option live')
        self.run_line('list live 1 | spawn true', error='spawn: unknown option live')

    def test_check(self):
        def check(source, **files):
            with tempfile.TemporaryDirectory() as directory:
                for name, text in {'main': source, **files}.items():
                    (Path(directory) / f'{name}.cmdr').write_text(text)
                result = subprocess.run([str(BINARY), '--check', 'main.cmdr'], cwd=directory,
                                        capture_output=True, text=True, timeout=20)
                self.assertEqual(result.stdout, '')
                self.assertEqual(sorted(p.name for p in Path(directory).iterdir()),
                                 sorted(f'{n}.cmdr' for n in ['main', *files]))
                return result.returncode, result.stderr
        ok = [
            'text a | write out\nrun touch ran\nexit 3\n',
            'let 1 x | as $x y\ntext $y\n',
            'read missing | as x "doc"\nas 1 y\nlist $x $y | count\n',
            'def f { (a b=1) text $a $b } $(read missing)\nf x\n',
            'import fs as g\nfrom re import split as cut\nfiles | map g.size\ncut a b\n',
        ]
        for source in ok:
            with self.subTest(source=source):
                self.assertEqual(check(source), (0, ''))
        self.assertEqual(check('import lib\nload more.cmdr a\nlib.f x\nh\n$z\n',
                               lib='text a | write out\ndef f { (x) $x }\n',
                               more='run touch ran\ndef h { () text h }\nh | as z\n'), (0, ''))
        for source, error in [
            ('text a | write out\n\ntext b | uper\n', 'main.cmdr:3: unknown command: uper'),
            ('def f { (a) $a }\nf\n', "main.cmdr:2: command 'f' expects 1 argument, got 0"),
            ('import fs\nfs.nope x\n', 'main.cmdr:2: unknown command: fs.nope'),
            ('script-dir | path-join x.cmdr | load\n', 'main.cmdr:1: load: cannot check a computed argument'),
            ('import absent\n', 'main.cmdr:1: import absent: not found'),
        ]:
            with self.subTest(source=source):
                code, stderr = check(source)
                self.assertEqual(code, 1)
                self.assertIn(error, stderr)
        code, stderr = check('import lib\n', lib='text a\nuper b\n')
        self.assertIn('lib.cmdr:2: unknown command: uper', stderr)
        self.assertEqual(self.run_input('', '--check').returncode, 2)
        self.assertEqual(self.run_input('', '--check', 'no-such-file').returncode, 1)

    def test_errors_json(self):
        with tempfile.TemporaryDirectory() as directory:
            files = {'lib': 'text a\n\nuper b\n', 'bad': 'text ok | as x\nimport lib\n', 'nul': 'text a\n\0\n',
                     'run': 'def f { (a) upper $a | equals X }\nlist a |\n  # note\n\n  each { (x)\n    f $x\n  }\n'}
            for name, text in files.items():
                (Path(directory) / f'{name}.cmdr').write_text(text)

            def errors(*args, stdin='', code=1):
                result = subprocess.run([str(BINARY), '--errors', 'json', *args], cwd=directory, input=stdin,
                                        capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, code, result.stderr)
                return [json.loads(line) for line in result.stderr.splitlines()]

            def place(e):
                return e.get('file', '').split('/')[-1], e.get('line'), e.get('column'), e.get('end_line'), e.get('end_column')

            for line, kind, phase, start, end, command, usage in [
                ('text a | uper b', 'name', 'check', 10, 14, 'uper', None),
                ('map a uper', 'name', 'check', 7, 11, 'uper', None),
                ('text a | with { text $y }', 'name', 'check', 22, 24, None, None),
                ('text a | with { (y) text b }', 'name', 'check', 18, 19, None, None),
                ('text a | let y', 'name', 'check', 14, 15, None, None),
                ('text a | take', 'arguments', 'check', 10, 14, 'take', 'take TEXT N'),
                ('text $(text a | take)', 'arguments', 'check', 17, 21, 'take', 'take TEXT N'),
                ('text a | each { (a b) concat $a $b }', 'arguments', 'check', 10, 37, 'each',
                 'each LIST_OR_LINES BLOCK [ARG ...]'),
                ('text "a', 'syntax', 'check', 6, 8, None, None),
                ('text a |', 'syntax', 'check', 8, 9, None, None),
                ('with a { (b=) $b }', 'syntax', 'check', 11, 13, None, None),
                ('list 1 a | each { (x) sub 3 $x }', 'error', 'run', 23, 31, 'sub', 'sub A B'),
                ('text a | equals b', 'mismatch', 'run', 10, 18, 'equals', 'equals TEXT EXPECTED'),
                ('try { () fail a } { (e) fail $e }', 'error', 'run', 25, 32, 'fail', 'fail MESSAGE'),
            ]:
                with self.subTest(line=line):
                    [e] = errors('-c', 'text ok\n' + line)
                    self.assertEqual((e['kind'], e['phase'], place(e)), (kind, phase, ('', 2, start, 2, end)))
                    self.assertEqual((e.get('command'), e.get('usage')), (command, usage))
                    self.assertTrue(e['message'])
            # The call is reported, not the def's body, at its line past a comment.
            [e] = errors('run.cmdr')
            self.assertEqual((e['message'], place(e), e['command']),
                             ('each item 1: f: equals: A differs from X', ('run.cmdr', 6, 5, 6, 9), 'f'))
            # An imported script's error is placed in that script.
            for args, phase in [(['bad.cmdr'], 'run'), (['--check', 'bad.cmdr'], 'check')]:
                [e] = errors(*args)
                self.assertEqual((e['kind'], e['phase'], place(e)), ('name', phase, ('lib.cmdr', 3, 1, 3, 5)))
            [e] = errors('nul.cmdr')
            self.assertEqual((e['kind'], e['message'], place(e)), ('error', 'NUL byte', ('nul.cmdr', 2, None, None, None)))
            [e] = errors('absent.cmdr')
            self.assertEqual((e['kind'], place(e)), ('error', ('absent.cmdr', None, None, None, None)))
            self.assertEqual([(e['message'], e['line']) for e in errors(stdin='fail a\n\nfail "\\"\t"\n')],
                             [('a', 1), ('"\t', 3)])
            [e] = errors('-c', 'run printf "\\\\377" | fail')
            self.assertEqual(e['message'], '\ufffd')
            self.assertEqual(errors('-c', 'text a', code=0), [])
        self.assertEqual(self.run_input('', '--errors', 'xml').returncode, 2)

    def test_limit_time(self):
        def run(*args, stdin=''):
            start = time.monotonic()
            result = subprocess.run([str(BINARY), '--limit-time', *args], input=stdin,
                                    capture_output=True, text=True, timeout=20)
            self.assertLess(time.monotonic() - start, 10)
            return result
        message = 'time limit of 0.3 seconds reached: run sleep: interrupted'
        result = run('0.3', '-c', "text a\ntry { () run sleep 30 } caught\ntext b")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, 'a\n', f'cmdr: {message}\n'))
        # Piped stdin continues, and each pipeline has the whole limit.
        result = run('1.5', stdin='run sleep 30\nrun sleep 0.9\nrun sleep 0.9\ntext b\n')
        self.assertEqual((result.returncode, result.stdout.strip(), result.stderr),
                         (1, 'b', f'cmdr: {message}\n'.replace('0.3', '1.5')))
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 's.cmdr'
            script.write_text('text a\nrun sleep 30\ntext b\n')
            result = run('0.3', '--errors', 'json', str(script))
            e = json.loads(result.stderr)
            self.assertEqual((result.returncode, result.stdout, e['kind'], e['phase'], e['line'], e['message']),
                             (1, 'a\n', 'limit', 'run', 2, message))
        self.assertEqual(run('5', '-c', 'text a').stdout, 'a\n')
        for args in [['0', '-c', 'text a'], ['-1', '-c', 'text a'], ['x', '-c', 'text a'], ['nan', '-c', 'text a'],
                     ['1', '--limit-time', '1', '-c', 'text a'], ['1', '--check', 'x.cmdr'], []]:
            with self.subTest(args=args):
                self.assertEqual(run(*args).returncode, 2)

    def test_check_repository(self):
        scripts = [p for d in ['ext', 'examples/agent'] for p in sorted((ROOT / d).glob('**/*.cmdr'))
                   if p.parent.parent.name != 'ext']
        self.assertGreater(len(scripts), 20)
        result = subprocess.run([str(BINARY), '--check', *map(str, scripts)], capture_output=True,
                                text=True, timeout=60, env={**os.environ, 'CMDR_PATH': str(ROOT / 'examples/agent')})
        self.assertEqual((result.returncode, result.stderr), (0, ''))

    def run_input(self, source, *args):
        return subprocess.run([str(BINARY), *args], input=source,
                              capture_output=True, text=True, timeout=20)

    def test_definitions(self):
        result = self.run_input(
            "def clean-or { (s fallback) trim $s | try { nonempty | upper } $fallback }\n"
            "def wrap { (x d) text $d $x $d }\n"
            "clean-or '  hi  ' none\n"
            "text '   ' | clean-or none\n"
            "list a b | map wrap - | join ,\n"
            "help | filter def: | count\n"
            # Redefinition shadows prelude commands and earlier definitions.
            "def wrap { (x) text [ $x ] }\n"
            "wrap x\n"
            "def upper { lower }\n"
            "text ABC | upper\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'HI\nnone\n- a -,- b -\n2\n[ x ]\nabc\n')
        errors = [
            ('def', 'usage: def NAME BLOCK'),
            ('def x upper', 'usage: def NAME BLOCK'),
            ("def 'a b' { upper }", "def: invalid name 'a b'"),
            ("def 'a|b' { upper }", "def: invalid name 'a|b'"),
            ("def '$x' { upper }", "def: invalid name '$x'"),
            ("def '{x' { upper }", "def: invalid name '{x'"),
            ('def def { upper }', 'def: cannot redefine def'),
            ('def x { bogus }', 'unknown command: bogus'),
            ("def x {}", 'def x: empty block'),
            ("def x { upper | }", "expected a command after '|'"),
            # Names are bound only by top-level lines, so a call cannot leave one behind.
            ("list a | each { (s) def $s { upper } }", 'def cannot run inside a block'),
            ("def mk { (x) text $x | as inner }", 'as cannot run inside a block'),
        ]
        for source, error in errors:
            with self.subTest(source=source):
                self.run_line(source, error=error)
        # Arity is checked at call time.
        for source, error in [
            ("def w { (a b) text $a $b }\nw a\n", "command 'w' expects 2 arguments, got 1"),
            ("def shout { upper }\nshout\n", "command 'shout' expects 1 argument, got 0"),
        ]:
            result = self.run_input(source)
            self.assertEqual(result.returncode, 1)
            self.assertIn(error, result.stderr)

    def test_lexical_definitions(self):
        result = self.run_input(
            # Naming itself calls the shadowed command, so a def can wrap it.
            "def upper { upper | text ! }\n"
            "text a | upper\n"
            # Bodies keep the commands they were defined with.
            "def shout { upper }\n"
            "def upper { lower }\n"
            "text a | shout\n"
            "text A | upper\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'A !\nA !\na\n')
        # Errors from a body name the command, giving a call chain.
        result = self.run_input("def inner { equals x }\ndef outer { trim | inner }\ntext y | outer\n")
        self.assertIn("outer y: inner: equals: y differs from x", result.stderr)
        # Only a mismatch names the call's arguments, and only on the line
        # itself: an error keeps the plain chain.
        result = self.run_input("def num { (s) add $s 1 }\nnum x\n"
                                "def inner { equals x }\nlist y | each { inner }\n")
        self.assertIn("num: invalid finite number: x", result.stderr)
        self.assertIn("each item 1: inner: equals: y differs from x", result.stderr)
        # A block keeps the names it captured after its def returns.
        result = self.run_input(
            "def adder { (n) list { (x) add $x $n } | first }\n"
            "def call { (b x) try $x $b none }\n"
            "adder 10 | call 5\n"
            "def without { (xs v) keep $xs { not { equals $v } } }\n"
            "list a b c | without b | join ,\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '15\na,c\n')
        # A block passed into a def resolves names where it was written.
        result = self.run_input(
            "def apply { (b) list x | each $b | join , }\n"
            "def later { upper }\n"
            "apply { later }\n"
            "def upper { text shadowed }\n"
            "apply { upper }\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'X\nx shadowed\n')

    def test_script_files(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'script.cmdr'
            script.write_text(
                "#!/usr/bin/env cmdr\n"
                "# Helpers\n"
                "def shout { (s) upper $s | text $s ! }\n"
                "shout hi\n"
                "bogus\n"
                "text unreachable\n")
            result = subprocess.run([str(BINARY), str(script)], capture_output=True,
                                    text=True, timeout=20)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, 'HI hi !\n')
            self.assertIn(f'{script}:5: unknown command: bogus', result.stderr)
            missing = subprocess.run([str(BINARY), str(Path(directory) / 'missing')],
                                     capture_output=True, text=True, timeout=20)
            self.assertEqual(missing.returncode, 1)
            self.assertIn('missing', missing.stderr)
        for option in ['--help', '-h']:
            shown = subprocess.run([str(BINARY), option], capture_output=True, text=True, timeout=20)
            self.assertEqual((shown.returncode, shown.stderr), (0, ''))
            self.assertIn('usage: cmdr', shown.stdout)
            self.assertIn('cmdr -c help lists', shown.stdout)
        usage = subprocess.run([str(BINARY), '-x'], capture_output=True, text=True, timeout=20)
        self.assertEqual(usage.returncode, 2)
        self.assertIn('usage: cmdr [--user] [--trace] [--errors json] [--limit-time SECONDS]\n'
                      '            [-c PIPELINE | FILE [ARG ...]]\n', usage.stderr)
        usage = subprocess.run([str(BINARY), '-c', 'text x', 'extra'], capture_output=True,
                               text=True, timeout=20)
        self.assertEqual(usage.returncode, 2)

    def test_prelude(self):
        cases = [
            ('path-join a b', 'a/b\n'), ('path-join a/ b', 'a/b\n'),
            ('path-join "" b', 'b\n'), ('path-join a /b', '/b\n'),
            ('path-join a ""', 'a/\n'), ('path-join / b', '/b\n'),
            ('path-join a b | path-join c', 'a/b/c\n'),
            ('path-split a/b/c | join " "', 'a/b c\n'), ('path-split /c | join " "', '/ c\n'),
            ('path-split c | join " "', '. c\n'), ('path-split a/b/ | join " "', 'a b\n'),
            ('list a.b.c d.e dir/x.tar.gz .a.b a. | map path-ext | join ,', 'c,e,gz,b,\n'),
            # No extension mismatches, as path-has-ext filters, so or gives a default.
            ('list Makefile .bashrc a.b/c | each { (p) or { () path-ext $p } - } | join ,', '-,-,-\n'),
            ('list a.txt Makefile .gitignore | path-has-ext | join ,', 'a.txt\n'),
            ('list a b | last', 'b\n'),
            ('text "a\\nb\\n" | last', 'b\n'),
            ('help | filter "Return the last item" | count', '1\n'),
            ('list a b c | first', 'a\n'),
            ('list a b c | nth 2', 'b\n'),
            # Items that are lists come back whole.
            ('list $(list a b) $(list c d) | first | join ,', 'a,b\n'),
            ('list $(list a b) $(list c d) | last | join ,', 'c,d\n'),
            ('list $(list a b) $(list c d) e | nth 2 | join ,', 'c,d\n'),
            ('text "x\\ny\\n" | nth 2', 'y\n'),
            ('text "x\\ny" | nth 2', 'y\n'),
            ('text "x\\n\\nz" | nth 2 | length', '0\n'),
            # Out of range mismatches, so or and not see it.
            ('or { () list a | nth 2 } miss', 'miss\n'),
            ('or { () list a | nth 0 } miss', 'miss\n'),
            ('or { () text "" | nth 1 } miss', 'miss\n'),
            ('text "x\\ny\\n" | first', 'x\n'),
            ("list '' b | first | length", '0\n'),
            ('list a b c | init | join ,', 'a,b\n'),
            ('list a b c | rest | join ,', 'b,c\n'),
            ('list a b | concat', 'ab\n'),
            ('list a b | unwords', 'a b\n'),
            ('list b a b | distinct | join ,', 'a,b\n'),
            ('list ab bc | reject c | join ,', 'ab\n'),
            ('list a b | without a | join ,', 'b\n'),
            ("list a ' ' '' b | compact | join ,", 'a,b\n'),
            ('list a b | prefix x- | suffix .c | join ,', 'x-a.c,x-b.c\n'),
            ('list "" a | keep { empty } | count', '1\n'),
            ('list 1 2 3 | any { gt 2 } | count', '3\n'),
            ('list 1 2 3 | all { gt 0 } | count', '3\n'),
            ('list | all { gt 0 } | count', '0\n'),
            ('list 1 2 3.5 | sum', '6.5\n'),
            ('list | sum', '0\n'),
            ('list 2 3 4 | product', '24\n'),
            ('list 3 10 2 | max', '10\n'),
            ('list 3 10 2 | min', '2\n'),
            ('list 1 2 | mean', '1.5\n'),
            ('list 1 5 11 | keep { between 2 10 } | join ,', '5\n'),
            ('text "a  b\tc\\nd" | words | join ,', 'a,b,c,d\n'),
            ('text foobar | starts-with foo', 'foobar\n'),
            ('text foo | starts-with ""', 'foo\n'),
            ('text foobar | ends-with bar', 'foobar\n'),
            ('text foobar | ends-with ""', 'foobar\n'),
            ('list a.c b.h | keep { ends-with .c } | join ,', 'a.c\n'),
            ('text foobar | strip-prefix foo', 'bar\n'),
            ('text foobar | strip-suffix bar', 'foo\n'),
            ('list dir/a.tar.gz .gitignore Makefile a. | map path-stem | join ,',
             'a.tar,.gitignore,Makefile,a\n'),
            ('text hi | sh-in "tr a-z A-Z"', 'HI\n'),
            ('sh "echo hi"', 'hi\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)
        errors = [
            ('list a b c | nth 4', 'nth: 4 is out of range for 3 items'),
            ('list a b c | nth 0', 'nth: 0 is out of range for 3 items'),
            ('text "a\\nb\\n" | nth 3', 'nth: 3 is out of range for 2 items'),
            ('list a b c | nth 1.5', 'invalid nonnegative integer: 1.5'),
            ('list a | nth x', 'invalid nonnegative integer: x'),
            ('list | init', 'init []: nonempty: empty list'),
            ('list | first', 'first []: nonempty: empty list'),
            ('list | last', 'last []: nonempty: empty list'),
            ('path-ext Makefile', 'path-ext Makefile: no extension'),
            ('text "" | last', "last '': nonempty: empty text"),
            ('list 1 2 | any { gt 5 }', 'any [1, 2] { gt 5 }: nonempty: empty list'),
            ('list 1 2 | all { gt 1 }', 'all [1, 2] { gt 1 }: empty: not: [1] satisfies { nonempty }'),
            ('list | max', 'max []: nonempty: empty list'),
            ('list 3 x | max', 'max: fold item 2: invalid finite number: x'),
            ('text fo | starts-with foo', "starts-with fo foo: equals: fo differs from foo"),
            ('text ar | ends-with bar', 'ends-with ar bar: ge: 2 is not at least 3'),
            ('text foo | strip-prefix bar', 'strip-prefix foo bar: starts-with: equals: foo differs from bar'),
        ]
        for source, error in errors:
            with self.subTest(source=source):
                self.run_line(source, error=error)
        with tempfile.TemporaryDirectory() as directory:
            a, b = Path(directory) / 'a', Path(directory) / 'b'
            a.write_text('one\ntwo\n')
            b.write_text('three\n')
            self.run_line(f'list {quote(a)} {quote(b)} | cat | count', '3\n')
            self.run_line(f"grep {quote(a)} '^t'", 'two\n')
        # Prelude defs are lexical: a later def does not change them.
        result = self.run_input("def tail { lower }\nlist a b | last\n")
        self.assertEqual((result.returncode, result.stdout), (0, 'b\n'), result.stderr)

    def test_definition_help(self):
        result = self.run_input(
            "def exts { (dir) files $dir | count } 'Count files in DIR'\n"
            "def pair { (a b) text $a $b }\n"
            "def none { () text x }\n"
            "def shout { upper }\n"
            "help\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r'(?m)^exts DIR +Count files in DIR$')
        self.assertRegex(result.stdout, r'(?m)^pair A B +def: \(a b\) text \$a \$b$')
        self.assertRegex(result.stdout, r'(?m)^none +def: \(\) text x$')
        self.assertRegex(result.stdout, r'(?m)^shout VALUE +def: upper$')
        # Tables first, then definitions oldest first: the prelude, then the
        # session. A shadowed command is listed once, at its definition.
        result = self.run_input("def zz { upper }\ndef upper { lower }\nhelp | lines | each { (row) split $row ' ' | head 1 | join '' }\n")
        names = result.stdout.split()
        self.assertEqual(names[:9], ['help', 'def', 'script-file', 'script-dir', 'script-args',
                                     'as', 'import', 'from', 'load'])
        self.assertEqual(names.count('upper'), 1)
        self.assertLess(names.index('run-in'), names.index('first'))
        self.assertEqual(names[names.index('first'):names.index('first') + 2], ['first', 'last'])
        self.assertEqual(names[names.index('sh-in'):names.index('sh-in') + 3], ['sh-in', 'zz', 'upper'])
        self.run_line('def f { upper } { lower }', error='usage: def NAME BLOCK [DOC]')
        self.run_line('def f { upper } a b', error='usage: def NAME BLOCK [DOC]')

    @unittest.skipUnless(PROBE, 'CMDR_PROBE_BIN is not set')
    def test_extensions(self):
        # tests/ext/probe: module probe re-exports _probe's C command and adds
        # a definition. Nothing is visible before import.
        def run(*args, env=None):
            return subprocess.run([PROBE, *args], capture_output=True, text=True,
                                  timeout=20, env=env)
        result = run('-c', 'import probe\nprobe.twice\nhelp probe.probe')
        self.assertEqual((result.returncode, result.stdout),
                         (0, 'probed probed\nprobe.probe\nReturn probed\n'), result.stderr)
        result = run('-c', 'probe')
        self.assertIn('unknown command: probe', result.stderr)
        # A built-in module has no file: script-dir fails in it, even when a
        # script imports it, rather than return the script's directory.
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 's.cmdr'
            script.write_text('import probe\nprobe.where\n')
            result = run(str(script))
            self.assertEqual(result.returncode, 1)
            self.assertIn('probe.where: script-dir: not in a script file', result.stderr)
        result = run('-c', 'help')
        self.assertNotRegex(result.stdout, r'(?m)^probe')
        # Extension modules use only primitives, so --user's prelude does not matter.
        with tempfile.TemporaryDirectory() as home:
            prelude = Path(home) / '.cmdr' / 'prelude.cmdr'
            prelude.parent.mkdir()
            prelude.write_text('')
            result = run('--user', '-c', 'import probe\nprobe.twice', env={**os.environ, 'HOME': home})
            self.assertEqual((result.returncode, result.stdout), (0, 'probed probed\n'), result.stderr)

    def test_modules_without_prelude(self):
        # A module runs at its first import, after the prelude, which --user may
        # replace. So ext/ modules may use only primitives and other modules.
        modules = sorted(path.stem for path in ROOT.glob('ext/*/*.cmdr'))
        self.assertGreater(len(modules), 0)
        with tempfile.TemporaryDirectory() as home:
            prelude = Path(home) / '.cmdr' / 'prelude.cmdr'
            prelude.parent.mkdir()
            prelude.write_text('')
            for module in modules:
                with self.subTest(module=module):
                    result = subprocess.run([str(BINARY), '--user', '-c', f'import {module}'],
                                            capture_output=True, text=True, timeout=20,
                                            env={**os.environ, 'HOME': home})
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_fs_lines_stdin(self):
        # PATH - reads stdin, which ext tests/ cannot feed.
        def run(line, data):
            return subprocess.run([str(BINARY), '-c', 'import fs\n' + line], input=data,
                                  capture_output=True, text=True, timeout=20)
        result = run('fs.each-line - { (l) length $l } | join ,', 'a\nbb\n\nccc')
        self.assertEqual((result.returncode, result.stdout), (0, '1,2,0,3\n'), result.stderr)
        result = run('fs.fold-lines - 0 { (n _) add $n 1 }', 'a\nb\n')
        self.assertEqual((result.returncode, result.stdout), (0, '2\n'), result.stderr)
        result = run('fs.each-line - { (l) $l } | count', '')
        self.assertEqual((result.returncode, result.stdout), (0, '0\n'), result.stderr)
        # ./- is a file named -.
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / '-').write_text('file\n')
            result = subprocess.run([str(BINARY), '-c', 'import fs\nfs.each-line ./- { (l) $l }'],
                                    input='stdin\n', capture_output=True, text=True, timeout=20,
                                    cwd=directory)
            self.assertEqual((result.returncode, result.stdout), (0, 'file\n'), result.stderr)
        # A script read from stdin shares it: the lines after the pipeline are its input.
        result = subprocess.run([str(BINARY)], input='import fs\nfs.each-line - { (l) upper $l } | join ,\nx\ny\n',
                                capture_output=True, text=True, timeout=20)
        self.assertEqual((result.returncode, result.stdout), (0, 'X,Y\n'), result.stderr)
        # SIGINT ends a read that blocks on an open pipe. The echoed line shows
        # the handler is installed; the signal may still come before the next read.
        process = subprocess.Popen([str(BINARY), '-c', 'import fs\nimport io\nfs.each-line - { (l) io.etee $l }'],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            process.stdin.write(b'a\n')
            process.stdin.flush()
            self.assertEqual(process.stderr.read(2), b'a\n')
            process.send_signal(signal.SIGINT)
            _, stderr = process.communicate(timeout=5)
        finally:
            process.kill()
        self.assertEqual(process.returncode, -signal.SIGINT)
        self.assertIn(b'fs.each-line stdin: interrupted', stderr)

    def test_io(self):
        # ext/io/tests cannot feed stdin or read stderr.
        def run(source, data=''):
            return subprocess.run([str(BINARY), '-c', 'import io\n' + source], input=data,
                                  capture_output=True, text=True, timeout=20)
        result = run('io.input "Name: " | upper', 'bob\nrest\n')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, 'BOB\n', 'Name: '))
        # Lines are read in turn; the last has no newline; \r stays.
        result = run('io.input | concat 1\nio.input\nio.input | length', 'a\nb\nc\r')
        self.assertEqual((result.returncode, result.stdout), (0, 'a1\nb\n2\n'), result.stderr)
        # End of input mismatches.
        result = run('or { () io.input } done')
        self.assertEqual((result.returncode, result.stdout), (0, 'done\n'), result.stderr)
        result = run('io.input', 'a\0b\n')
        self.assertEqual((result.returncode, result.stderr), (1, 'cmdr: io.input: binary data is not supported\n'))
        # Output comes before the line's result, on the stream each command names.
        result = run('list a b | each { (s) io.etee $s | io.tee } | count\nio.print c\nio.eprint d')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, 'a\nb\n2\nc\n', 'a\nb\nd\n'))
        result = run('dict a "x\ty" | io.print')
        self.assertEqual((result.returncode, result.stdout), (1, ''))
        self.assertIn('io.print: cannot print dict', result.stderr)
        # SIGINT ends a read that blocks on an open pipe. The prompt shows the
        # handler is installed; the signal may still come before the read.
        process = subprocess.Popen([str(BINARY), '-c', 'import io\nio.input go'],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            self.assertEqual(process.stderr.read(2), b'go')
            process.send_signal(signal.SIGINT)
            _, stderr = process.communicate(timeout=5)
        finally:
            process.kill()
        self.assertEqual(process.returncode, -signal.SIGINT)
        self.assertIn(b'io.input: interrupted', stderr)

    def test_mk_ext(self):
        # CMake also builds a fresh skeleton with --c-test and runs its tests:
        # ext_mk-ext-skeleton_test and ext_mk-ext-skeleton_test_mk-ext-skeleton.
        script = ROOT / 'scripts' / 'mk_ext.py'
        def run(*args):
            return subprocess.run([sys.executable, str(script), *args],
                                  capture_output=True, text=True, timeout=20)
        with tempfile.TemporaryDirectory() as root:
            result = run('my-ext', '--root', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            target = Path(root) / 'my-ext'
            self.assertEqual(sorted(str(p.relative_to(target)) for p in target.rglob('*')),
                             ['README.md', 'my-ext.c', 'my-ext.cmdr', 'tests', 'tests/test.cmdr'])
            self.assertIn('const cmdr cmdr_ext_my_ext =', (target / 'my-ext.c').read_text())
            # --c-test adds a C test program.
            result = run('c-ext', '--root', root, '--c-test')
            self.assertEqual(result.returncode, 0, result.stderr)
            test = Path(root) / 'c-ext' / 'tests' / 'test_c-ext.c'
            self.assertIn('extern const cmdr cmdr_ext_c_ext;', test.read_text())
            # An existing directory is left as it is.
            (target / 'README.md').write_text('mine\n')
            result = run('my-ext', '--root', root)
            self.assertEqual(result.returncode, 1)
            self.assertIn('already exists', result.stderr)
            self.assertEqual((target / 'README.md').read_text(), 'mine\n')
            for name in ['My', '1x', 'a_b', 'a--b', '-a', 'a-', 'a b']:
                with self.subTest(name=name):
                    result = run('--root', root, '--', name)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn('invalid name', result.stderr)
                    self.assertFalse((Path(root) / name).exists())

    @unittest.skipUnless(CLASH, 'CMDR_CLASH_BIN is not set')
    def test_extension_namespaces(self):
        # An extension's names are NAME.DEF, so tests/ext/probe may reuse the
        # prelude's first and the primitive take.
        result = subprocess.run([PROBE, '-c', 'import probe\nprobe.first a\nfirst x\nprobe.take b'],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual((result.returncode, result.stdout), (0, 'A\nx\nB\n'), result.stderr)
        # tests/ext/clash: a C table that defines a name twice fails when its
        # module imports it.
        result = subprocess.run([CLASH, '-c', 'import clash'], capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(result.returncode, 1)
        self.assertIn('import clash: ext/clash/clash.cmdr:3: from _clash: fresh is defined twice', result.stderr)

    def test_load(self):
        with tempfile.TemporaryDirectory() as directory:
            defs = Path(directory) / 'defs.cmdr'
            defs.write_text("# Helpers\ndef shout { upper | text ! }\ntext loaded\n")
            result = self.run_input(f"load {quote(defs)}\ntext a | shout\n")
            self.assertEqual((result.returncode, result.stdout), (0, 'loaded\nA !\n'), result.stderr)
            # A loaded script stops at its first failure and names the line.
            bad = Path(directory) / 'bad.cmdr'
            bad.write_text("def ok { upper }\nbogus\ntext unreachable\n")
            result = self.run_input(f"load {quote(bad)}\ntext a | ok\n")
            self.assertEqual(result.stdout, 'A\n')
            self.assertIn(f'{bad}:2: unknown command: bogus', result.stderr)
            self.assertIn(f'load {bad} failed', result.stderr)
            self.run_line(f'load {quote(Path(directory) / "missing")}', error='No such file')
            loop = Path(directory) / 'loop.cmdr'
            loop.write_text(f"load {quote(loop)}\n")
            self.run_line(f'load {quote(loop)}', error='nested too deeply')

    def version(self):
        result = subprocess.run([str(BINARY), '--version'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        header = re.search(r'^#define CMDR_VERSION "(.*)"$', (ROOT / 'include' / 'cmdr.h').read_text(), re.M)
        self.assertEqual(result.stdout, f'cmdr {header[1]}\n')
        return result.stdout.strip()

    def test_user_prelude(self):
        self.version()
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home)
            def run(*args):
                return subprocess.run([str(BINARY), *args], capture_output=True,
                                      text=True, timeout=20, env=env)
            missing = run('--user', '-c', 'text x')
            self.assertEqual(missing.returncode, 1)
            self.assertIn(f'{home}/.cmdr/prelude.cmdr: No such file', missing.stderr)
            prelude = Path(home) / '.cmdr' / 'prelude.cmdr'
            prelude.parent.mkdir()
            prelude.write_text("def greet { () text hi }\n")
            self.assertEqual(run('--user', '-c', 'greet').stdout, 'hi\n')
            # The user prelude replaces the standard one.
            self.assertIn('unknown command: last', run('--user', '-c', 'list a | last').stderr)
            self.assertIn('unknown command: greet', run('-c', 'greet').stderr)
            script = Path(home) / 'script.cmdr'
            script.write_text("greet\n")
            self.assertEqual(run('--user', str(script)).stdout, 'hi\n')
            prelude.write_text("text ok\nbogus\n")
            broken = run('--user', '-c', 'text x')
            self.assertEqual((broken.returncode, broken.stdout), (1, 'ok\n'))
            self.assertIn(f'{prelude}:2: unknown command: bogus', broken.stderr)
        for args in [['--user', '--user'], ['--version', 'x'], ['--user', '-c'], ['-c', 'a', 'b']]:
            with self.subTest(args=args):
                result = subprocess.run([str(BINARY), *args], capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn('usage:', result.stderr)

    def test_banner(self):
        version = self.version().encode()
        with tempfile.TemporaryDirectory() as home:
            code, out = self.pty_session([b"quit\r"], home)
            self.assertEqual(code, 0, out)
            # Bold cyan where the prompt has color, which needs the editor.
            cyan = os.environ.get('CMDR_EDITOR') == '1'
            line = version + b" (prelude: standard)"
            self.assertIn(b"\x1b[1;36m" + line + b"\x1b[0m\r\n" if cyan else line + b"\r\n", out)
            prelude = Path(home) / '.cmdr' / 'prelude.cmdr'
            prelude.parent.mkdir()
            prelude.write_text("def greet { () text hi }\n")
            code, out = self.pty_session([b"quit\r"], home, args=['--user'])
            self.assertEqual(code, 0, out)
            self.assertIn(version + f" (prelude: {prelude})".encode(), out)
        # Output that is not interactive carries no banner.
        self.run_line('text x', 'x\n')
        self.assertEqual(self.run_input('text y\n').stdout, 'y\n')

    def test_interrupt_prompt(self):
        # Ctrl-C at the prompt drops the pipeline and cmdr keeps running, also
        # where reads are cooked: TERM=dumb, or a build without the editor.
        for term in ['dumb', 'xterm']:
            with self.subTest(term=term), tempfile.TemporaryDirectory() as home:
                keys = [b"text c |\r", b"\x03",  # A continued pipeline.
                        b"text zz\x03",           # A partial line.
                        b"text ok\r", b"\x04"]
                code, out = self.pty_session(keys, home, term=term)
                self.assertEqual(code, 0, out)
                self.assertIn(b"\nok\r\n", out)
                self.assertNotIn(b"\nzz\r\n", out)
                # A line that runs still stops cmdr by SIGINT after one dropped.
                pidfile = Path(home) / 'pid'
                run = self.STUBBORN.format(pid=pidfile).encode()
                code, out = self.pty_session([b"text zz\x03", run + b"\r", (b"started", b"\x03")],
                                             home, term=term)
                self.assertEqual(code, -2, out)
                self.assertIn(b"run sh: interrupted", out)
                self.assert_gone(int(pidfile.read_text()))

    def test_escapes(self):
        cases = [
            ('list a b | join "\\n"', 'a\nb\n'),
            ('text "x\\ty" | length', '3\n'),
            ("text 'a\\nb'", 'a\\nb\n'),   # single quotes stay literal
            ('text a\\nb', 'anb\n'),       # unquoted backslash escapes the next byte
            ('text "a\\"b\\\\c"', 'a"b\\c\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)

    def test_value_stage(self):
        result = self.run_input(
            "def stats2 { (n xs) $xs | sort | uniq | count | text of $n }\n"
            "def stats { (xs) count $xs | stats2 $xs }\n"
            "list b a b | stats\n"
            "list a | each { (s) upper $s | $s }\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '2 of 3\na\n')
        errors = [
            ('$x', "invalid reference '$x'"),
            ('list a | each { (s) $s y }', 'command name cannot be a reference'),
        ]
        for source, error in errors:
            with self.subTest(source=source):
                self.run_line(source, error=error)

    def test_shadow_as(self):
        # `as` is a built-in, which a def may shadow like any but def.
        result = self.run_input("def as { upper }\ntext a | as\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'A\n')

    def test_limits(self):
        # Values and composed commands nest boundedly instead of overflowing.
        self.run_line('list a' + ' | list' * 1100, error='value is nested too deeply')
        # A block at the failing depth: its code was retained and leaked (ASan).
        self.run_line('list { upper }' + ' | list' * 1100, error='value is nested too deeply')
        defs = "def d0 { upper }\n" + "".join(f"def d{i} {{ d{i - 1} }}\n" for i in range(1, 130))
        result = self.run_input(defs + "d129 x\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn('nested too deeply', result.stderr)
        # Sub-pipelines count with calls: 3 calls of 60 nested $( each passed
        # both limits, and used about 16k stack frames at worst.
        nest = lambda inner: '$(text ' * 59 + '$(' + inner + ')' * 60
        defs = "def s0 { () text x }\n" + "".join(
            f"def s{i} {{ () text {nest(f's{i - 1}')} }}\n" for i in range(1, 4))
        self.run_input(defs + "s1\n")
        result = self.run_input(defs + "s3\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn('nested too deeply', result.stderr)

    def test_numeric_predicates(self):
        cases = [
            ('text 3 | lt 5', '3\n'),
            ('text 7 | gt 5.5', '7\n'),
            ("list 1 5 9 | keep { (n lo) gt $n $lo } 4 | join ,", '5,9\n'),
            ('text 5 | le 5', '5\n'),
            ('text 5 | ge 5', '5\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                self.run_line(source, expected)
        self.run_line('text 7 | lt 5', error='lt: 7 is not less than 5')
        self.run_line('text 6 | le 5', error='le: 6 is not at most 5')
        self.run_line('text 4 | ge 5', error='ge: 4 is not at least 5')
        self.run_line('text 3 | gt x', error='invalid finite number: x')
        self.run_line("list 1 x | keep { gt 0 }", error='keep item 2: invalid finite number: x')

    def test_continuation(self):
        result = self.run_input(
            "text a |\n  # note\n\n  upper |\n  text b\n"
            "text c\\|\n"
            "# trailing pipe in a comment does not continue |\n"
            "text d\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'A b\nc|\nd\n')
        # An escaped backslash before '|' leaves the '|' unescaped, so it continues.
        result = self.run_input("text e\\\\|\n  upper\ntext f\\\\\\|\n")
        self.assertEqual((result.returncode, result.stdout), (0, 'E\\\nf\\|\n'), result.stderr)
        result = self.run_input("def report { upper |\n  # note\n  lower }\n"
                                "report X\nhelp | filter report\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split('\n')[0], 'x')
        self.assertRegex(result.stdout, r'\nreport VALUE +def: upper \| lower\n$')
        result = self.run_input('text a |\n')
        self.assertEqual(result.returncode, 1)
        self.assertIn("expected a command after '|'", result.stderr)
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'script.cmdr'
            script.write_text('text a\ntext b |\n  bogus\ntext unreachable\n')
            result = subprocess.run([str(BINARY), str(script)], capture_output=True,
                                    text=True, timeout=20)
            self.assertEqual(result.stdout, 'a\n')
            self.assertIn(f'{script}:2: unknown command: bogus', result.stderr)

    def test_blocks_that_ignore_input(self):
        # { () ... } ignores whatever the command passes, in a check and in a run.
        for line, printed in [('text a | with { () text b }', 'b\n'),
                              ('list a b | each { () text x } | join ,', 'x,x\n'),
                              ('list a b | keep { () text x } | join ,', 'a,b\n'),
                              ('list a b | fold 0 { () text x }', 'x\n'),
                              ('text a | try { () text x } b', 'x\n'),
                              ('try { () fail a } { () text b }', 'b\n'),
                              ('text a | or { equals b } { () text c }', 'c\n'),
                              ('text a | check { () text x } no', 'x\n'),
                              ('text a | if { equals b } { () text b } else { () text c }', 'c\n'),
                              ('list a b | list.sort-by { () text x } | join ,', 'a,b\n'),
                              ('dict a 1 | dict.map { () text x } | dict.get a', 'x\n'),
                              ('def run-it { (b) with a $b }\nrun-it { () text x }', 'x\n')]:
            with self.subTest(line=line):
                self.run_line(line, printed)
        # A command defined with () still takes no arguments.
        for line in ['f a', 'text a | f', 'list a | map f', 'list a | each { f }', 'with a { (x) f $x }']:
            with self.subTest(line=line):
                self.run_line('def f { () text x }\n' + line, error="'f' expects 0 arguments, got 1")
        # So a command in the block that needs the input still fails.
        self.run_line('list a | each { () upper }', error='usage: upper TEXT')

    def test_error_hints(self):
        # A failed line that holds (COMMAND ...) suggests $(COMMAND ...).
        for line, name in [('with a { (x) text (upper $x) }', 'upper'),
                           ('list a b | with (count) { (n) text $n }', 'count'),
                           ('text a | take (length abc)', 'length'),
                           ('text a | take ((length a) b)', 'length')]:
            with self.subTest(line=line):
                self.run_line(line, error=f'; ({name} ...) is plain text: write $({name} ...) for its result')
        for line in ['text (a b) | take', 'text "(count)" | take', 'text $(count a) | take', 'each { (count) take $count }']:
            with self.subTest(line=line):
                result = self.run_input(line + '\n')
                self.assertEqual(result.returncode, 1)
                self.assertNotIn('is plain text: write', result.stderr)
        self.run_line('text (count a)', '(count a)\n')
        # A block whose first command takes no input says how to write that.
        hint = 'write { () ... } to ignore it'
        for line in ['try { read note.txt } none', 'list a | each { take a 2 }']:
            with self.subTest(line=line):
                self.run_line(line, error=hint)
        for line in ['try { () read } none', 'each { take }', 'text a | read x y']:
            with self.subTest(line=line):
                self.assertNotIn(hint, self.run_input(line + '\n').stderr)
        # if without a block for a branch or COND shows the whole form, which runs.
        form = 'if VALUE { equals 0 } { () text yes } else { () text no }'
        for line, got in [('if 0 { equals 0 } yes else no', 'THEN, got yes'),
                          ('if 0 equals 0 yes else no', 'COND, got equals'),
                          ('if 0 { equals 0 }', 'THEN, got nothing'),
                          ('if 0 { equals 0 } { (_) text a } else $(list b)', 'else, got [b]')]:
            with self.subTest(line=line):
                self.run_line(line, error=f'if: expected a block for {got}; write {form}')
        self.run_line(form.replace('VALUE', '0'), 'yes\n')
        self.run_line(form.replace('VALUE', '1'), 'no\n')
        # An unknown MODULE.NAME says to import a module that exists and is not imported.
        hint = '; write import fs on an earlier line'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'mine.cmdr').write_text(f'append ran {quote(root / "log")}\n')
            (root / 'nested.cmdr').write_text('fs.exists /\n')
            env = {**os.environ, 'CMDR_PATH': directory}
            for source, expected in [('fs.exists /', 'unknown command: fs.exists' + hint),
                                     ('list / | map fs.exists', 'unknown command: fs.exists' + hint),
                                     ('text a | with { (x) fs.exists $x }', 'unknown command: fs.exists' + hint),
                                     ('help fs.exists', 'help: unknown command: fs.exists' + hint),
                                     ('mine.x', 'unknown command: mine.x; write import mine on an earlier line'),
                                     ('import nested', 'unknown command: fs.exists' + hint),
                                     ('import fs\nfs.nope', 'unknown command: fs.nope'),
                                     ('nosuch.x', 'unknown command: nosuch.x'),
                                     ('../x.y', 'unknown command: ../x.y')]:
                for options in [[], ['--check'], ['--limit-time', '10']]:
                    if '--check' in options and source.startswith('help'):
                        continue  # Not run, so not looked up.
                    with self.subTest(source=source, options=options):
                        script = root / 'main.cmdr'
                        script.write_text(source + '\n')
                        result = subprocess.run([str(BINARY), *options, str(script)], env=env,
                                                capture_output=True, text=True, timeout=20)
                        self.assertEqual(result.returncode, 1)
                        self.assertTrue(result.stderr.endswith(expected + '\n'), result.stderr)
            self.assertFalse((root / 'log').exists())  # Suggesting a module does not run it.
        # help teaches the forms these errors name.
        overview = self.run_input('help\n').stdout
        for form in ['$(count $xs)', '{ () read f }', 'Put | between all stages']:
            self.assertIn(form, overview)

    def test_leading_pipe(self):
        # In a script, -c, and --check, '|' may start a line; blank and comment
        # lines between are skipped.
        source = ("list b a\n"
                  "| sort\n"
                  "\n"
                  "# note\n"
                  "  | each { (x)\n"
                  "    upper $x\n"
                  "    | concat !\n"
                  "  }\n"
                  "| join ,\n"
                  "text c |\n"
                  "  upper\n"
                  "| lower\n"
                  "# end\n"
                  "text d\n"
                  "\n"
                  "text e")
        expected = 'A!,B!\nc\nd\ne\n'
        self.run_line(source, expected)
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'script.cmdr'

            def run(source, *args):
                script.write_text(source)
                result = subprocess.run([str(BINARY), *args, str(script)], capture_output=True, text=True, timeout=20)
                return result.returncode, result.stdout, result.stderr
            self.assertEqual(run(source), (0, expected, ''))
            self.assertEqual(run(source, '--check'), (0, '', ''))
            self.assertEqual(run(source.replace('\n', '\r\n')), (0, expected, ''))
            # The pipeline is checked whole, so its first line has no effect.
            out = Path(directory) / 'out'
            code, _, stderr = run(f'text a | write {quote(out)}\n| uper\n')
            self.assertEqual(code, 1)
            self.assertIn('script.cmdr:1: unknown command: uper', stderr)
            self.assertFalse(out.exists())
            # Positions are in the script.
            e = json.loads(run('text a\n\ntext b\n# c\n  | uper\n', '--errors', 'json')[2])
            self.assertEqual((e['line'], e['column']), (5, 5))
            # A NUL line, a comment, or nothing before the '|' does not join.
            self.assertEqual(run('text a\n\0\n| upper\n')[:2], (1, 'a\n'))
            # Nor does an open quote, which would take in the '|' line.
            for source in ['text "a\n| upper"\n', "text 'a\n# note\n| upper'\n"]:
                with self.subTest(source=source):
                    code, stdout, stderr = run(source)
                    self.assertEqual((code, stdout), (1, ''))
                    self.assertIn('script.cmdr:1: unclosed quote', stderr)
                    self.assertEqual(run(source, '--check')[0], 1)
                    self.assertEqual(run(source, '--fmt')[0], 1)
                    self.run_line(source, error='unclosed quote')
            for source, line in [('# note\n| upper\n', 2), ('| upper\n', 1), ('text a |\n| upper\n', 1)]:
                with self.subTest(source=source):
                    code, _, stderr = run(source)
                    self.assertEqual(code, 1)
                    self.assertIn(f"script.cmdr:{line}: expected a command before '|'", stderr)
        # Piped stdin runs each line as it arrives, so it cannot look ahead.
        result = self.run_input('text a\n| upper\ntext b\n')
        self.assertEqual((result.returncode, result.stdout), (1, 'a\nb\n'))
        self.assertIn("a line here cannot start with '|'", result.stderr)

    def test_audit_parser(self):
        fmt = lambda source: subprocess.run([str(BINARY), '--fmt'], input=source,
                                            capture_output=True, text=True, timeout=20)
        # --fmt checks what runs: comment lines in a block hide quotes and brackets.
        source = "list 1 | each {\n  # it's here, a } and a )\n  text x\n}\n"
        self.run_line(source, '1 x\n')
        self.assertEqual(fmt(source).returncode, 0)
        # A comment on a block's first line runs to the line's end.
        self.run_line("list 1 | each { # a } b\n  text x\n}", '1 x\n')
        self.run_line("list 1 | each { (x) # c\n  text $x\n}", '1\n')
        # A backslash before a newline is an unfinished escape, not a newline.
        for source in ("text a\\\n", "list 1 2 | each { text a\\\n}"):
            with self.subTest(source=source):
                self.run_line(source, error='unfinished escape')
                self.assertIn('unfinished escape', fmt(source).stderr)
        # Blocks and sub-pipelines share one depth; plain parentheses do not count.
        nest = lambda k: 'text ' + '$(text ' * k + 'x' + ')' * k
        self.run_line(nest(127), 'x\n')
        self.run_line(nest(128), error='blocks and sub-pipelines nested too deeply')
        self.run_line('text $(text ' + '(' * 200 + ')' * 200 + ')', '(' * 200 + ')' * 200 + '\n')
        self.run_line('text $(with a { (_) text ) })', ')\n')
        self.run_line('def f { (x x) text $x }', error='parameter $x is declared twice')
        # as and def fail whenever a block runs, however they are reached.
        self.run_line('def m { (x) map $x as q }\nm $(list 7)', error='as cannot run inside a block')
        self.run_line('with a { (_) text $(text 5 | as v) }', error='as cannot run inside a block')
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'mymod.cmdr').write_text('def hi { () text hello }\n')
            result = subprocess.run([str(BINARY), '-c', 'with x { (_) import mymod }\nmymod.hi'],
                                    capture_output=True, text=True, timeout=20, cwd=tmp)
            self.assertEqual((result.returncode, result.stdout), (0, 'hello\n'), result.stderr)
        # map's literal COMMAND is checked before any stage runs.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, 'out.txt')
            self.run_line(f'text x | write {quote(path)} | map uppr', error='unknown command: uppr')
            self.assertFalse(path.exists())
        self.run_line('list a | map upper', 'A\n')
        # NUL cannot be in text, so it is an error, never a silent cut.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, 'nul.cmdr')
            path.write_bytes(b'text a\0b\ntext next\n')
            result = subprocess.run([str(BINARY), str(path)], capture_output=True, timeout=20)
            self.assertIn(b':1: NUL byte', result.stderr)
            self.assertEqual(result.stdout, b'')
            result = subprocess.run([str(BINARY), '--fmt', '-w', str(path)],
                                    capture_output=True, timeout=20)
            self.assertIn(b'NUL byte', result.stderr)
            self.assertEqual(path.read_bytes(), b'text a\0b\ntext next\n')

    def test_multiline_blocks(self):
        # A block or sub-pipeline spans lines; its newlines go next to '|' or
        # its brackets, and its comment and blank lines are skipped.
        source = ("def shout { (s)\n"
                  "    # loud\n"
                  "\n"
                  "    upper $s\n"
                  "    | concat !\n"
                  "} \"Shout S\"\n"
                  "shout hi\n"
                  "list a b | each { (x) text $x |\n"
                  "    upper } | join ,\n"
                  "text $(\n"
                  "    list a b\n"
                  "    | count\n"
                  ") items\n"
                  "help shout\n")
        expected = 'HI!\nA,B\n2 items\nshout S\nShout S\n'
        result = self.run_input(source)
        self.assertEqual((result.returncode, result.stdout), (0, expected), result.stderr)
        self.run_line(source, expected)
        # A missing '|' is an error, not an argument.
        for source in ['list a | each { text x\nupper }', 'text $(text\na)',
                       'list a | each {\n  text x\n  # note\n  upper\n}']:
            with self.subTest(source=source):
                self.run_line(source, error="newline inside a pipeline must be next to '|'")
        # Quotes stay on their line, in -c too.
        self.run_line('text "a\nb"', error='unclosed quote')
        self.run_line('list a | each { text "a\n  b" }', error='unclosed quote')
        # An unclosed block takes the rest of the script, and its error names
        # the line that opened it.
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'script.cmdr'
            script.write_text('text a\nlist b | each {\n  upper\ntext c\n')
            result = subprocess.run([str(BINARY), str(script)], capture_output=True,
                                    text=True, timeout=20)
            self.assertEqual(result.stdout, 'a\n')
            self.assertIn(f"{script}:2: unclosed '{{'", result.stderr)

    def test_format(self):
        source = ("#!/usr/bin/env cmdr\n"
                  "# A long def.\n"
                  "\n"
                  "def tracked { (d) git-in $d $(list ls-files) | lines | with { (fs) list dir $d | "
                  "run-with find . -print | lines | each { strip-prefix ./ } | with { (bad) keep $fs "
                  "{ (f) edit-prefixes $f | keep { (x) any $bad { equals $x } } | empty } } } } \"Doc\"\n"
                  "text a |\n"
                  "  # between\n"
                  "  upper\n"
                  "list a | each {\n"
                  "    # inside\n"
                  "    upper\n"
                  "}\n")
        multiline = ("#!/usr/bin/env cmdr\n"
                     "# A long def.\n"
                     "\n"
                     "def tracked { (d)\n"
                     "    git-in $d $(list ls-files)\n"
                     "    | lines\n"
                     "    | with { (fs)\n"
                     "        list dir $d\n"
                     "        | run-with find . -print\n"
                     "        | lines\n"
                     "        | each { strip-prefix ./ }\n"
                     "        | with { (bad)\n"
                     "            keep $fs { (f) edit-prefixes $f | keep { (x) any $bad { equals $x } } "
                     "| empty }\n"
                     "        }\n"
                     "    }\n"
                     "} \"Doc\"\n"
                     "text a\n"
                     "# between\n"
                     "| upper\n"
                     "list a\n"
                     "| each {\n"
                     "    # inside\n"
                     "    upper\n"
                     "}\n")
        flat = ("#!/usr/bin/env cmdr\n"
                "# A long def.\n"
                "\n"
                "def tracked { (d) git-in $d $(list ls-files) | lines | with { (fs) list dir $d | "
                "run-with find . -print | lines | each { strip-prefix ./ } | with { (bad) keep $fs "
                "{ (f) edit-prefixes $f | keep { (x) any $bad { equals $x } } | empty } } } } \"Doc\"\n"
                "# between\n"
                "text a | upper\n"
                "# inside\n"
                "list a | each { upper }\n")
        # Flat moves comments out of pipelines, so multiline cannot restore them.
        flat_multiline = multiline.split('text a\n')[0] + ("# between\n"
                                                            "text a | upper\n"
                                                            "# inside\n"
                                                            "list a | each { upper }\n")
        for args, given, want in [([], source, multiline), ([], multiline, multiline),
                                  ([], flat, flat_multiline), (['--flat'], source, flat),
                                  (['--flat'], multiline, flat), (['--flat'], flat, flat)]:
            with self.subTest(args=args, given=given):
                result = self.run_input(given, '--fmt', *args)
                self.assertEqual((result.returncode, result.stdout), (0, want), result.stderr)
        # At top level too, a pipeline that does not fit takes a line per stage.
        stages = ['read manifest.txt', 'lines', 'compact', "each { (line) re.groups $line '^([^ ]*) *([0-9a-f]*)$' }",
                  'keep { (g) nth $g 2 | hashlib.sha256-file | not { equals $(nth $g 3 | lower) } }', 'map nth 2']
        long = '\n| '.join(stages) + '\n'
        for given in [' | '.join(stages) + '\n', ' |\n  '.join(stages) + '\n', long]:
            self.assertEqual(self.run_input(given, '--fmt').stdout, long)
            self.assertEqual(self.run_input(given, '--fmt', '--flat').stdout, ' | '.join(stages) + '\n')
        self.assertEqual(self.run_input('list a\n| upper\n', '--fmt').stdout, 'list a | upper\n')
        # Both layouts run alike.
        stub = 'def git-in { (d a) text "x\\ny" }\n'
        outputs = {subprocess.run([str(BINARY), '-c', stub + text + 'tracked .\n'], capture_output=True,
                                  text=True, timeout=20).stdout for text in [source, multiline, flat]}
        self.assertEqual(len(outputs), 1, outputs)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'a.cmdr'
            path.write_text(source)
            path.chmod(0o750)
            check = subprocess.run([str(BINARY), '--fmt', '--check', str(path)],
                                   capture_output=True, text=True, timeout=20)
            self.assertEqual((check.returncode, check.stdout), (1, f'{path}\n'))
            subprocess.run([str(BINARY), '--fmt', '-w', str(path)], check=True, timeout=20)
            self.assertEqual(path.read_text(), multiline)
            self.assertEqual(path.stat().st_mode & 0o777, 0o750)
            self.assertEqual(os.listdir(directory), ['a.cmdr'])
            check = subprocess.run([str(BINARY), '--fmt', '--check', str(path)],
                                   capture_output=True, text=True, timeout=20)
            self.assertEqual((check.returncode, check.stdout), (0, ''))
            # A syntax error names its line and leaves the file alone.
            path.write_text('text a\nlist a | each {\n  text x\n  upper\n}\n')
            bad = subprocess.run([str(BINARY), '--fmt', '-w', str(path)],
                                 capture_output=True, text=True, timeout=20)
            self.assertEqual(bad.returncode, 1)
            self.assertIn(f"{path}:2: newline inside a pipeline must be next to '|'", bad.stderr)
            self.assertEqual(path.read_text(), 'text a\nlist a | each {\n  text x\n  upper\n}\n')
        for args in [['-w'], ['--check', '-w', 'x'], ['--bogus'], ['-w', '-', 'x']]:
            with self.subTest(args=args):
                usage = subprocess.run([str(BINARY), '--fmt', *args], capture_output=True,
                                       text=True, timeout=20)
                self.assertEqual(usage.returncode, 2, usage.stderr)
                self.assertIn('usage: cmdr --fmt', usage.stderr)

    def test_format_repository(self):
        # Every script formats in both layouts, which convert to each other.
        # Highlight fixtures need not be valid programs.
        scripts = sorted(p for p in ROOT.glob('**/*.cmdr')
                         if not {'thirdparty', 'highlight'} & set(p.relative_to(ROOT).parts)
                         and not p.relative_to(ROOT).parts[0].startswith('build'))  # Tests write there.
        self.assertGreater(len(scripts), 20)
        for path in scripts:
            with self.subTest(script=str(path.relative_to(ROOT))):
                layouts = {}
                for args in [[], ['--flat']]:
                    result = subprocess.run([str(BINARY), '--fmt', *args, str(path)],
                                            capture_output=True, text=True, timeout=20)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    layouts[tuple(args)] = result.stdout
                for args, want in layouts.items():
                    for given in layouts.values():
                        again = self.run_input(given, '--fmt', *args)
                        self.assertEqual(again.stdout, want, again.stderr)

    def test_os_composition(self):
        self.run_line("run printf '%s' 'hello world' | upper", 'HELLO WORLD\n')
        self.run_line('text abc | run-in tr a-z A-Z', 'ABC\n')
        self.run_line('list abc def | map run-in tr a-z A-Z | join ,', 'ABC,DEF\n')
        self.run_line("try { () run false } fallback", 'fallback\n')
        self.run_line("run printf '%s' '$HOME;*.c'", '$HOME;*.c\n')

    def test_programs_do_not_inherit_scripts(self):
        # A script, a script it loads, and a module are open while they run.
        check = ("run sh -c 'for fd in 3 4 5 6 7 8 9; do (: <&$fd) 2>/dev/null && echo $fd; done; true'"
                 " | equals ''\n")
        with tempfile.TemporaryDirectory() as directory:
            here = Path(directory)
            (here / 'inner.cmdr').write_text(check)
            (here / 'mod.cmdr').write_text(check)
            main = here / 'main.cmdr'
            main.write_text(check + f"load {quote(here / 'inner.cmdr')}\nimport mod\n")
            result = subprocess.run([str(BINARY), str(main)], capture_output=True, text=True,
                                    timeout=20)
            self.assertEqual((result.returncode, result.stderr), (0, ''))
            self.assertEqual(result.stdout, '\n\n')

    def test_push(self):
        self.run_line('list a b | push c "d e" | join ,', 'a,b,c,d e\n')
        self.run_line('text "a\\nb\\n" | push c | join ,', 'a,b,c\n')
        self.run_line('list | push | count', '0\n')
        # A list item stays one item, so fold can collect lists.
        self.run_line('list a | with { (xs) push $xs $xs } | count', '2\n')
        # A list may hold copies of itself, at any depth. LeakSanitizer reports a cycle.
        for source, expected in [
            ('list a | with { (xs) push $xs $xs | push $xs $xs } | with { (l) text $(count $l) $(first $l) $(nth $l 4 | join ,) }', '4 a a'),
            ('list a | with { (xs) push $xs $(list b $(list $xs)) } | nth 2 | nth 2 | nth 1 | join ,', 'a'),
            ('dict k v | with { (d) dict.set $d self $d } | dict.get self | dict.get k', 'v'),
            # Shared items make this value huge when walked; the check is bounded.
            ('list a | with { (xs) repeat 60 { () text x } | fold $xs { (acc _) list $acc $acc } | with { (big) push $xs $big } } | count', '2'),
        ]:
            with self.subTest(source=source):
                self.assertEqual(self.run_input(source + '\n').stdout, expected + '\n')
        self.run_line('list | with { (none) list a b | fold $none { (acc x) list $x $x | '
                      'with { (p) push $acc $p } } } | each { join , } | join ";"', 'a,a;b,b\n')
        self.run_line('push', error='usage: push LIST_OR_LINES [VALUE ...]')

    def test_run_with(self):
        def run(options, program):
            return f'list {options} | with {{ (o) run-with $o {program} }}'
        with tempfile.TemporaryDirectory() as directory:
            here = Path(directory).resolve()
            self.run_line(run(f'dir {quote(here)}', 'pwd') + ' | nth 2', f'{here}\n')
            (here / 'file').write_text('')
            self.run_line(run(f'dir {quote(here / "file")}', 'pwd'), error='Not a directory')
            self.run_line(run(f'dir {quote(here / "missing")}', 'pwd'), error='No such file')
        self.run_line(run('stdin hello', 'tr a-z A-Z') + ' | nth 2', 'HELLO\n')
        # A nonzero status is a result, with stderr captured.
        self.run_line(run('', 'sh -c "echo out; echo err >&2; exit 3"') + ' | join "|"',
                      '3|out\n|err\n')
        self.run_line(run('', "sh -c 'kill -9 $$'") + ' | first', '137\n')
        start = time.monotonic()
        self.run_line(run('timeout 0.2', 'sleep 5') + ' | first', 'timeout\n')
        self.assertLess(time.monotonic() - start, 3)
        # A child that ignores SIGTERM is killed a second later.
        self.run_line(run('timeout 0.2', "sh -c 'trap \"\" TERM; sleep 5'") + ' | first', 'timeout\n')
        self.assertLess(time.monotonic() - start, 6)
        # List arguments are spliced at any depth; an empty list adds none.
        self.run_line('list --model m | with { (f) list | with { (e) list a $f $e | with { (args) '
                      'list | with { (o) run-with $o printf "[%s]" $args $e x } } } } | nth 2',
                      '[a][--model][m][x]\n')
        self.run_line(run('', 'no-such-program'), error='run-with no-such-program: No such file')
        for options, message in [('bogus 1', 'unknown option bogus'),
                                 ('dir', 'NAME VALUE pairs'),
                                 ('dir . dir .', 'option dir given twice'),
                                 ('timeout 0', 'timeout must be positive'),
                                 ('timeout x', 'invalid finite number: x')]:
            with self.subTest(options=options):
                self.run_line(run(options, 'pwd'), error=message)
        for command in ['run-with', 'spawn']:
            for value, kind in [("''", 'text'), ('$(json.to-dict {})', 'a dict')]:
                self.run_line(f'import json\n{command} {value} pwd'.replace('{}', "'{}'"),
                              error=f'{command}: OPTIONS is a list, such as $(list timeout 5), or $(list) for none; got {kind}')
        self.run_line('list | with { (o) run-with $o }', error='usage: run-with')
        self.run_line('list | with { (o) list | with { (e) run-with $o $e } }', error='usage: run-with')
        self.run_line(run('group 2', 'pwd'), error='group must be 0 or 1')
        # group 1 signals the program's children on a timeout too.
        with tempfile.TemporaryDirectory() as directory:
            pidfile = Path(directory) / 'pid'
            self.run_line(run('timeout 0.3 group 1', f'sh -c "sleep 30 & echo $! > {pidfile}; wait"')
                          + ' | first', 'timeout\n')
            self.assert_gone(int(pidfile.read_text()))

    def test_run_with_output_files(self):
        def run(options, program):
            return f'list {options} | with {{ (o) run-with $o {program} }}'
        with tempfile.TemporaryDirectory() as directory:
            out, err = Path(directory) / 'out', Path(directory) / 'err'
            # The result is as without the files, which hold the same text.
            self.run_line(run(f'out {quote(out)} err {quote(err)}', 'sh -c "echo o; echo e >&2; exit 2"')
                          + ' | join "|"', '2|o\n|e\n')
            self.assertEqual((out.read_text(), err.read_text()), ('o\n', 'e\n'))
            # A second run replaces the file; one file can take both streams.
            self.run_line(run(f'out {quote(out)} err {quote(out)}', 'sh -c "echo 1; echo 2 >&2"') + ' | first', '0\n')
            self.assertEqual(out.read_text(), '1\n2\n')
            # The file fills while the program runs, so a reader can follow it.
            proc = subprocess.Popen([str(BINARY), '-c', run(f'out {quote(out)}', 'sh -c "echo early; sleep 2"')],
                                    stdout=subprocess.DEVNULL)
            deadline = time.monotonic() + 1.5
            while out.read_text() != 'early\n' and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(out.read_text(), 'early\n')
            self.assertIsNone(proc.poll())
            proc.wait(timeout=10)
            self.run_line(run(f'out {quote(Path(directory) / "missing" / "out")}', 'true'),
                          error='run-with: ' + str(Path(directory) / 'missing' / 'out') + ': No such file')
        self.run_line(run('out ""', 'true'), error='run-with: out must be a path')

    def test_spawn(self):
        def spawn(options, program):
            return f'list {options} | with {{ (o) spawn $o {program} }}'
        with tempfile.TemporaryDirectory() as directory:
            here = Path(directory).resolve()
            out = here / 'out'
            # spawn returns at once, with the pid of a program in its own session.
            start = time.monotonic()
            result = self.run_line(spawn(f'dir {quote(here)} out {quote(out)} err {quote(out)}',
                                         'sh -c "pwd; echo e >&2; read x || echo eof; sleep 30"'))
            self.assertLess(time.monotonic() - start, 2)
            pid = int(result.stdout)
            try:
                deadline = time.monotonic() + 5
                while out.read_text().count('\n') < 3 and time.monotonic() < deadline:
                    time.sleep(0.02)
                lines = out.read_text().splitlines()
                self.assertEqual(lines[0], str(here))
                self.assertEqual(lines[1:], ['e', 'eof'])
                self.assertEqual(os.getsid(pid), pid)  # macOS ps has no sid keyword.
            finally:
                os.killpg(pid, 9)  # The session's group: sh and its sleep.
            # Without out and err, output goes nowhere.
            result = self.run_line(spawn('', 'sh -c "echo lost; echo lost >&2"'))
            self.assertRegex(result.stdout, r'^[0-9]+\n$')
            self.assertNotIn('lost', result.stderr)
            # Each spawn reaps the programs earlier ones started that have exited.
            line = ('repeat 3 { () list | spawn true } | with { (_) list | run-with sleep 0.5 } '
                    '| with { (_) list | spawn sleep 2 } | with { (_) run sh -c "echo $PPID; ps -A -o ppid=,stat="  }')
            result = self.run_line(line)
            me, *rows = result.stdout.splitlines()
            children = [r.split()[1] for r in rows if r.split()[0] == me]
            self.assertTrue(children)  # The sleep 2, at least.
            self.assertFalse([c for c in children if c.startswith('Z')], children)
        self.run_line(spawn('', 'no-such-program'), error='spawn no-such-program: No such file')
        for options, message in [('stdin x', 'spawn: unknown option stdin'),
                                 ('timeout 1', 'spawn: unknown option timeout'),
                                 ('group 1', 'spawn: unknown option group'),
                                 ('err ""', 'spawn: err must be a path')]:
            with self.subTest(options=options):
                self.run_line(spawn(options, 'true'), error=message)
        self.run_line('list | with { (o) spawn $o }', error='usage: spawn')

    def test_run_all(self):
        def jobs(*specs):
            return 'list ' + ' '.join(f'$(list $(list {o}) {program})' for o, program in specs)
        # Results follow the input order, not the finish order.
        start = time.monotonic()
        self.run_line(jobs(('', 'sh -c "sleep 0.6; echo a"'), ('stdin hi', 'cat'),
                           ('', 'sh -c "echo err >&2; exit 3"'))
                      + ' | run-all 3 | each { join "|" } | unlines',
                      '0|a\n|\n0|hi|\n3||err\n')
        self.assertLess(time.monotonic() - start, 1.5)
        # At most N run at once: four 0.4 s jobs, two at a time, take two rounds.
        start = time.monotonic()
        self.run_line(jobs(*[('', 'sleep 0.4')] * 4) + ' | run-all 2 | count', '4\n')
        self.assertGreaterEqual(time.monotonic() - start, 0.8)
        self.assertLess(time.monotonic() - start, 1.6)
        # A timeout stops its own job only.
        start = time.monotonic()
        self.run_line(jobs(('timeout 0.2', 'sleep 5'), ('', 'sh -c "sleep 0.5; echo b"'))
                      + ' | run-all 2 | each { first } | join ,', 'timeout,0\n')
        self.assertLess(time.monotonic() - start, 3)
        with tempfile.TemporaryDirectory() as directory:
            here = Path(directory).resolve()
            self.run_line(jobs((f'dir {quote(here)}', 'pwd')) + ' | run-all 1 | first | nth 2', f'{here}\n')
            # A child cmdr stopped by a timeout stops its own program.
            pidfile = here / 'pid'
            inner = f"run sh -c 'echo $$ > {pidfile}; exec sleep 30'"
            self.run_line(jobs(('timeout 0.5', f'{quote(str(BINARY))} -c {quote(inner)}'))
                          + ' | run-all 1 | first | first', 'timeout\n')
            self.assert_gone(int(pidfile.read_text()))
            # A job that cannot start fails the stage and stops the others.
            marker = 'sleep 30.4321'
            self.run_line(jobs(('', marker), ('', 'no-such-program')) + ' | run-all 2',
                          error='run-all no-such-program: No such file')
            self.assertEqual(subprocess.run(['pgrep', '-f', marker]).returncode, 1)
        self.run_line('list | run-all 4 | count', '0\n')
        for source, message in [('list | run-all', 'usage: run-all JOBS N'),
                                ('run-all a 1', 'usage: run-all JOBS N'),
                                ('list | run-all 0', 'N must be a whole number from 1 to 64'),
                                ('list | run-all 65', 'N must be a whole number from 1 to 64'),
                                ('list | run-all 1.5', 'N must be a whole number'),
                                ('list a | run-all 1', 'job 1 is not OPTIONS PROGRAM'),
                                ('list $(list a pwd) | run-all 1', 'run-all: OPTIONS is a list'),
                                (jobs(('', 'pwd')) + ' | push $(list $(list)) | run-all 1',
                                 'job 2 is not OPTIONS PROGRAM'),
                                (jobs(('bogus 1', 'pwd')) + ' | run-all 1', 'run-all: unknown option bogus')]:
            with self.subTest(source=source):
                self.run_line(source, error=message)

    def test_run_all_interrupt(self):
        # Ctrl-C stops every running job, even ones ignoring SIGINT.
        with tempfile.TemporaryDirectory() as directory:
            pids = [Path(directory) / f'pid{i}' for i in range(2)]
            program = "sh -c 'echo $$ > {}; trap \"\" INT; exec sleep 30'"
            line = 'list ' + ' '.join(f'$(list $(list) {program.format(p)})' for p in pids) + ' | run-all 2'
            proc = subprocess.Popen([str(BINARY), '-c', line], stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, start_new_session=True)
            deadline = time.time() + 10
            while not all(p.exists() and p.read_text().strip() for p in pids):
                self.assertLess(time.time(), deadline, "jobs did not start")
                time.sleep(0.02)
            os.killpg(proc.pid, signal.SIGINT)
            out, err = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, -signal.SIGINT, err)
            self.assertIn('run-all: interrupted', err)
            for p in pids:
                self.assert_gone(int(p.read_text()))

    def test_signal_state(self):
        # A shell starts background jobs with SIGINT ignored; cmdr keeps that.
        ignore = lambda sig: lambda: signal.signal(sig, signal.SIG_IGN)
        proc = subprocess.Popen([str(BINARY), '-c', 'run sh -c "sleep 1; echo done"'],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                preexec_fn=ignore(signal.SIGINT))
        time.sleep(0.3)
        proc.send_signal(signal.SIGINT)
        out, err = proc.communicate(timeout=10)
        self.assertEqual((proc.returncode, out), (0, 'done\n'), err)
        proc = subprocess.Popen([str(BINARY), '-c', 'run sh -c "sleep 1; echo done"'],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                preexec_fn=ignore(signal.SIGTERM))
        time.sleep(0.3)
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=10)
        self.assertEqual((proc.returncode, out), (0, 'done\n'), err)
        # An inherited ignored SIGCHLD made the kernel reap programs: ECHILD.
        result = subprocess.run([str(BINARY), '-c', 'run echo hi'], capture_output=True,
                                text=True, timeout=20, preexec_fn=ignore(signal.SIGCHLD))
        self.assertEqual((result.returncode, result.stdout), (0, 'hi\n'), result.stderr)

    def test_script_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / 'sub').mkdir()
            inner = root / 'sub' / 'inner.cmdr'
            inner.write_text('def where { () script-dir }\ndef which { () script-file }\nscript-dir\n')
            outer = root / 'outer.cmdr'
            outer.write_text(f'script-file\nload {quote(inner)}\nscript-dir\nwhere\nwhich\n')
            # Each resolves where it is written: where and which name inner.cmdr.
            result = subprocess.run([str(BINARY), str(outer)], capture_output=True,
                                    text=True, timeout=20, cwd='/')
            self.assertEqual(result.stdout.splitlines(),
                             [str(outer), str(root / 'sub'), str(root), str(root / 'sub'), str(inner)],
                             result.stderr)
            result = self.run_input(f'load {quote(inner)}\nwhere\nscript-dir\n')
            self.assertEqual(result.stdout.splitlines(), [str(root / 'sub')] * 2)
            self.assertIn('script-dir: not in a script file', result.stderr)
        for name in ['script-file', 'script-dir', 'script-args']:
            with self.subTest(name=name):
                self.run_line(name, error=f'{name}: not in a script file')
                self.run_line(f'{name} x', error=f'usage: {name}')

    def test_script_file_shadowed(self):
        # Shadowing script-file hides neither the script context nor the
        # import search; an alias's user is a C command, not a script node.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / 'sub').mkdir()
            good, bad = root / 'sub' / 'good.cmdr', root / 'sub' / 'bad.cmdr'
            good.write_text('script-dir\n')
            bad.write_text('bogus\n')
            (root / 'shadowmod.cmdr').write_text('def shadowmod-ok { () text ok }\n')
            for shadow in ['def script-file { () text shadow }', 'text shadow | as script-file',
                           'from env import get as script-file']:
                for inner, guard in [(good, ''), (bad, 'try { () ')]:
                    with self.subTest(shadow=shadow, inner=inner.name):
                        load = f'load {quote(inner)}'
                        outer = root / 'outer.cmdr'
                        outer.write_text(f'{shadow}\n{guard}{load}{" } x" if guard else ""}\n'
                                         'script-dir\nscript-args | join ,\n'
                                         'import shadowmod\nshadowmod.shadowmod-ok\n')
                        result = subprocess.run([str(BINARY), str(outer), 'a', 'b'],
                                                capture_output=True, text=True, timeout=20, cwd='/')
                        self.assertEqual(result.returncode, 0, result.stderr)
                        lines = result.stdout.splitlines()
                        self.assertEqual(lines[-3:], [str(root), 'a,b', 'ok'], result.stderr)

    def test_script_args(self):
        with tempfile.TemporaryDirectory() as directory:
            lib = Path(directory) / 'lib.cmdr'
            lib.write_text('def lib-args { () script-args }\nscript-args | join ,\n')
            tool = Path(directory) / 'tool.cmdr'
            tool.write_text(f'script-args | count\nscript-args | join ,\n'
                            f'load {quote(lib)} x "y z"\nlib-args | join ,\nscript-args | join ,\n')
            # Each script sees its own arguments; an empty argument is kept.
            result = subprocess.run([str(BINARY), str(tool), 'a', 'b c', ''],
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.stdout.splitlines(), ['3', 'a,b c,', 'x,y z', 'x,y z', 'a,b c,'],
                             result.stderr)
            result = subprocess.run([str(BINARY), str(tool)], capture_output=True,
                                    text=True, timeout=20)
            self.assertEqual(result.stdout.splitlines()[0], '0', result.stderr)
            # A def keeps its script's arguments after the script ends.
            result = self.run_input(f'load {quote(lib)} q\nlib-args\n')
            self.assertEqual(result.stdout, 'q\nq\n', result.stderr)

    def test_as(self):
        result = self.run_input(
            # as binds NAME for later lines and, like def, returns no value.
            "text hello | as greeting\n"
            "greeting | upper\n"
            "list a b | as xs 'Two letters'\n"
            "xs | count\n"
            "help xs\n"
            "help | filter 'as: hello' | count\n"
            # Constant and lexical: an earlier body keeps the value it saw.
            "def shout { () greeting | upper }\n"
            "text bye | as greeting\n"
            "greeting\n"
            "shout\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'HELLO\n2\nxs\nTwo letters\n1\n'
                                        'bye\nHELLO\n')
        errors = [
            ('as x', 'usage: as VALUE NAME'),
            ("text a | as 'a b'", "as: invalid name 'a b'"),
            ('text a | as def', 'as: cannot redefine def'),
            ('as { upper } f', 'as f: VALUE is a block; use def'),
            ('with x { (v) as $v inner }', 'as cannot run inside a block'),
            # The binding exists only after its line runs, and as returns nothing.
            ('text a | as y | y', 'unknown command: y'),
            ('text a | as y | upper', "command 'upper' received no pipeline value"),
        ]
        for source, error in errors:
            with self.subTest(source=source):
                self.run_line(source, error=error)
        result = self.run_input("text a | as y\ny extra\n")
        self.assertIn('y takes no arguments', result.stderr)
        # $NAME refers to a binding where no block declares NAME, resolved
        # where its line compiles.
        result = self.run_input(
            "text a.wav | as a\n"
            "text b.wav | as b\n"
            "list $a $b | join ,\n"
            "$a | upper\n"
            "list x | each { (a) text $a }\n"          # A parameter shadows a binding.
            "list x | each { (y) list $y $a | join + }\n"
            "def f { () text $a }\n"
            "text z | as a\n"
            "f\n"                                      # The def keeps the value it saw.
            "text $a '$a'\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'a.wav,b.wav\nA.WAV\nx\nx+a.wav\na.wav\nz $a\n')
        for source, error in [
            ('text q | as y | text $y', "invalid reference '$y': no enclosing block declares it, and no binding names it"),
            ('text $upper', "invalid reference '$upper': upper is a command, not a value"),
            ('text $a.', "invalid reference '$a.'"),
            ('text $a..b', "invalid reference '$a..b'"),
        ]:
            with self.subTest(source=source):
                self.run_line(source, error=error)
        # Modules export bindings, as Python modules export variables.
        with tempfile.TemporaryDirectory() as directory:
            lib = Path(directory).resolve()
            (lib / 'tones.cmdr').write_text("text 440 | as hz 'Concert A'\n")
            env = {**os.environ, 'CMDR_PATH': str(lib)}
            result = subprocess.run([str(BINARY)], input='import tones\ntones.hz\nhelp tones.hz\n'
                                    'from tones import hz as freq\nfreq | mul 2\n'
                                    'add $tones.hz $freq\n',
                                    capture_output=True, text=True, timeout=20, env=env)
            self.assertEqual(result.stdout, '440\ntones.hz\nConcert A\n880\n880\n', result.stderr)

    def test_import_extensions(self):
        # import NAME runs the extension's .cmdr module, which imports its C
        # commands from _NAME and re-exports them. Nothing is visible before.
        result = self.run_input(
            "import fs\n"
            "fs.exists /\n"
            "help fs.exists\n"
            "from fs import exists\n"
            "exists /\n"
            "from env import or as fallback\n"     # A definition in ext/env/env.cmdr.
            "fallback CMDR_NO_SUCH_VARIABLE none\n"
            "import num as n\n"
            "n.seq 1 2 | join ,\n"
            "n.range 3 | join ,\n"
            "import str\n"                         # A C command re-exported over a primitive's name.
            "str.repeat ab 2\n"
            "import re\n"                          # Re-exported over a primitive's name.
            "re.split a1b [0-9] | join +\n"
            "split a,b , | join +\n"
            "from re import split as split\n"      # An explicit as may shadow.
            "split a1b [0-9] | join +\n"
            "from fs import exists\n")             # The same binding again is fine.
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '/\nfs.exists PATH\nReturn PATH if it exists\n/\n'
                                        'none\n1,2\n1,2,3\nabab\na+b\na+b\na+b\n')
        for source, error in [
            ('fs.exists /', 'unknown command: fs.exists'),
            ('from fs import bogus', 'from fs import bogus: fs has no definition bogus'),
            ('from nosuch import x', 'from nosuch: not found'),
            ('from re import split', 'from re import split: split already exists; bind it with as'),
        ]:
            with self.subTest(source=source):
                result = self.run_input(source + '\n')
                self.assertEqual(result.returncode, 1)
                self.assertIn(error, result.stderr)
        # A built-in module wins over a file of the same name.
        with tempfile.TemporaryDirectory() as directory:
            lib = Path(directory).resolve()
            (lib / 'fs.cmdr').write_text('def exists { upper }\n')
            env = {**os.environ, 'CMDR_PATH': str(lib)}
            result = subprocess.run([str(BINARY)], input='import fs\nfs.exists /\n',
                                    capture_output=True, text=True, timeout=20, env=env)
            self.assertEqual(result.stdout, '/\n', result.stderr)

    def run_example(self, name, *args, **options):
        """Run examples/scripts/NAME.cmdr. Pass temporary directories: these scripts delete files."""
        return subprocess.run([str(BINARY), str(ROOT / 'examples' / 'scripts' / f'{name}.cmdr'), *map(str, args)],
                              capture_output=True, text=True, timeout=20, **options)

    def make_tree(self, root, *names):
        for name in names:
            path = root / name
            (path if name.endswith('/') else path.parent).mkdir(parents=True, exist_ok=True)
            if not name.endswith('/'):
                path.write_text('x\n')

    def test_example_rm_empty_dirs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'top'
            self.make_tree(root, 'a/b/c/', 'a/d/', 'k/f', 'k/e/', '.git/refs/', 'sub/.git/refs/', 'sp ace/x/')
            (root / 'link').symlink_to('k')
            result = self.run_example('rm-empty-dirs', root)
            self.assertEqual((result.returncode, result.stderr), (0, ''))
            self.assertEqual(sorted(str(p.relative_to(root)) for p in root.rglob('*')),
                             ['.git', '.git/refs', 'k', 'k/f', 'link', 'sub', 'sub/.git', 'sub/.git/refs'])
            # The directory itself stays, though it is empty.
            empty = Path(directory) / 'only' / 'empty'
            self.make_tree(empty, 'x/')
            self.assertEqual(self.run_example('rm-empty-dirs', cwd=empty).stdout, 'removing ./x\n')
            self.assertEqual(list(empty.iterdir()), [])

    def test_example_list_repos(self):
        with tempfile.TemporaryDirectory() as directory:
            root, db = Path(directory) / 'src', Path(directory) / 'repos.json'
            for name, url in [('a', 'https://example.com/x/my.lib.git'), ('b', 'git@example.com:b.git'),
                              ('c', 'https://example.com/no-suffix'), ('d', 'https://other.example.com/known.git')]:
                self.make_tree(root, f'{name}/.git/config')
                (root / name / '.git' / 'config').write_text(f'[remote "origin"]\n\turl = {url}\n\tfetch = +x\n')
            self.make_tree(root, 'plain/readme')
            db.write_text('{"known": "https://example.com/known.git"}')
            want = {'known': 'https://example.com/known.git', 'my.lib': 'https://example.com/x/my.lib.git',
                    'b': 'git@example.com:b.git'}
            for stored in [['storing: b', 'storing: my.lib'], []]:  # The second run finds nothing new.
                result = self.run_example('list-repos', '--db', db, root)
                self.assertEqual((result.returncode, sorted(result.stdout.splitlines())), (0, stored), result.stderr)
                self.assertEqual(json.loads(db.read_text()), want)
            db.unlink()
            self.assertEqual(self.run_example('list-repos', '--db', db, root).returncode, 0)
            self.assertEqual(json.loads(db.read_text())['known'], 'https://other.example.com/known.git')

    def test_example_clean(self):
        files = ['.DS_Store', '.git/HEAD', '.git/x.pyc', '__pycache__/m.pyc', '__pycache__/n', 'a.py', 'a.pyc', 's/b.py', 's/b.txt']
        git = ['.git/HEAD', '.git/x.pyc']
        def but(*names):
            return [f for f in files if f not in names]
        for args, answers, want in [
                ([], 'y\n', [*git, 'a.py', 's/b.py', 's/b.txt']),
                ([], 'n\n', files),
                (['.txt'], 'Y\n', but('s/b.txt')),
                (['-g', '*/b.*'], 'y\n', but('s/b.py', 's/b.txt')),
                (['-n', '.py'], 'y\n', [*git, 'a.py', 's/b.py']),  # s/ holds a .py file, so it stays.
                (['-n', '-g', '*.py', '*.txt'], 'y\n', [*git, 'a.py', 's/b.py', 's/b.txt']),
                (['.py', '.txt'], 'c\ny\nn\ny\n', but('a.py', 's/b.txt')),
                (['.py', '.txt'], 'c\ny\nq\n', but('a.py')),
                (['.none'], '', files)]:
            with self.subTest(args=args, answers=answers), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.make_tree(root, *files)
                result = self.run_example('clean', '-p', root, *args, input=answers)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(sorted(str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()), sorted(want))
        with tempfile.TemporaryDirectory() as directory:
            root, outside = Path(directory) / 'in', Path(directory) / 'out'
            self.make_tree(root, 'k')
            self.make_tree(outside, 'f')
            (root / 'dir.pyc').symlink_to(outside)
            (root / 'gone.pyc').symlink_to('nowhere')
            self.assertEqual(self.run_example('clean', '-p', root, input='').returncode, 1)  # No answer deletes nothing.
            self.assertEqual(len(list(root.iterdir())), 3)
            self.assertEqual(self.run_example('clean', '-p', root, input='y\n').returncode, 0)
            self.assertEqual([p.name for p in root.iterdir()], ['k'])  # Links go, and what they point to stays.
            self.assertTrue((outside / 'f').exists())
            for name in ['a.txt', 'a.py']:
                (root / name).write_bytes(b'one \r\n\ttwo\t\r\n\r\nlast')
            result = self.run_example('clean', '-e', '-p', root, '.txt', input='y\n')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / 'a.txt').read_bytes(), b'one\n\ttwo\n\nlast\n')
            self.assertEqual((root / 'a.py').read_bytes(), b'one \r\n\ttwo\t\r\n\r\nlast')

    def test_example_update(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            self.make_tree(root, 'src/one/.git/', 'src/two words/.git/', 'src/plain/', 'bin/', 'tmp/')
            # Stubs: nothing is updated or pulled. One file, as macOS is slow to start each new one.
            stub = root / 'tmp' / 'stub'
            stub.write_text('#!/bin/sh\nname=${0##*/}\necho $name "$@ in $PWD" >> "$LOG"\ncase "$FAIL" in *$name*) exit 3;; esac\n')
            stub.chmod(0o755)
            for name in ['brew', 'bun', 'rustup', 'uv', 'git']:
                (root / 'bin' / name).symlink_to(stub)
            log = root / 'log'
            def run(fail):
                log.write_text('')
                env = {'PATH': f'{root}/bin:/usr/bin:/bin', 'HOME': str(root), 'TMPDIR': str(root / 'tmp'),
                       'LOG': str(log), 'FAIL': fail}
                return self.run_example('update', root / 'src', env=env, cwd=root), log.read_text().splitlines()
            here = f' in {root}'
            rest = [f'bun upgrade{here}', f'rustup update{here}', f'git pull{here}/src/one', f'git pull{here}/src/two words',
                    f'uv tool upgrade --all{here}']
            result, ran = run('')
            self.assertEqual(ran, [f'brew update{here}', f'brew upgrade{here}', *rest])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(result.stdout.endswith('Done.\n'), result.stdout)
            # A failure does not stop later steps, and is named at the end.
            result, ran = run('brew uv')
            self.assertEqual(ran, [f'brew update{here}', *rest])
            self.assertEqual(result.returncode, 1)
            self.assertIn('Failed: Homebrew, uv tools', result.stderr)
            # So does a program that is not installed.
            (root / 'bin' / 'bun').unlink()
            result, ran = run('')
            self.assertEqual(ran, [f'brew update{here}', f'brew upgrade{here}', *rest[1:]])
            self.assertIn('Failed: Bun', result.stderr)

    def test_glob_matches_python(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ['a.c', '.h.c', 's/b.c', 's/t/c.c', 's/t/.u/d.c', '.g/e.c', 'od[d]*/f.c', 'od[d]*/s/g.c', 'sp ace/s/h.c']:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).touch()
            (root / 'empty').mkdir()
            patterns = ['**', '**/', '**/*', '**/*.c', '**/*/', '**/s/*.c', '**/s/**', '**/s/**/*.c', 's/**', 's/**/', 's/**/c.c',
                        './**/*.c', '*/**/*.c', '**/**/*.c', '**/**/', '**//b.c', '**/t/../b.c',
                        '**.c', 's**/*.c', '**/.*', '.*', '.*/*.c', '**/.*/*.c', '.g/**', 'a.c/**', 'nosuch/**', '../*/a.c',
                        f'{directory}/**/*.c', 'od[[]d]*/**/*.c', '**/[abc].c', '***/b.c']
            def cmdr(pattern):
                result = subprocess.run([str(BINARY), '-c', f"import glob\nimport json\nglob.glob '{pattern}' | each {{ json.str }}"],
                                        cwd=root, capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                return [json.loads(line) for line in result.stdout.splitlines() if line]
            for pattern in patterns:
                with self.subTest(pattern=pattern):
                    code = 'import glob, json, sys; print(json.dumps(sorted(set(glob.glob(sys.argv[1], recursive=True)))))'
                    want = subprocess.run([sys.executable, '-c', code, pattern], cwd=root, capture_output=True, text=True)
                    self.assertEqual(cmdr(pattern), json.loads(want.stdout))
            self.assertEqual(cmdr('**/**'), cmdr('**'))  # Python lists each directory twice, as s and s/.
            # Unlike Python, ** lists a link to a directory and does not follow it.
            (root / 's' / 'up').symlink_to('..')
            self.assertEqual(cmdr('s/**'), ['s/', 's/b.c', 's/t', 's/t/c.c', 's/up'])
            self.assertEqual(cmdr('s/up/s/**/*.c'), ['s/up/s/b.c', 's/up/s/t/c.c'])

    def test_import(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            app, lib, home = root / 'app', root / 'lib', root / 'home'
            for d in [app, lib / 'pkg', home / '.cmdr' / 'lib']:
                d.mkdir(parents=True)
            log = root / 'ran.log'
            (app / 'util.cmdr').write_text(
                f'def helper {{ upper }}\ndef shout {{ helper | text ! }}\n'
                f'def where {{ () script-dir }}\nappend x {quote(log)}\n')
            (lib / 'pkg' / '__init__.cmdr').write_text(
                'import inner\ndef twice { (x) inner.up $x | with { (y) text $y $y } }\n')
            (lib / 'pkg' / 'inner.cmdr').write_text('def up { upper }\n')
            (lib / 'pkg.cmdr').write_text('def twice { (x) text file }\n')
            (home / '.cmdr' / 'lib' / 'homemod.cmdr').write_text('def hi { () text home }\n')
            env = {**os.environ, 'CMDR_PATH': f'/nonexistent::{lib}', 'HOME': str(home)}
            def run(source, name='main.cmdr', cwd='/'):
                (app / name).write_text(source)
                return subprocess.run([str(BINARY), str(app / name)], capture_output=True,
                                      text=True, timeout=20, cwd=cwd, env=env)
            # The importer's directory first; the module runs once and prints nothing.
            result = run('import util\nimport util as u\nutil.shout hi\nu.shout hey\nutil.where\n')
            self.assertEqual(result.stdout.splitlines(), ['HI !', 'HEY !', str(app)], result.stderr)
            self.assertEqual(log.read_text(), 'x')
            # A package directory wins over NAME.cmdr; CMDR_PATH and ~/.cmdr/lib are searched.
            result = run('import pkg\npkg.twice ab\nimport homemod\nhomemod.hi\n')
            self.assertEqual(result.stdout.splitlines(), ['AB AB', 'home'], result.stderr)
            # The module's own names and imports stay inside it.
            for line, name in [('helper x', 'helper'), ('inner.up x', 'inner.up')]:
                with self.subTest(line=line):
                    result = run(f'import util\nimport pkg\n{line}\n')
                    self.assertIn(f'unknown command: {name}', result.stderr)
            result = run('import util\nhelp | filter util.\n')
            self.assertRegex(result.stdout, r'(?m)^util\.shout VALUE +def: helper \| text !$')
            # Errors; a failed import is not recorded, so it runs again.
            (app / 'loop.cmdr').write_text('import loop\n')
            (app / 'bad.cmdr').write_text('def ok { () text ok }\nbogus\n')
            result = subprocess.run([str(BINARY)], input='import loop\nimport bad\nimport bad\nimport nosuch\n',
                                    capture_output=True, text=True, timeout=20, cwd=app, env=env)
            self.assertIn('import loop: circular import', result.stderr)
            self.assertEqual(result.stderr.count('bad.cmdr:2: unknown command: bogus'), 2)
            self.assertIn(f'import nosuch: not found in .:/nonexistent:{lib}:{home}/.cmdr/lib', result.stderr)
        for source, message in [('import a.b', "invalid module name 'a.b'"),
                                ('import a/b', "invalid module name 'a/b'"),
                                ('import a as b.c', "invalid alias 'b.c'"),
                                ('import a b', 'usage: import NAME [as ALIAS]')]:
            with self.subTest(source=source):
                self.run_line(source, error=message)

    def test_defaults(self):
        cases = [
            # Omitted trailing arguments take their defaults; given ones replace them.
            ('def greet { (name greeting=hello) text $greeting $name }\ngreet bob\ngreet bob hi\n',
             'hello bob\nhi bob\n'),
            ('def greet { (name greeting=hello) text $greeting $name }\ntext bob | greet\n',
             'hello bob\n'),
            ('def three { (a b=1 c=2) text $a $b $c }\nthree x\nthree x y\nthree x y z\n',
             'x 1 2\nx y 2\nx y z\n'),
            ('def e { (a b="") list $a $b | join , }\ne x\n', 'x,\n'),
            ("def e { (a b='') list $a $b | join , }\ne x\n", 'x,\n'),
            ('def neg { (a b=-0.5) add $a $b }\nneg 1\n', '0.5\n'),
            # Blocks passed to commands take defaults too.
            ('list a b | each { (s mark=!) text $s $mark } | join ,\n', 'a !,b !\n'),
            ('list a b | each { (s mark=!) text $s $mark } ? | join ,\n', 'a ?,b ?\n'),
            ('text 3 | with { (n step=2) add $n $step }\n', '5\n'),
            ('list 1 2 3 | fold 0 { (acc x scale=10) mul $x $scale | add $acc }\n', '60\n'),
            # A nested block captures a default as it captures an argument.
            ('def mk { (y x=7) list a | each { (s) text $s $x $y } }\nmk q\n', 'a 7 q\n'),
        ]
        for source, expected in cases:
            with self.subTest(source=source):
                result = self.run_input(source)
                self.assertEqual(result.stdout, expected, result.stderr)
        errors = [
            ('def g { (a b=1) text $a $b }\ng\n', "command 'g' expects 1 to 2 arguments, got 0"),
            ('def g { (a b=1) text $a $b }\ng x y z\n', "command 'g' expects 1 to 2 arguments, got 3"),
            ('list a | each { (s m=!) text $s $m } x y\n', 'each: block takes 1 to 2 arguments, got 3'),
            # E2 still fails: a required parameter without input is an error, not a fallback.
            ('list 1 x | each { (n) try { (a b=1) add $a $b } $n }\n',
             'cmdr: try: block takes 1 to 2 arguments, got 0'),
            ('list a | each { (a b=1 c) text $a $b $c }\n', 'parameter $c has no default but follows one that does'),
            ('list a | each { (a=1) text $a }\n', 'parameter $a: the first parameter cannot have a default'),
            ('text 1 | try { (a=1 b=2) text $a $b } no\n', 'parameter $a: the first parameter cannot have a default'),
            ('list a | each { (a b=) text $a $b }\n', 'invalid default for $b'),
            ('list a | each { (a b="x y") text $a $b }\n', 'invalid default for $b'),
            ('list a | each { (a b=$a) text $a $b }\n', 'invalid default for $b'),
            ('list a | each { (a b={x}) text $a $b }\n', 'invalid default for $b'),
            ('list a | each { (a b=x"y") text $a $b }\n', 'invalid default for $b'),
            ('list a | each { (a b=1) text $a }\n', 'parameter $b is never used\n'),
        ]
        for source, message in errors:
            with self.subTest(source=source):
                result = self.run_input(source)
                self.assertIn(message, result.stderr)
                self.assertEqual(result.stdout, '')
        # The overview shows defaults as ...; help NAME shows them, also under a from alias.
        result = self.run_input('def r { (chain amount=50 tag="") text $chain $amount $tag }\nhelp | filter def:\nhelp r\n')
        self.assertRegex(result.stdout, r'(?m)^r CHAIN \.\.\. +def:')
        self.assertIn('r CHAIN [AMOUNT=50] [TAG=""]\ndef: (chain amount=50 tag="") text $chain $amount $tag\n', result.stdout)
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / 'm.cmdr').write_text('def r { (c a=50) text $c $a } "R"\n')
            result = subprocess.run([str(BINARY)], input='from m import r as rr\nrr x\nhelp | filter R\nhelp rr\n',
                                    capture_output=True, text=True, timeout=20, cwd=directory)
            self.assertEqual(result.stdout.splitlines()[0], 'x 50', result.stderr)
            self.assertRegex(result.stdout, r'(?m)^rr C \.\.\. +R$')
            self.assertIn('rr C [A=50]\nR\n', result.stdout)

    def test_from_import(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Path(directory).resolve()
            log = app / 'ran.log'
            (app / 'util.cmdr').write_text(
                f'def helper {{ upper }}\ndef shout {{ helper | text ! }}\n'
                f'def pair {{ (a b) text $a $b }}\ndef trim {{ (s) text trimmed $s }}\n'
                f'append x {quote(log)}\n')
            def run(source):
                (app / 'main.cmdr').write_text(source)
                return subprocess.run([str(BINARY), str(app / 'main.cmdr')], capture_output=True,
                                      text=True, timeout=20, cwd='/')
            # Names bind unqualified, or as ALIAS; the module runs once, shared with import.
            result = run('import util\nfrom util import shout pair as p\nfrom util import shout\n'
                         'shout hi\np a b\nutil.shout yo\n')
            self.assertEqual(result.stdout.splitlines(), ['HI !', 'a b', 'YO !'], result.stderr)
            self.assertEqual(log.read_text(), 'x')
            # Only the names listed bind; help shows each under its bound name.
            result = run('from util import pair as p\nshout x\n')
            self.assertIn('unknown command: shout', result.stderr)
            result = run('from util import pair as p\nhelp | filter def:\n')
            self.assertRegex(result.stdout, r'(?m)^p A B +def: \(a b\) text \$a \$b$')
            # An existing name is an error, and nothing in the statement binds;
            # as resolves it, and a later def may still shadow.
            # Piped stdin continues after an error, so shout x runs.
            result = subprocess.run([str(BINARY)], input='from util import shout trim\nshout x\n',
                                    capture_output=True, text=True, timeout=20, cwd=app)
            self.assertIn('from util import trim: trim already exists; bind it with as', result.stderr)
            self.assertIn('unknown command: shout', result.stderr)
            result = run('from util import trim as tr\ntr x\ntrim "  y  "\n')
            self.assertEqual(result.stdout.splitlines(), ['trimmed x', 'y'], result.stderr)
            result = run('def shout { lower }\nfrom util import shout\n')
            self.assertIn('shout already exists', result.stderr)
            result = run('from util import shout\ndef shout { lower }\nshout X\n')
            self.assertEqual(result.stdout, 'x\n', result.stderr)
            for source, message in [('from util import nope', 'from util import nope: util has no definition nope'),
                                    ('from util import shout shout', 'shout is bound twice'),
                                    ('from util import shout as s pair as s', 's is bound twice'),
                                    ('from nosuch import x', 'from nosuch: not found in'),
                                    ('from util import shout as a.b', "from util: invalid name 'a.b'"),
                                    ('from util import shout as def', 'from: cannot redefine def')]:
                with self.subTest(source=source):
                    self.assertIn(message, run(source).stderr)
        for source in ['from a', 'from a b c', 'from a import', 'from a import x as',
                       'from a import as']:
            with self.subTest(source=source):
                self.run_line(source, error='usage: from NAME import DEF [as ALIAS] ...')
        self.run_line('from a.b import c', error="from: invalid module name 'a.b'")

    @unittest.skipUnless(os.environ.get('CMDR_SCAN_BIN'), 'CMDR_SCAN_BIN is not set')
    def test_syntax_corpus(self):
        # tests/syntax/corpus.txt: cmdr's verdict on each case is its label, and
        # every editor grammar found agrees, byte for byte, with cmdr_scan.
        text = (ROOT / 'tests' / 'syntax' / 'corpus.txt').read_text()
        cases = [(m.group(1) == 'ok', m.group(2), m.group(3)) for m in re.finditer(
            r'^=== (ok|error): ([^\n]*)\n(.*?)(?=^===|\Z)', text, re.M | re.S)]
        self.assertGreater(len(cases), 20)
        grammar = ROOT / 'editors' / 'tree-sitter-cmdr'
        vim_groups = {'cmdrComment': '#', 'cmdrCommand': 'c', 'cmdrKeyword': 'c',
                      'cmdrPipe': '|', 'cmdrParam': 'p', 'cmdrSubDelim': '$',
                      'cmdrReference': 'r'}

        def compare(tool, name, source, got, want):
            for number, (line, g, w) in enumerate(zip(source.splitlines(), got, want), 1):
                with self.subTest(tool=tool, case=name, line=number):
                    pairs = [(a, b) for c, a, b in zip(line, g, w) if not c.isspace()]
                    self.assertEqual(''.join(a for a, _ in pairs), ''.join(b for _, b in pairs),
                                     f'{line!r}: {tool} gives {g!r}, cmdr_scan {w!r}')

        def tree_sitter_classes(path, source):
            import xml.etree.ElementTree as ET
            starts = [0] + [i + 1 for i, c in enumerate(source) if c == '\n']
            offset = lambda e, k: starts[int(e.get(k + 'row'))] + int(e.get(k + 'col'))
            classes = [None] * len(source)
            out = subprocess.run(['tree-sitter', 'parse', '-p', str(grammar), '--xml', str(path)],
                                 capture_output=True, text=True, timeout=60).stdout
            leaves = {'comment': '#', 'reference': 'r', 'identifier': 'p', 'number': 'w',
                      'raw_string': 'w', 'string': 'w', 'default': 'w'}
            for e in ET.fromstring(out).iter():
                if 'srow' not in e.attrib:
                    continue
                a, b = offset(e, 's'), offset(e, 'e')
                if e.tag == 'word':
                    classes[a:b] = ['c' if e.get('field') == 'command' else 'w'] * (b - a)
                elif e.tag in leaves:
                    classes[a:b] = [leaves[e.tag]] * (b - a)
                elif e.tag in ('block', 'parameters'):
                    classes[a] = classes[b - 1] = '{' if e.tag == 'block' else '('
                elif e.tag == 'sub_pipeline':
                    classes[a] = classes[a + 1] = classes[b - 1] = '$'
            classes = [k or ('|' if c == '|' else 'w') for k, c in zip(classes, source)]
            return [''.join(classes[a:a + len(line)]) for a, line in zip(starts, source.splitlines())]

        def vim_classes(path, directory):
            out = Path(directory) / f'{path.stem}.groups'
            dump = ('for l in range(1, line("$")) | call writefile([join(map(range(1, col([l, "$"]) - 1),'
                    ' {_, c -> synIDattr(synID(g:l, c, 1), "name")}), " ")], "' + str(out) + '", "a") | endfor')
            subprocess.run(['vim', '-Nu', 'NONE', '-es', '-i', 'NONE',
                            '--cmd', f'set rtp^={ROOT / "editors" / "vim"}', '-c', 'filetype on',
                            '-c', 'syntax on', '-c', f'e {path}', '-c', dump, '-c', 'qa!'],
                           timeout=20, check=True, stdin=subprocess.DEVNULL)
            rows = [row.split(' ') if row else [] for row in out.read_text().splitlines()]
            lines = path.read_text().splitlines()
            return [''.join(('(' if ch in '()' else '{') if g == 'cmdrBrace' else vim_groups.get(g, 'w')
                            for ch, g in zip(line, row)) for line, row in zip(lines, rows)]

        checked = []
        # Each case is its own process, so run a few at once.
        with tempfile.TemporaryDirectory() as directory, ThreadPoolExecutor(4) as pool:
            paths = []
            for i, (ok, name, source) in enumerate(cases):
                path = Path(directory) / f'{i:02}.cmdr'
                path.write_text(source)
                paths.append(path)
                result = subprocess.run([str(BINARY), '--fmt', str(path)], capture_output=True,
                                        text=True, timeout=20)
                with self.subTest(tool='cmdr', case=name):
                    self.assertEqual(result.returncode == 0, ok, result.stderr)
            want = [subprocess.run([os.environ['CMDR_SCAN_BIN'], str(p)], capture_output=True,
                                   text=True, timeout=20, check=True).stdout.splitlines()
                    for p in paths]
            if shutil.which('tree-sitter'):
                checked.append('tree-sitter')
                result = subprocess.run(['tree-sitter', 'parse', '-p', str(grammar), '-q',
                                         *map(str, paths)], capture_output=True, text=True, timeout=120)
                failed = {line.split('\t')[0] for line in result.stdout.splitlines() if '\t' in line}
                got = {path: pool.submit(tree_sitter_classes, path, source)
                       for (ok, _, source), path in zip(cases, paths) if ok and str(path) not in failed}
                for (ok, name, source), path, w in zip(cases, paths, want):
                    with self.subTest(tool='tree-sitter', case=name):
                        self.assertEqual(str(path) not in failed, ok)
                    if path in got:
                        compare('tree-sitter', name, source, got[path].result(), w)
            if shutil.which('vim'):
                checked.append('vim')
                got = {path: pool.submit(vim_classes, path, directory)
                       for (ok, _, _), path in zip(cases, paths) if ok}
                for (ok, name, source), path, w in zip(cases, paths, want):
                    if path in got:
                        compare('vim', name, source, got[path].result(), w)
        if not checked:
            self.skipTest('neither tree-sitter nor vim found')

    def test_syntax_files(self):
        editors = ROOT / 'editors'
        package = json.loads((editors / 'vscode' / 'package.json').read_text())
        grammar_path = editors / 'vscode' / package['contributes']['grammars'][0]['path']
        self.assertEqual(json.loads(grammar_path.read_text())['scopeName'], 'source.cmdr')
        json.loads((editors / 'vscode' / 'language-configuration.json').read_text())
        helix = tomllib.loads((editors / 'helix' / 'languages.toml').read_text())
        self.assertEqual(helix['language'][0]['file-types'], ['cmdr'])
        self.assertEqual(helix['grammar'][0]['name'], helix['language'][0]['grammar'])
        zed = tomllib.loads((editors / 'zed' / 'extension.toml').read_text())
        zed_language = tomllib.loads((editors / 'zed' / 'languages' / 'cmdr' / 'config.toml').read_text())
        self.assertIn(zed_language['grammar'], zed['grammars'])
        try:
            import yaml
        except ImportError:
            yaml = None
        if yaml:
            sublime = yaml.safe_load((editors / 'sublime' / 'Cmdr.sublime-syntax').read_text())
            self.assertEqual(sublime['scope'], 'source.cmdr')
        if not shutil.which('vim'):
            self.skipTest('vim not found')
        source = ("# note | x\n"
                  "def shout { (s) upper $s | text \"a\\tb\" 'x y' }\n"
                  "list 1 -2.5 a1 | each { gt 0 }\n"
                  "text a#b \\| c\n"
                  "num.seq 1 3 | re.replace x '(a)' '\\1' | str.pad-left 3 0\n"
                  "text $(upper (a)) $tones.hz $(take $x 3) $($n | length) | each { (_ y) text $y }\n"
                  # A comment may start a body and hides brackets to the line's end.
                  "each { # a } b\n"
                  "each { (x) # c ) }\n"
                  "text $( # d )\n"
                  "  upper x)\n"
                  # After '|', '#' is a command; a backslash before a newline is an error.
                  "text a | # e\n"
                  "text a \\\n")
        expected = [
            [('# note | x', 'cmdrComment')],
            [('def', 'cmdrKeyword'), ('shout', 'cmdrDefName'), ('s', 'cmdrParam'),
             ('upper', 'cmdrCommand'), ('$s', 'cmdrReference'), ('|', 'cmdrPipe'),
             ('text', 'cmdrCommand'), ('\\t', 'cmdrStringEscape'), ("'x y'", 'cmdrString'),
             ('}', 'cmdrBrace')],
            [('list', 'cmdrCommand'), ('1', 'cmdrNumber'), ('-2.5', 'cmdrNumber'),
             ('a1', ''), ('each', 'cmdrCommand'), ('gt', 'cmdrCommand'), ('0', 'cmdrNumber')],
            [('text', 'cmdrCommand'), ('a#b', ''), ('\\|', 'cmdrEscape'), ('c', '')],
            # Extension commands are hyphenated; single quotes keep backslashes.
            [('num.seq', 'cmdrCommand'), ('1', 'cmdrNumber'), ('re.replace', 'cmdrCommand'),
             ("'(a)'", 'cmdrString'), ("'\\1'", 'cmdrString'), ('str.pad-left', 'cmdrCommand'),
             ('3', 'cmdrNumber')],
            # A sub-pipeline: its first word is a command, and parentheses balance;
            # its plain text is in cmdrSub, which has no color.
            [('text', 'cmdrCommand'), ('$(', 'cmdrSubDelim'), ('upper', 'cmdrCommand'), ('(a)', 'cmdrSub'),
             (')', 'cmdrSubDelim'), ('$tones.hz', 'cmdrReference'), ('$(', 'cmdrSubDelim'),
             ('take', 'cmdrCommand'), ('$x', 'cmdrReference'), ('3', 'cmdrNumber'), (')', 'cmdrSubDelim'),
             ('$(', 'cmdrSubDelim'), ('$n', 'cmdrReference'), ('length', 'cmdrCommand'),
             (')', 'cmdrSubDelim'), ('each', 'cmdrCommand'), ('_', 'cmdrParam'), ('y', 'cmdrParam'),
             ('text', 'cmdrCommand'), ('$y', 'cmdrReference')],
            [('each', 'cmdrCommand'), ('{', 'cmdrBrace'), ('# a } b', 'cmdrComment')],
            [('each', 'cmdrCommand'), ('x', 'cmdrParam'), ('# c ) }', 'cmdrComment')],
            [('text', 'cmdrCommand'), ('$(', 'cmdrSubDelim'), ('# d )', 'cmdrComment')],
            [('upper', 'cmdrCommand'), (')', 'cmdrSubDelim')],
            [('text', 'cmdrCommand'), ('|', 'cmdrPipe'), ('#', 'cmdrCommand')],
            [('text', 'cmdrCommand'), ('\\', 'cmdrEscapeError')],
        ]
        with tempfile.TemporaryDirectory() as directory:
            sample, out = Path(directory) / 'sample.cmdr', Path(directory) / 'groups'
            sample.write_text(source)
            # One line per source line: each byte's syntax group, or '-'.
            dump = ('for l in range(1, line("$")) | call writefile([join(map(range(1, col([l, "$"]) - 1),'
                    ' {_, c -> synIDattr(synID(g:l, c, 1), "name")}), " ")], "' + str(out) + '", "a") | endfor')
            subprocess.run(['vim', '-Nu', 'NONE', '-es', '-i', 'NONE',
                            '--cmd', f'set rtp^={editors / "vim"}', '-c', 'filetype on',
                            '-c', 'syntax on', '-c', f'e {sample}', '-c', dump, '-c', 'qa!'],
                           timeout=20, check=True, stdin=subprocess.DEVNULL)
            groups = [line.split(' ') for line in out.read_text().splitlines()]
        self.assertEqual(len(groups), len(expected))
        for text, row, want in zip(source.splitlines(), groups, expected):
            start = 0  # Tokens are listed in order.
            for token, group in want:
                with self.subTest(line=text, token=token):
                    start = text.index(token, start)
                    self.assertEqual(set(row[start:start + len(token)]), {group})
                    start += len(token)

    @unittest.skipUnless(shutil.which('tree-sitter'), 'tree-sitter not found')
    def test_tree_sitter(self):
        editors = ROOT / 'editors'
        grammar = editors / 'tree-sitter-cmdr'
        # src/ is generated from grammar.js; Helix and Zed build from it.
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run(['tree-sitter', 'generate', '-o', directory], cwd=grammar,
                           check=True, capture_output=True, timeout=120)
            for name in ['grammar.json', 'node-types.json']:
                with self.subTest(file=name):
                    self.assertEqual((Path(directory) / name).read_text(),
                                     (grammar / 'src' / name).read_text(),
                                     'src/ is stale: run tree-sitter generate')
        result = subprocess.run(['tree-sitter', 'test'], cwd=grammar, capture_output=True,
                                text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # Every script in the repository parses without an ERROR or MISSING node.
        scripts = sorted(str(p) for p in ROOT.glob('**/*.cmdr')
                         if not {'build', 'thirdparty'} & set(p.relative_to(ROOT).parts))
        self.assertGreater(len(scripts), 20)
        result = subprocess.run(['tree-sitter', 'parse', '-p', str(grammar), '--quiet', *scripts],
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # The C parser rejects each of these lines; tree-sitter marks each as an
        # error, except where a token must be followed by a space, which its
        # regular-expression tokens cannot require.
        rejected = ['text {a', 'text $(a', 'text "a', "text 'a", 'text a\\', '| a', 'text a |',
                    'text a | | b', 'text $_', 'text $', 'text $1', 'text $1x', '$x upper',
                    '$(text a) b', '{ upper } x', 'each { (1x) upper }', 'each { (s }', 'text $()',
                    'list a | each { text x\nupper }', 'text $(text\na)', 'each { # note }',
                    'each { text a\\\n}']
        accepted = ['text {a}b', 'text $(text a)b', 'text $a.', 'text $a..b']
        with tempfile.TemporaryDirectory() as directory:
            paths = {}
            for n, line in enumerate(rejected + accepted):
                with self.subTest(line=line):
                    self.assertNotEqual(subprocess.run([str(BINARY), '-c', line], capture_output=True,
                                                       timeout=20).returncode, 0)
                paths[line] = Path(directory) / f'{n}.cmdr'
                paths[line].write_text(line + '\n')
            result = subprocess.run(['tree-sitter', 'parse', '-p', str(grammar), '--quiet',
                                     *map(str, paths.values())], capture_output=True, text=True, timeout=120)
            # One line per failing file: its path, padded, then a tab.
            reported = {line.split('\t')[0].strip() for line in result.stdout.splitlines()}
            failed = {line for line, path in paths.items() if str(path) in reported}
        self.assertEqual(failed, set(rejected))
        # The Helix and Zed copies of the highlight query differ only in their
        # header and, for Helix, its scope names; each compiles.
        queries = grammar / 'queries' / 'highlights.scm'
        body = queries.read_text().split('\n\n', 1)[1]
        helix_names = [('@function.call', '@function'), ('@number', '@constant.numeric'),
                       ('@string.escape', '@constant.character.escape')]
        helix_body = body
        for a, b in helix_names:
            helix_body = helix_body.replace(a, b)
        copies = [(editors / 'helix' / 'runtime' / 'queries' / 'cmdr' / 'highlights.scm', helix_body),
                  (editors / 'zed' / 'languages' / 'cmdr' / 'highlights.scm', body)]
        for path, want in copies:
            with self.subTest(query=str(path.relative_to(ROOT))):
                self.assertEqual(path.read_text().split('\n\n', 1)[1], want)
        for path in [queries] + [path for path, _ in copies]:
            with self.subTest(query=str(path.relative_to(ROOT))):
                result = subprocess.run(['tree-sitter', 'query', '-p', str(grammar), '--quiet', str(path),
                                         scripts[0]], capture_output=True, text=True, timeout=120)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_help_and_repl(self):
        result = self.run_line('help')
        table, modules, syntax = result.stdout.split('\n\n')
        # Each module in ext/ has a described row, and no private one shows.
        rows = [re.fullmatch(r'  ([a-z]\w*) +(\S.*)', line) for line in modules.splitlines()[1:]]
        self.assertTrue(all(rows), modules)
        self.assertLessEqual({p.name for p in (ROOT / 'ext').iterdir() if p.is_dir()}, {row[1] for row in rows})
        self.assertTrue(syntax.startswith('Syntax:\n'))
        lines = table.splitlines()
        rows = [re.fullmatch(r'(\S(?:.*?\S)?) {2,}(\S.*)', line) for line in lines]
        self.assertTrue(all(rows), result.stdout)
        self.assertEqual(len({row.start(2) for row in rows}), 1, result.stdout)
        self.assertEqual(rows[0].groups(), ('help [NAME]', "Show commands, or NAME's full usage and documentation"))
        # help NAME gives one command; an unknown name is an error.
        self.run_line('help map', expected='map LIST_OR_LINES COMMAND [ARG ...]\n'
                      'Apply a command to each item; COMMAND is looked up when map runs\n')
        # help MODULE lists its commands, without binding them, before or after import.
        for source in ['help fs', 'import fs\nhelp fs']:
            shown = self.run_input(source + '\n')
            self.assertEqual(shown.returncode, 0, shown.stderr)
            self.assertTrue(shown.stdout.startswith('import fs\nTest, inspect, list'), shown.stdout)
            self.assertRegex(shown.stdout, r'(?m)^fs\.dirs \S+ +\S')
        self.assertEqual(self.run_input('help time | take 0\nimport time\ntime.today | length\n').stdout, '\n10\n')
        self.assertIn('unknown command: fs.dirs', self.run_input('help fs | count\nfs.dirs .\n').stderr)
        self.run_line('def fs { upper } "Mine"\nhelp fs', 'fs VALUE\nMine\n')  # A command wins.
        self.run_line('help nope', error='help: unknown command: nope')
        self.run_line('help a b', error='usage: help [NAME]')
        self.assertIn(('map LIST_OR_LINES COMMAND [ARG ...]',
                       'Apply a command to each item; COMMAND is looked up when map runs'), [row.groups() for row in rows])
        names = [line.split()[0] for line in lines]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue({'map', 'files', 'list', 'take', 'append', 'write', 'try', 'def'} <= set(names))
        self.run_line('help | filter "map LIST" | count', '1\n')
        self.run_line('help | head 1 | take 4', 'help\n')
        result = subprocess.run([str(BINARY)], input='run cat\ntext next\n',
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '\nnext\n')
        # Empty and whitespace-only lines are silent successes.
        result = subprocess.run([str(BINARY)], input='run cat\n\n   \ntext next\n',
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '\nnext\n')
        # Lines starting with '#' are comments; '#' elsewhere is literal.
        result = subprocess.run([str(BINARY)], input='# note\n  # indented\ntext a#b "#"\n',
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'a#b #\n')
        # A comment runs to its line's end, brackets included.
        self.run_line("try { ()\n  # skipped }\n} x", '')
        self.run_line("try { () # skipped } x", error="unclosed '{'")
        # quit ends only the interactive REPL.
        result = self.run_input('quit\ntext after\n')
        self.assertEqual(result.returncode, 1)
        self.assertIn('unknown command: quit', result.stderr)
        self.assertEqual(result.stdout, 'after\n')

    def pty_session(self, chunks, home, term='xterm', args=()):
        """Type each chunk into an interactive cmdr once it waits for input, as
        a person would; return its exit status and output. A chunk (MARKER,
        KEYS) is typed once MARKER is output, while a command runs."""
        import fcntl
        import pty
        import select
        import struct
        import termios
        import time
        editor = os.environ.get('CMDR_EDITOR') == '1'
        pid, fd = pty.fork()
        if pid == 0:
            # A real size, before cmdr starts, so linenoise need not query the cursor position.
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack('HHHH', 24, 80, 0, 0))
            os.environ.update(HOME=str(home), TERM=term)
            os.execv(str(BINARY), [str(BINARY), *args])
        # linenoise enables bracketed paste once raw mode is on, which drops
        # earlier input; plain reads accept typing ahead.
        ready = b"\x1b[?2004h" if editor and term != 'dumb' else b"> "
        out, sent, typed, deadline = b"", 0, 0, time.time() + 10
        while True:
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                break
            if time.time() > deadline:
                os.kill(pid, 9)
                os.waitpid(pid, 0)
                self.fail(f"REPL did not exit; output: {out!r}")
            if sent < len(chunks):
                marker, keys = chunks[sent] if isinstance(chunks[sent], tuple) else (None, chunks[sent])
                if marker in out if marker else out.count(ready) > typed:
                    os.write(fd, keys)
                    sent += 1
                    typed += not marker
            if select.select([fd], [], [], 0.02)[0]:
                try:
                    out += os.read(fd, 65536)
                except OSError:
                    pass
        os.close(fd)
        return os.waitstatus_to_exitcode(status), out

    def assert_gone(self, pid):
        """Fail, and stop it, if process pid still runs 2 s after cmdr exits."""
        # A signalled process dies when next scheduled, and an orphan's zombie
        # lasts until init reaps it; both pass kill(pid, 0).
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.02)
        os.kill(pid, 9)
        self.fail(f"process {pid} outlived cmdr")

    # A program that ignores SIGINT, so only cmdr can stop it. It writes its
    # pid, then a marker split by quotes, so an echoed command line lacks it.
    STUBBORN = ("run sh -c 'echo $$ > {pid}; echo sta\"\"rted >&2; "
                "trap \"\" INT; exec sleep 30'")

    def test_interrupt_script(self):
        # Ctrl-C stops the program, even one ignoring SIGINT, and cmdr exits
        # by SIGINT, so a calling shell stops too.
        with tempfile.TemporaryDirectory() as directory:
            pidfile = Path(directory) / 'pid'
            script = Path(directory) / 'script.cmdr'
            script.write_text(self.STUBBORN.format(pid=pidfile) + "\ntext unreachable\n")
            proc = subprocess.Popen([str(BINARY), str(script)], stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, start_new_session=True)
            deadline = time.time() + 10
            while not pidfile.exists() or not pidfile.read_text().strip():
                self.assertLess(time.time(), deadline, "program did not start")
                time.sleep(0.02)
            os.killpg(proc.pid, signal.SIGINT)
            out, err = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, -signal.SIGINT, err)
            self.assertIn(f'{script}:1: run sh: interrupted', err)
            self.assertNotIn('unreachable', out)
            self.assert_gone(int(pidfile.read_text()))

    def test_terminate(self):
        # SIGTERM stops the program as Ctrl-C does, so run-with's timeout on a
        # cmdr script cannot leave the script's program running.
        with tempfile.TemporaryDirectory() as directory:
            pidfile = Path(directory) / 'pid'
            proc = subprocess.Popen([str(BINARY), '-c', self.STUBBORN.format(pid=pidfile)],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            deadline = time.time() + 10
            while not pidfile.exists() or not pidfile.read_text().strip():
                self.assertLess(time.time(), deadline, "program did not start")
                time.sleep(0.02)
            proc.send_signal(signal.SIGTERM)
            out, err = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, -signal.SIGTERM, err)
            self.assertIn('run sh: interrupted', err)
            self.assert_gone(int(pidfile.read_text()))

    def test_interrupt_repl(self):
        # Ctrl-C while a line runs exits the REPL by SIGINT, stopping its
        # program, and keeps the history. Inside try, a loop stops the same way.
        with tempfile.TemporaryDirectory() as home:
            pidfile = Path(home) / 'pid'
            run = self.STUBBORN.format(pid=pidfile)
            code, out = self.pty_session(
                [b"text before\r", run.encode() + b"\r", (b"started", b"\x03"),
                 b"text unreachable\r"], home)
            self.assertEqual(code, -2, out)
            self.assertIn(b"run sh: interrupted", out)
            self.assertNotIn(b"\nunreachable", out)
            self.assert_gone(int(pidfile.read_text()))
            if os.environ.get('CMDR_EDITOR') == '1':  # History needs the editor.
                history = (Path(home) / '.cmdr_history').read_text().splitlines()
                self.assertEqual(history, ['text before', run])
            loop = (b"run sh -c 'echo loo\"\"ping >&2' | length | with { (n) try { () "
                    b"num.seq 1 100000 | each { (i) num.seq $n 1000 | push $i | count } | count } caught }\r")
            code, out = self.pty_session([b"import num\r", loop, (b"looping", b"\x03")], home)
            self.assertEqual(code, -2, out)
            self.assertIn(b"interrupted", out)
            self.assertNotIn(b"\ncaught", out)

    def test_quit_and_exit(self):
        # Terminals send \r for Enter; this also checks that Enter does not
        # crash the editor (see the C_EXTENSIONS note in CMakeLists.txt).
        for word in [b"quit", b"  exit "]:
            with self.subTest(word=word), tempfile.TemporaryDirectory() as home:
                code, out = self.pty_session([b"text hi\r", word + b"\r"], home)
                self.assertEqual(code, 0, out)
                self.assertIn(b"hi\r\n", out)

    @unittest.skipUnless(os.environ.get('CMDR_EDITOR') == '1', 'built without the editor')
    def test_editor_plain_terminal(self):
        # linenoise prints the prompt as is here, so it must carry no color.
        with tempfile.TemporaryDirectory() as home:
            code, out = self.pty_session([b"text hi\r", b"quit\r"], home, term='dumb')
            self.assertEqual(code, 0, out)
            self.assertIn(b"cmdr> ", out)
            self.assertNotIn(b"\x1b[", out)

    @unittest.skipUnless(os.environ.get('CMDR_EDITOR') == '1', 'built without the editor')
    def test_editor_paste(self):
        with tempfile.TemporaryDirectory() as home:
            keys = [b"\x1b[200~text a\rtext b\x1b[201~\r",   # Bracketed paste, two lines.
                    b"\x1b[200~text c |\rupper\r\x1b[201~\r",  # Ends in a newline.
                    b"\x1b[200~list z y\r| sort\r| join +\x1b[201~\r",  # '|' starts lines.
                    # Typed ahead, unbracketed. quit is in the same chunk: the
                    # harness sends a chunk per read, and these lines are three.
                    b"text d\rtext e\rquit\r"]
            code, out = self.pty_session(keys, home)
            self.assertEqual(code, 0, out)
            self.assertIn(b"\x1b[92mcmdr>\x1b[0m ", out)  # The light green prompt.
            out = re.sub(rb'\x1b\[[0-9;]*m', b'', out)
            # Each pasted line is echoed after its prompt and runs on its own.
            self.assertIn(b"cmdr> text a\r\na\r\ncmdr> text b\r\nb\r\n", out)
            self.assertIn(b"cmdr> text c |\r\n...> upper\r\nC\r\n", out)
            self.assertIn(b"cmdr> list z y\r\n...> | sort\r\n...> | join +\r\ny+z\r\n", out)
            self.assertIn(b"\nd\r\n", out)
            self.assertIn(b"\ne\r\n", out)
            self.assertNotIn(b"\x1b[31m[...", out)  # The paste placeholder is not an error.
            history = (Path(home) / '.cmdr_history').read_text().splitlines()
            self.assertEqual(history, ['text a', 'text b', 'text c | upper', 'list z y | sort | join +', 'text d', 'text e'])

    @unittest.skipUnless(os.environ.get('CMDR_EDITOR') == '1', 'built without the editor')
    def test_editor(self):
        with tempfile.TemporaryDirectory() as home:
            keys = [b"tex\t a\r",               # Tab completes a command name.
                    b"text b |\r", b"  upper\r",   # A continued pipeline.
                    b"list f | each {\r", b"  upper\r", b"}\r",  # An open block continues.
                    b"list g | each { # note\r", b"  upper\r", b"}\r",  # Not in history.
                    b"text c |\r", b"\x03",        # Ctrl-C drops the unfinished pipeline.
                    b"text d\r",
                    b"\x1b[A\r",                  # Up recalls the previous line.
                    b"bogus x\x03",               # Unknown command, drawn in red.
                    b"quit\r"]
            code, out = self.pty_session(keys, home)
            self.assertEqual(code, 0, out)
            self.assertIn(b"\na\r\n", out)
            self.assertIn(b"\nB\r\n", out)
            self.assertRegex(out, rb"\.\.\.> \}[^\n]*\nF\r\n")
            self.assertEqual(out.count(b"\nd\r\n"), 2, out)
            self.assertNotIn(b"c d", out)
            self.assertIn(b"\x1b[34mtext", out)
            self.assertIn(b"\x1b[31mbogus", out)
            history = (Path(home) / '.cmdr_history').read_text().splitlines()
            # A continued pipeline is one entry. A repeat of the previous entry
            # and quit are not stored.
            self.assertEqual(history, ['text a', 'text b |   upper', 'list f | each {   upper }',
                                       'list g | each {          upper }', 'text d'])
            self.assertFalse((Path(home) / '.cmdr_history.tmp').exists())

    @unittest.skipUnless(os.environ.get('CMDR_EDITOR') == '1', 'built without the editor')
    def test_editor_sub_pipeline(self):
        # $( and its ) are punctuation, and the word after $( is a command.
        with tempfile.TemporaryDirectory() as home:
            code, out = self.pty_session([b"text $(upper (a)) b\r", b"quit\r"], home)
            self.assertEqual(code, 0, out)
            self.assertIn(b"\n(A) b\r\n", out)
            self.assertIn(b"\x1b[33m$(\x1b[34mupper\x1b[0m (a)\x1b[33m)\x1b[0m b", out)

    @unittest.skipUnless(os.environ.get('CMDR_EDITOR') == '1', 'built without the editor')
    def test_editor_bindings(self):
        # Names that as binds are bold magenta where bound and where used.
        with tempfile.TemporaryDirectory() as home:
            keys = [b"text 440 | as hz\r", b"as 5 five\r", b"hz | mul 2\r", b"let 5 n | as $n six\r",
                    b"def as { (x y) text $x $y }\r", b"text a | as b\r", b"quit\r"]
            code, out = self.pty_session(keys, home)
            self.assertEqual(code, 0, out)
            self.assertIn(b"\n880\r\n", out)
            self.assertIn(b"\na b\r\n", out)
            self.assertIn(b"as\x1b[0m \x1b[1;35mhz", out)           # Piped: NAME is the first argument.
            self.assertIn(b"as\x1b[0m 5 \x1b[1;35mfive", out)       # Direct: NAME is the second.
            self.assertIn(b" \x1b[1;35msix", out)                   # Direct after let, which passes nothing on.
            self.assertIn(b"\x1b[1;35mhz\x1b[0m \x1b[33m|", out)    # A use.
            self.assertNotIn(b"\x1b[1;35mb", out)                    # A def that shadows as binds nothing.

    @unittest.skipUnless(os.environ.get('CMDR_EDITOR') == '1', 'built without the editor')
    def test_editor_history_save_failure(self):
        with tempfile.TemporaryDirectory() as home:
            history = Path(home) / '.cmdr_history'
            history.write_text('text old\n')
            saving = Path(home) / '.cmdr_history.tmp'
            # The save cannot open the copy; then it opens it, but writes fail.
            setups = [saving.mkdir]
            if os.path.exists('/dev/full'):
                setups.append(lambda: saving.symlink_to('/dev/full'))
            for setup in setups:
                if saving.is_dir():
                    saving.rmdir()
                setup()
                code, out = self.pty_session([b"text new\r", b"quit\r"], home)
                self.assertEqual(code, 0, out)
                self.assertIn(b"cannot save history", out)
                self.assertEqual(history.read_text(), 'text old\n')


if __name__ == '__main__':
    unittest.main()
