# cmdr

`cmdr` is a small, checked command language in C, for host programs and coding agents. A line is a pipeline of commands over text and lists, checked before any of it runs, with explicit effects. It has a REPL, runs scripts, and embeds in a C program.

```text
cmdr> text "hello world" | upper | write greeting.txt
HELLO WORLD
cmdr> read greeting.txt | lower
hello world
cmdr> read greeting.txt | split " " | each { (w) lower $w } | join -
hello-world
cmdr> def dashed { (s sep=-) split $s " " | each { (w) lower $w } | join $sep }
cmdr> read greeting.txt | dashed +
hello+world
```

Pipelines look like Unix pipes. They differ in five ways:

- `|` passes a value, text or a list, as the next command's first argument. Numbers are text that arithmetic commands parse. [`dict`](docs/dict.md) makes a dict of text keys and any values. `$(...)` computes an argument in place. Values are never re-parsed: no word splitting, globbing, or implicit shell.

- Blocks, `{ (a b) ... }`, pass code as values, with lexical scope and captured values. `each`, `keep`, `fold`, `try`, and `retry` take blocks, so loops and error handling stay inside the pipeline.

- Syntax, command names, references, and argument counts, a block's included, are checked before any stage runs. A typo fails the line before an earlier stage writes a file. The exceptions are `map`'s COMMAND inside a block, looked up when `map` runs, and a block passed as a value.

- `--errors json` reports each failure's kind, position, command, and usage, so a program or coding agent can correct its line.

- Predicates mismatch rather than fail. A test composes mid-pipeline, and `if`, `keep`, and `or` tell a mismatch from an error. A Unix exit status conflates the two.

- Effects are explicit. Programs run only through `run` and its variants. `run` fails the stage on a nonzero exit status; `run-with` returns the status as data.

The language also has `def`, which names a command; `as`, which names a value; `if`/`elif`/`else`; and modules, loaded with `import` and `from`. Extensions add C commands as modules. Where Python has a counterpart, cmdr follows it: `import`, `random`, `shlex`, `str.format`.

Start with [Quick start](#quick-start), then [The language](#the-language).

[docs/stability.md](docs/stability.md) states what 1.x releases keep stable.

## Quick start

cmdr needs a C11 compiler and CMake 3.16 or later, on Linux or macOS. Make is an optional frontend for the same CMake build.

```sh
make
./build/cmdr
```

Run code in three ways:

- `./build/cmdr` starts the REPL. `help` lists the commands; `quit`, `exit`, or Ctrl-D leaves. `quit` works only on a terminal.

- `./build/cmdr FILE [ARG ...]` runs a script.

- `./build/cmdr -c 'PIPELINE'` runs one pipeline, or several lines.

## The language

### Pipelines

`a | b x` evaluates `a`, then calls `b` with the returned value followed by `x`. The value stays one argument, even when it contains spaces, newlines, or pipes.

A command returns text, a list, or no value. No value cannot feed another command; this fails when the stage runs.

The REPL prints text as is, and each list item followed by a newline. A list item that is a list prints its own items the same way. Text that does not end in a newline, and an empty list, get one. So `list`, `list ""`, and `text ""` each print one empty line, and `list $(list a b) c` prints `a`, `b`, an empty line, and `c`.

```text
cmdr> text "pear,apple,pear" | split , | sort | uniq | join ", "
apple, pear
cmdr> add 2 3 | mul 4 | sub 1
19
```

Syntax, command names, and argument counts are checked for the whole pipeline before any command runs. That includes how many a block written in the line receives: `text x | write f | each { (a b) concat $a $b }` writes nothing. A block passed as a value, such as a def's `$b`, is checked when the command that calls it runs. Effects from earlier stages remain if a later stage fails.

List commands accept lists or newline-separated text; in text, a final newline ends the last item. `sort`, `sort-n`, `uniq`, `head`, `tail`, `filter`, and `keep` return text for text input and lists for lists, so `read app.log | filter ERROR | upper` works. `lines`, `split`, `map`, `each`, `list`, and `files` return lists. Text commands reject lists; use `map` per item or `join` first.

### Words and lines

- Whitespace separates arguments.

- Single and double quotes preserve spaces and pipes, including empty arguments (`""`).

- Outside quotes, a backslash escapes the next character: `a\|b` is `a|b`. Inside double quotes, `\n` and `\t` are a newline and a tab, and `\\`, `\"`, and `\$` are the character alone. Before any other character the backslash stays, as in Python, so `"\.py$"` is the regex it looks like. Single quotes keep every backslash. A backslash before a line break or at the end of the text is an error, `unfinished escape`. There is no line continuation by backslash.

- A line break ends a command. `;` is text, not a separator.

- `$name` is a reference. Quote or escape `$` and braces for literal text; `a$x` is literal.

- References and sub-pipelines substitute values, never text to parse again. There is no globbing, word splitting, redirection, or implicit shell.

- `#` starts a comment at the start of a line, after indentation, and directly after `{`, a block's `(params)` on the same line, or `$(`. A `#!/usr/bin/env cmdr` shebang is a comment. `#` elsewhere is text: `text a #b` prints `a #b`, and `list a | # x` calls a command named `#`.

- A comment runs to the end of its line and hides quotes and brackets there. So `{ # note }` on one line leaves the block open.

- A NUL byte in source is an error, `NUL byte`.

- A pipeline continues on the next line if a line ends with an unescaped `|`, or if the next line starts with `|`. Blank and comment lines between are skipped:

    ```text
    read manifest.txt
    | lines
    # Skip blank lines.
    | compact
    ```

- A leading `|` needs cmdr to see the next line before it runs this one. Scripts, `-c`, `import`, `load`, `--check`, `--fmt`, and text pasted into the REPL can. Lines typed one at a time, and piped stdin, run as they arrive, so there only a trailing `|` continues.

- A block or sub-pipeline may span lines. Inside one, a line break goes next to `|` or the brackets: after `{`, its parameters, or `$(`, before or after `|`, and before `}` or `)`. A break anywhere else is an error, so a missing `|` cannot turn the next stage into arguments. Comment and blank lines inside are skipped.

    ```text
    def shout { (s)
        # Upper case, then emphasis.
        upper $s
        | concat !
    }
    ```

- Quotes cannot span lines. Write a newline as `\n`.

- Indentation has no meaning; a `|` belongs to the innermost open block.

- `cmdr --fmt` puts each pipeline, block, and sub-pipeline on one line if it fits in 100 columns and holds no comment. It breaks the others one stage per line: each `|` starts a line under the first stage, and `}` or `)` aligns with the line that opened it, as above.

### Sub-pipelines

`$(PIPELINE)` is an argument whose value is PIPELINE's result.

- It runs when its stage runs, before the command, left to right among the arguments.

- It receives no input.

- Its names mean what they would beside it, and it is checked with its line.

- Its result is one argument, even a list.

```text
cmdr> text notes.txt has $(read notes.txt | lines | count) lines and $(read notes.txt | length) bytes
notes.txt has 3 lines and 14 bytes
```

Each `$(...)` runs again where it appears. When a value is needed twice, name it once with `as` or `with`:

```text
cmdr> read notes.txt | as notes
cmdr> text notes.txt has $($notes | lines | count) lines and $($notes | length) bytes
notes.txt has 3 lines and 14 bytes
```

Keep the main flow of data as stages, and keep effects out of arguments. Unquoted parentheses inside a sub-pipeline balance, so `$(text (a))` keeps its parentheses. Inside a block in a sub-pipeline, `)` is text. A sub-pipeline cannot be a command name.

Blocks and sub-pipelines nest at most 127 deep, counted together; deeper is an error, `blocks and sub-pipelines nested too deeply`. Plain parentheses do not count.

### Blocks and definitions

```text
cmdr> def wrap { (x d) text $d $x $d }
cmdr> list a b | map wrap - | join ,
- a -,- b -
cmdr> def clean-or { (s fallback) trim $s | or { nonempty | upper } $fallback }
cmdr> text '   ' | clean-or none
none
cmdr> def without { (xs v) keep $xs { not { equals $v } } }
cmdr> list a b c | without b | join ,
a,c
```

`{ ... }` is a block: a pipeline passed as a value. Its syntax, command names, and references are checked with the enclosing line, before any stage runs.

- `{ (a b) ... }` declares parameters, referenced as `$a` and `$b`. A block takes exactly the arguments it declares. `{ ... }` takes one input, received by pipe; `{ () ... }` ignores what it is given, so `with { () ... }` runs a next step whatever the last returned. As a command, `def f { () ... }` takes no arguments, and giving one is an error. A name declared twice in one list is an error, `parameter $x is declared twice`.

- Declared parameters appear only where named, and each must be used. Only `{ ... }` pipes its input into its first stage, so a block can start from something else: `{ (w) read app.log | contains $w }`.

- `_` declares a parameter the block ignores, to reach one after it: `fold 0 { (_ x) $x }` returns the last item. It may repeat, needs no use, and cannot be referenced or have a default. It still takes its argument, so `{ (_ x) ... }` takes two. Use it for an argument the caller passes regardless, not to silence the error about a parameter you meant to use.

- A parameter after the first may have a default: `{ (chain amount=50) ... }`. A call may omit it, and parameters after it need defaults too. A default is one word without spaces, quotes, or `)`, or `""` or `''` for empty text.

- Each later stage receives the previous result first. A stage that is a lone `$name` makes that value the result.

- Names are lexical. A nested block sees the names of enclosing blocks, and an inner name shadows an outer one. A block keeps the values it captured.

- Top-level lines bind command names. `as` or `def` while a block runs is an error, however it is reached: `as cannot run inside a block; bind names at the top level`. A module imported from a block still binds its names.

- A reference substitutes a value: a list stays one argument. Unquoted braces inside a block must balance.

```text
cmdr> def greet { (name greeting=hello) text $greeting $name }
cmdr> greet bob
hello bob
cmdr> greet bob hi
hi bob
```

`each`, `keep`, `not`, `with`, `fold`, `if`, `try`, `or`, `check`, `repeat`, and `retry` take blocks. Extra arguments follow the item: `list a b c | keep { (s v) not $s { equals $v } } b`. `repeat` and `retry` pass only the extra arguments, so a block that needs no counter declares none: `repeat 3 { () text x }`.

**`def NAME BLOCK [DOC]`** defines a command for the rest of the session.

- `help` shows DOC, or the body if DOC is absent. The `help` overview shows defaulted parameters as `...`, and `help NAME` shows each as `[AMOUNT=50]`.

- Definitions are lexical: a body uses the commands that existed when it was defined, and a body that names its own command calls the one it shadows.

- A definition may shadow any command except `def`.

- Errors from a body are prefixed with its name: `outer: inner: equals: ...`. A mismatch from a def called on the line also shows the call's arguments: `ends-with ar bar: ge: 2 is not at least 3`.

**`as VALUE NAME [DOC]`** binds VALUE to NAME. NAME becomes a command of no arguments that returns VALUE, as a Python assignment names a value. Like `def`, `as` returns no value, so it ends its pipeline and prints nothing:

```text
cmdr> text 440 | as hz "Concert A"
cmdr> hz | mul 2
880
```

- A binding follows `def`'s rules. Later lines see NAME; the line that binds it does not.

- A definition keeps the value it saw, and binding NAME again shadows it.

- VALUE is constant and cannot be a block; use `def` for code.

- A module exports a binding as MODULE.NAME.

**`let VALUE NAME`** names a value inside one pipeline or block. Later stages, nested blocks, and `$(...)` refer to `$NAME`:

```text
cmdr> def average { (xs) count $xs | let n | sum $xs | div $n }
cmdr> list 3 4 | average
3.5
```

- `let` passes nothing on. The next stage receives only the arguments written in it, as the first stage does: `let 10 a | add 2 3 | mul $a` gives `50`. To carry on with VALUE, write `let n | $n | ...`.

- NAME must be used, and is unknown outside its pipeline or block. `as` names a value for later lines.

- `let` replaces `with { (n) ... }` around the rest of a block, without the nesting.

**`$NAME`** refers to a binding where no enclosing block declares NAME, so a binding can be an argument. A plain NAME there is the word itself:

```text
cmdr> text a.wav | as a
cmdr> text b.wav | as b
cmdr> list $a $b | join ,
a.wav,b.wav
cmdr> list a b | join ,
a,b
```

A block's parameter shadows a binding of the same name. `$MODULE.NAME` refers to a module's binding. `$upper` is an error, since `upper` is a command, not a value.

### Control flow

**Predicates** return their input when they hold, so they compose mid-pipeline: `nonempty`, `equals`, `contains`, `matches`, and `lt`, `gt`, `le`, `ge`. When a predicate does not hold, it fails with a mismatch.

- `keep`, `not`, `if`, `or`, and `check` treat a mismatch as false, and let other failures through as errors.

- `try` and `retry` catch a mismatch like any failure.

- Empty text and `"0"` are not false.

**`if [VALUE] COND THEN [elif COND THEN ...] [else ELSE]`** runs one branch. Each COND runs with VALUE in turn; the THEN of the first that holds runs with VALUE, and if none holds, ELSE does.

- Only the chosen branch runs, so it may fail or have effects that the others must not.

- An error in a COND propagates, unlike `try`.

- Without `else`, the last mismatch is the result, so `if` also works as a guard inside `keep`.

- `elif` and `else` are words that count only after a THEN.

```text
cmdr> text b | if { equals a } { () text A } elif { equals b } { () text B } else { () text C }
B
cmdr> list 3 12 7 | keep { if { gt 5 } { (n) lt $n 10 } }
7
```

**`try [INPUT] BLOCK FALLBACK`** returns the block's result, or FALLBACK if the block fails at run time. Its arity is checked first, so a typo or a missing input is an error, not a fallback. A FALLBACK block is a handler: it receives the error message, as Python's `except E as e` binds it, and its result is `try`'s.

```text
cmdr> list notes.txt missing.txt | each { try { read } "" } | map length
14
0
cmdr> try { () read config.txt } { (e) concat "no config: " $e }
no config: read config.txt: No such file or directory
```

**`or [INPUT] BLOCK FALLBACK`** is `try` for predicates: only a mismatch selects FALLBACK, and errors propagate. A FALLBACK block is called with the mismatch message, as `try` calls its handler: `or '' { nonempty } { (m) concat 'empty: ' $m }` gives `empty: nonempty: empty text`. **`check [INPUT] BLOCK MESSAGE`** replaces a mismatch's message, so a composed predicate can report `b is not a` instead of the commands it is built from.

**`retry N [every SECONDS] BLOCK [ARG ...]`** calls its block until a call succeeds, at most N times, and returns that result. If all fail, it fails with the last failure, a mismatch kept as one. `every SECONDS` waits between attempts, since a block's stages pipe into each other and cannot wait themselves. Ctrl-C ends the wait.

```text
cmdr> retry 30 every 1 { () run curl -sf http://localhost:8080/health }
```

**`fail MESSAGE`** fails with MESSAGE. It is an error, so `or`, `if`, and `keep` let it through, and `try` catches it. Use `check` for a mismatch.

```text
cmdr> script-args | if { nonempty } { first } else { () fail "usage: deploy.cmdr TARGET" } | as target
```

**`exit [STATUS]`** ends cmdr with STATUS, from 0 to 255, by default 0. It works anywhere, a block included, and `try` does not catch it. A piped value is its STATUS. Only the `cmdr` executable has it; a host does not.

**`repeat N BLOCK [ARG ...]`** calls a block N times and lists the results. **`with VALUE BLOCK`** names a computed value for a block, `length $x | with { (n) drop $s $n }`, where `$(...)` puts it in place, `drop $s $(length $x)`. Use `with` when the block uses the value more than once.

**`for LIST BLOCK [ARG ...]`** calls BLOCK per item for its effects, ignores its results, and returns no value. `each` needs a value from each call. A failure or a mismatch stops it.

```text
cmdr> list a b | for { (d) run-live make -C $d }
```

Choose by what should happen on failure:

| To | Use |
|-|-|
| Choose a branch, letting errors through | `if` |
| Fall back to a cheap value on a mismatch | `or` |
| Recover from any failure | `try` |
| Filter a list | `keep` |
| Replace a mismatch's message | `check` |
| Wait for a condition | `retry` |

### Text and numbers

**`concat [VALUE ...]`** joins its arguments without a separator: text adds itself and a list its items, so `list a b | concat` and `concat "### " $f "\n"` both work. `text` joins with spaces.

**`format TEMPLATE [ARG ...]`** fills a template, as Python's `str.format` without format specifications.

- `{}` takes the next argument, and `{N}` argument N from 0, so a value can appear twice.

- `{{` and `}}` are braces.

- An argument no field uses is an error, where Python ignores it.

```text
cmdr> format "{} has {} lines." notes.txt $(read notes.txt | lines | count)
notes.txt has 3 lines.
cmdr> read greeting.tmpl | format $user
```

Use `format` when the result reads as a sentence, or the template is data, as from a file. Use `concat` to join parts.

Text is bytes in the C locale; `length`, `take`, and `drop` count bytes. Files and program output containing NUL bytes are rejected. Numbers are decimal, such as `-1.5e3`; hex and surrounding spaces are rejected. Results print with the fewest digits that read back exactly: `div 1 3` gives `0.3333333333333333`. Exponent form starts below 0.0001 and at 1e15: `1e-05`, `1e+15`. A value that needs 16 or 17 digits stays positional below 1e16 or 1e17: `1234567890123456`.

REGEX is POSIX extended, plus what glibc and macOS share: `\w`, `\W`, `\s`, `\S`, `\b`, `\B`, `\<`, `\>`, and backreferences. What they read differently is an error: other escaped letters, such as `\d`; `(?`; and a repeated repetition, such as `a+?`. Write `[0-9]` for a digit. `[...]` has no escapes, so `[ \t]` would match a `t`; it is an error too. Write `[[:blank:]]` there, or `\\` for a backslash.

`matches` and the `re` extension pass REGEX to the system's `regcomp`, which bounds neither memory nor time. On glibc, `((a{255}){255}){255}` took 3.5 GB, and the 18-byte `(^|$|\b|\B|\<|\>)*` did not finish in 20 s. Do not take REGEX from untrusted input; search such input as TEXT.

### Programs

**`run PROGRAM [ARG ...]`** resolves PROGRAM through PATH, passes arguments unchanged, and returns stdout after the program exits.

- `run` supplies empty stdin; `run-in TEXT PROGRAM ...` supplies TEXT.

- A nonzero exit status, such as `grep` without matches, fails the stage.

- The program's stderr is not captured; it goes to cmdr's stderr.

```text
cmdr> text "hello world" | run-in tr a-z A-Z
HELLO WORLD
```

**`run-line PROGRAM [ARG ...]`** returns the one line that PROGRAM prints, without its newline, and fails on any other number of lines. `run` keeps the newline, which then ends up inside a path or a message: use `run-line pwd | path-join src`.

**`run-live PROGRAM [ARG ...]`** runs PROGRAM on cmdr's own stdin, stdout, and stderr, and returns no value. Use it for a program that needs the terminal, such as an editor or `ssh`, or a build whose progress should show. A nonzero exit status fails the stage. To run one per item, use `for`.

**`run-with OPTIONS PROGRAM [ARG ...]`** captures stderr and returns the exit status as data: `STATUS STDOUT STDERR`.

- OPTIONS is a list of NAME VALUE pairs: `dir` sets the working directory, `stdin` the input, `timeout` a limit in seconds, and `group 1` runs the program in its own process group. `out PATH` and `err PATH` write stdout and stderr to PATH as the program runs, so another process can follow them; STDOUT and STDERR are still returned. `env` is a [dict](docs/dict.md) of variables to add to cmdr's own; PROGRAM is still found through cmdr's PATH. `stdin-file PATH` reads stdin from a file. `capture 0`, with `out`, leaves STDOUT empty. Both may name one file; STDOUT and STDERR are then both its merged contents. A relative PATH resolves from cmdr's working directory, not from `dir`.

- `live 1` runs the program on cmdr's own stdin, stdout, and stderr, as `run-live` does, and returns STATUS with STDOUT and STDERR empty. It takes `dir`, `env`, and `timeout` with it. `run-all` does not take it. Use it to act on a failure: `list live 1 | run-with make | first | not { equals 0 }`.

- Past the limit the program gets SIGTERM, then SIGKILL a second later. Its own children are signalled only with `group 1`. A program in its own group does not get Ctrl-C from the terminal, and cannot read the terminal.

- Text cannot hold binary data, but files can. `stdin-file`, `out`, and `capture 0` pass it between programs: `list stdin-file a.tar out a.tar.gz capture 0 | run-with gzip`.

- STATUS is the exit status, 128 plus the signal number, or `timeout`.

- A list argument adds its items as arguments, at any depth, so an empty list adds none.

- `dir` needs `posix_spawn_file_actions_addchdir`, or its older `_np` form (glibc 2.29, macOS 10.15); without either, `dir` is an error.

```text
cmdr> list dir / | run-with sh -c 'pwd; echo warn >&2; exit 3' | each { trim } | join ,
3,/,warn
cmdr> list | run-with printf '[%s]' $(list --model opus) x | nth 2
[--model][opus][x]
```

**`run-all JOBS N`** runs programs in parallel, at most N at once, and returns each job's `STATUS STDOUT STDERR` in the order of JOBS.

- Each job is a list `OPTIONS PROGRAM [ARG ...]`, as `run-with` takes. Each job's timeout runs from its own start.

- N is a whole number from 1 to 64.

- A job that cannot start fails the stage. The running jobs then get SIGTERM, then SIGKILL a second later, as on Ctrl-C.

```text
cmdr> list a b c | each { (d) list $(list dir $d timeout 3600 group 1) agent.cmdr audit . } | run-all 3 | each { first } | join ,
0,0,timeout
```

**`spawn OPTIONS PROGRAM [ARG ...]`** starts a program in its own session and returns its pid without waiting. It takes `dir`, `out`, and `err`, as `run-with` does. Stdin is `/dev/null`, and output goes nowhere without `out` or `err`. The program gets no Ctrl-C from the terminal and outlives cmdr. Each `spawn` reaps the programs earlier ones started that have exited.

```text
cmdr> list out /tmp/build.log err /tmp/build.log | spawn make -C ~/src/app
48213
```

### Scripts

`cmdr FILE [ARG ...]` runs FILE and stops at its first failing line, reporting `FILE:LINE:`.

- Each pipeline is checked when it is reached, so earlier lines run before a later line's typo fails. `cmdr --check FILE` checks every pipeline and runs none.

- `script-args` returns the ARGs as a list, like Python's `sys.argv[1:]`.

- `script-file` returns the absolute path of the script file in which it is written, like `realpath(__file__)`. `script-dir` returns that file's directory, also absolute.

- A `def` in `lib/x.cmdr` whose body uses `script-dir` returns the absolute path of `lib`, even when a script elsewhere calls it.

- In the REPL, `-c`, and built-in modules, all three are errors.

`load PATH [ARG ...]` runs a script in the current session, so its definitions remain, and passes it ARGs. A relative PATH resolves from the current directory, as in a shell. To load a file next to the script, write `script-dir | path-join lib.cmdr | load`.

### Modules

`import NAME [as ALIAS]` follows Python's `import`. The module runs once per session, with no arguments and without printing its values. The importer gets `NAME.DEF` for each definition, or `ALIAS.DEF` with `as`. The module's other names, including its own imports, stay inside it.

```text
cmdr> import num as n
cmdr> n.seq 1 3 | join ,
1,2,3
```

`import` looks for `NAME/__init__.cmdr`, then `NAME.cmdr`, in each of:

1. the directory of the file in which `import` is written, or the current directory in the REPL and `-c`;

2. each directory in `CMDR_PATH`, separated by `:`;

3. `~/.cmdr/lib`;

4. `share/cmdr/lib` under the install prefix.

A package finds its own files with `script-dir`.

**`from NAME import DEF [as ALIAS] ...`** imports the module the same way, then binds only the DEFs listed, as `DEF` or `ALIAS`.

- A DEF without `as` whose name already exists is an error, and then the statement binds nothing. That includes a primitive, a prelude definition, or an earlier `def`, since binding over it would change what later lines call without warning.

- `as` gives the definition another name. ALIAS may shadow any existing name except `def`, so `DEF as DEF` shadows on purpose.

- Binding the same definition to the same name again is allowed, and a later `def` may still shadow it.

- There is no `from NAME import *`.

```text
cmdr> from re import split
cmdr: from re import split: split already exists; bind it with as
cmdr> from re import split as re-split
cmdr> re-split a1b2c [0-9] | join ,
a,b,c
```

Inside a module, `from` binds names the module exports, as in Python; `import` binds names it keeps.

**Built-in modules.** The extensions in `ext/` are modules, imported by name: `import fs` gives `fs.exists` and the rest. Nothing of an extension is visible before `import`, as in Python.

- Each extension is two modules. Its `.cmdr` module, which users import, re-exports the C commands from `_fs` with any definitions of its own: after `import env`, `env.get` is a C command and `env.or` a definition.

- `_fs` is private to `fs` by convention, as Python's `_socket` is to `socket`. cmdr does not enforce this.

- Built-in modules are found before files, so a local `random.cmdr` cannot hide the built-in `random`; Python lets a local `random.py` do that.

The table summarizes each module; its README lists the commands. `help` lists the built-in modules, and `help fs` lists the commands of `fs`, before or after `import`. Modules in files are not listed.

| Module | Commands |
|-|-|
| [argparse](ext/argparse/README.md) | Script options and arguments as a dict, after Python's `argparse` |
| [base64](ext/base64/README.md) | Base64 encoding and decoding of text and files |
| [csv](ext/csv/README.md) | Read CSV into rows or dicts and write rows, as Python's `csv` |
| [env](ext/env/README.md) | Environment variables |
| [fnmatch](ext/fnmatch/README.md) | Shell-style name patterns, with fnmatch(3) |
| [fs](ext/fs/README.md) | Path tests, sizes, times, links, recursive listing, temporary paths, `fs.mkdir`, `fs.copy`, `fs.move`, `fs.write-atomic`, `fs.remove`, `fs.remove-tree`, and reading a file line by line |
| [glob](ext/glob/README.md) | Paths that match a shell-style pattern, as Python's `glob` |
| [hashlib](ext/hashlib/README.md) | SHA-256 digests of text and files |
| [int](ext/int/README.md) | Exact 64-bit integers and hex |
| [io](ext/io/README.md) | Read a line of stdin; write to stdout or stderr before a line ends |
| [json](ext/json/README.md) | Read JSON by path and build it, keeping it as text; convert it to and from dicts and lists |
| [num](ext/num/README.md) | `num.seq`, modulo, rounding, powers |
| [os](ext/os/README.md) | The system's name, the host name, the working directory, and cmdr's pid |
| [proc](ext/proc/README.md) | Test and signal processes, such as those `spawn` starts |
| [random](ext/random/README.md) | Seeded random numbers, choices, shuffles, and samples, as Python's `random` |
| [re](ext/re/README.md) | Regex extraction, splitting, and replacement |
| [shlex](ext/shlex/README.md) | Shell-style word splitting and quoting, as Python's `shlex` |
| [str](ext/str/README.md) | Byte offsets, repetition, padding, reversal |
| [time](ext/time/README.md) | The current time, strftime formatting, date parsing, and `time.sleep` |
| [utf8](ext/utf8/README.md) | Length, cutting, and splitting by code points |

After `import NAME`, `help NAME.DEF` shows a command's usage and docstring.

### Commands

These are the primitives, in [src/primitives.c](src/primitives.c), [src/list.c](src/list.c), and [src/dict.c](src/dict.c). The prelude defines more, such as `first`, `sum`, `words`, and `path-join`; `help` lists every command.

| Commands | Behavior |
| --- | --- |
| `text [ARG ...]` | Join arguments with spaces |
| `concat [VALUE ...]` | Join text, and list items, without a separator |
| `format TEMPLATE [ARG ...]` | Fill `{}` and `{N}` in TEMPLATE with ARGs, as Python's `str.format` |
| `upper`, `lower`, `trim`, `length` TEXT | Case, whitespace, byte length |
| `replace TEXT OLD NEW` | Replace all literal matches; OLD is nonempty |
| `take TEXT N`, `drop TEXT N` | Keep or drop the first N bytes |
| `split TEXT SEPARATOR` | Split into a list; empty fields are kept, and empty TEXT gives an empty list |
| `add`, `mul` A B [NUMBER ...]; `sub`, `div` A B | Double-precision arithmetic |
| `list [VALUE ...]`, `lines VALUE` | Build a list; split text into lines |
| `push VALUE [ITEM ...]` | Append items to a list |
| `join VALUE SEPARATOR` | Join text items |
| `sort`, `sort-n`, `uniq`, `count` VALUE | Byte-order or numeric sort, adjacent dedup, count of items or of a dict's entries |
| [`list.enumerate`, `list.zip`, `list.chain`, `list.flatten`, `list.set-at`, `list.index-of`, `list.sort-by`, `list.sort-n-by`, `list.group-by`, `list.batched`, `list.accumulate`](docs/list.md) | Operations on lists that need a position, a key, or a second list |
| [`dict`, `dict.from-items`, `dict.get`, `dict.has`, `dict.set`, `dict.unset`, `dict.merge`, `dict.keys`, `dict.values`, `dict.items`, `dict.map`](docs/dict.md) | Make, read, and change dicts, whose text keys keep insertion order |
| `head`, `tail` VALUE N; `filter VALUE TEXT` | Select items |
| `nth VALUE N` | Item N, counting from 1, or from the end if N is negative; 0 or out of range mismatches |
| `map VALUE COMMAND [ARG ...]` | Call a command per item; a literal COMMAND is checked with the line, except inside a block, where it is looked up when `map` runs |
| `each VALUE BLOCK [ARG ...]` | Call a block per item |
| `for VALUE BLOCK [ARG ...]` | Call a block per item for its effects; no value |
| `keep VALUE BLOCK [ARG ...]` | Keep items whose block holds |
| `not VALUE BLOCK [ARG ...]` | Return VALUE if the block mismatches |
| `let VALUE NAME` | Name VALUE for the rest of the pipeline or block, passing nothing on |
| `with VALUE BLOCK [ARG ...]` | Call a block with VALUE |
| `fold VALUE INIT BLOCK [ARG ...]` | Combine items left to right; the block takes the result so far and the item |
| `repeat N BLOCK [ARG ...]` | Call a block N times with only ARGs; list the results |
| `retry N [every SECONDS] BLOCK [ARG ...]` | Call a block until it succeeds, at most N times |
| `if [VALUE] COND THEN [elif COND THEN ...] [else ELSE]` | Run the THEN of the first COND that holds, else ELSE |
| `try [INPUT] BLOCK FALLBACK` | Return FALLBACK if the block fails, or call a FALLBACK block with the error |
| `or [INPUT] BLOCK FALLBACK` | Return FALLBACK if the block mismatches, or call a FALLBACK block with the message |
| `check [INPUT] BLOCK MESSAGE` | Mismatch with MESSAGE if the block mismatches |
| `fail MESSAGE` | Fail with MESSAGE, an error |
| `nonempty VALUE`, `equals TEXT X`, `contains TEXT X`, `matches TEXT REGEX`, `lt`/`gt`/`le`/`ge NUMBER X` | Predicates; REGEX is POSIX extended |
| `read PATH`, `write VALUE PATH`, `append VALUE PATH` | Files; write and append return VALUE and store lists one item per line, so an item holding a newline reads back through `lines` as two |
| `files [DIR]`, `path-basename PATH`, `path-dirname PATH` | Regular files and links to them in DIR, hidden ones included, sorted, as `DIR/NAME` (`./NAME` without DIR); lexical path parts |
| `run PROGRAM [ARG ...]`, `run-in TEXT PROGRAM [ARG ...]` | Run a program, returning stdout |
| `run-line PROGRAM [ARG ...]` | Run a program that prints one line; return it without its newline |
| `run-live PROGRAM [ARG ...]` | Run a program on cmdr's stdin, stdout, and stderr; no value |
| `run-with OPTIONS PROGRAM [ARG ...]` | Run a program with options, returning `STATUS STDOUT STDERR` |
| `run-all JOBS N` | Run jobs, each `OPTIONS PROGRAM [ARG ...]`, N at once; return each one's `STATUS STDOUT STDERR` |
| `spawn OPTIONS PROGRAM [ARG ...]` | Start a program in its own session; return its pid without waiting |

A session adds these, with `help`, `def`, `as`, `script-file`, `script-dir`, and `script-args`:

| Commands | Behavior |
| --- | --- |
| `load PATH [ARG ...]` | Run a script in this session; PATH is relative to the cwd |
| `import NAME [as ALIAS]` | Run a module once; bind its definitions as `NAME.DEF` |
| `from NAME import DEF [as ALIAS] ...` | Run a module once; bind each DEF unqualified, if the name is new |

### Growing a prelude

Start with a pipeline. This one lists the distinct file extensions in the current directory:

```text
cmdr> files | map path-basename | keep { drop 1 | contains . } | each { split . | tail 1 | join "" } | sort | uniq
md
txt
```

`keep { drop 1 | contains . }` keeps names with a dot after the first byte, so it skips `Makefile` and `.gitignore`. `tail 1 | join ""` takes the last item.

[src/prelude.cmdr](src/prelude.cmdr) names the parts, each built on the ones before. These are three of its definitions:

```text
def last { nonempty | tail 1 | fold "" { (_ x) $x } } "Return the last item"
def path-ext { path-basename | check { drop 1 | contains . } "no extension" | split . | last } "Return the text after the basename's last dot; mismatch if it has none"
def path-has-ext { keep { drop 1 | contains . } } "Keep names with a dot after the first byte"
```

A session builds on them:

```text
cmdr> def exts { (dir) files $dir | map path-basename | path-has-ext | map path-ext | sort | uniq } "List extensions in DIR"
cmdr> exts .
md
txt
```

Put definitions in a file, such as `ext.cmdr`, and run `load ext.cmdr` in a session or at the top of a script. Because definitions are lexical, a later `def tail` does not change the prelude's `last`.

## Using cmdr

### The REPL

`help` lists the commands. It returns text, so `help | filter map` works, and `help NAME` shows one command's full usage and documentation.

- The prompt is light green, except on terminals without escape sequences (`dumb`, `cons25`, `emacs`). The first line names the version and prelude, such as `cmdr 0.5.0 (prelude: standard)`.

- Highlighting colors commands, references, blocks, sub-pipelines, and strings. Names bound by `as` are bold magenta where bound and where called as a command; `$NAME` is plain magenta, as other references are. Unknown commands are red.

- Tab completes command names. Up and Down recall history, saved in `~/.cmdr_history`, with a continued pipeline stored as one entry.

- Ctrl-C at the prompt drops the current pipeline, with or without the editor. Pasted lines run one at a time, each echoed after its prompt.

- Line editing uses a vendored [linenoise](thirdparty/linenoise). Configure with `-DCMDR_EDITOR=OFF` to read plain lines instead.

Syntax highlighting for Vim, Sublime Text, VS Code, Helix, and Zed is in [editors/](editors/README.md).

### Command line

| Command | Runs |
|-|-|
| `cmdr` | The REPL, or one pipeline per line from piped stdin, continuing after errors |
| `cmdr FILE [ARG ...]` | A script, stopping at its first failing line |
| `cmdr -c 'PIPELINE'` | PIPELINE, or several lines in turn, as a script's, stopping at the first failure: `cmdr -c $'import fs\nfs.exists /tmp'`. Errors have no `LINE:` prefix, and `script-file`, `script-dir`, and `script-args` are errors |
| `cmdr --check FILE ...` | Checks each FILE's syntax, names, and argument counts, as running it would, without running it. Follows `import`, `from`, and `load`, whose names must be literal; a computed one is an error. Names that an `import` inside a block binds are unknown to it. Exits 1 if any FILE fails |
| `cmdr --fmt [--flat] [--check \| -w] [FILE ...]` | Prints each FILE formatted, or stdin with no FILE or `-`. Multiline by default; `--flat` puts each pipeline on one line and moves its comments above it. `-w` rewrites changed files; `--check` lists them and exits 1. Refuses a file with a syntax error |
| `cmdr --user ...` | The REPL, `-c`, FILE, or `--check`, with `~/.cmdr/prelude.cmdr` in place of the standard prelude; an error if the file is missing |
| `cmdr --trace ...` | The REPL, `-c`, or FILE, printing each command to stderr as `+ COMMAND ARGS`, then `= RESULT`, with long values cut. Arguments may hold secrets. |
| `cmdr --errors json ...` | The REPL, `-c`, FILE, or `--check`, with each error as a JSON object; see [JSON errors](#json-errors) |
| `cmdr --limit-time SECONDS ...` | The REPL, `-c`, or FILE, failing each pipeline that runs longer than SECONDS and stopping its program. `try` does not catch it. A regex match or a blocking read is not stopped |
| `cmdr --help` | Prints the usage, and how to get `help` |
| `cmdr --version` | Prints the version |

Options come before FILE, in any order. `--fmt` must be the first argument.

Errors go to stderr. The exit status is 0 if every line succeeded, 1 if any failed, 2 for a usage error, or `exit`'s STATUS. Ctrl-C while a line runs stops it, and cmdr exits by SIGINT, so a calling shell stops too. A running program gets SIGTERM, then SIGKILL a second later, so one that ignores SIGINT does not outlive cmdr. SIGTERM to cmdr does the same, and cmdr exits by SIGTERM.

#### JSON errors

`--errors json` writes one object per failure to stderr, one per line:

```text
$ cmdr --errors json -c 'text x | write f | take'
{"kind": "arguments", "message": "usage: take TEXT N", "phase": "check", "line": 1, "column": 20, "end_line": 1, "end_column": 24, "command": "take", "usage": "take TEXT N"}
```

| Key | Value |
|-|-|
| `kind` | `syntax`, `name`, `arguments`, `error`, `mismatch`, `interrupted`, or `limit`, from `--limit-time` |
| `message` | The text form's message, without its `cmdr: PATH:LINE: ` |
| `phase` | `check`: no stage of the pipeline ran. `run`: earlier stages may have had effects |
| `file` | The script, or the one it imports or loads that failed. Absent for `-c` and stdin |
| `line`, `column`, `end_line`, `end_column` | The word or stage at fault. They count from 1, columns in bytes, and the end is exclusive |
| `command`, `usage` | The command at fault, and its usage |

- A key whose value is unknown is absent.
- A stage inside a block is reported in place of the stage that called the block. A stage in a def's body is not: the call is reported.
- Pipelines before the failing one have run, whatever its `phase`.
- Programs that cmdr runs, and `--trace`, also write to stderr. Skip lines that are not such objects.

## Extending cmdr

Write a command in C only when it cannot be composed. For the `cmdr` executable, write an extension; to use cmdr inside another program, embed it.

### Extensions

An extension adds C commands to the `cmdr` executable without editing `src/main.c`. Each is a directory `ext/NAME/`:

- `*.c`: the commands, the module `_NAME`. One file defines `const cmdr cmdr_ext_NAME`, with `-` in NAME as `_`.

- `NAME.cmdr`: the module `NAME`, which users import. The build embeds it, and it runs at its first `import`. Other `.cmdr` files are modules named after their files. An extension with `.c` files fails at configure without `NAME.cmdr`; one with only `.cmdr` files needs none.

- `README.md`: what the extension does. Configure fails without it.

- `tests/`: at least one `*.cmdr` or `*.c` file; configure fails without one. `make test` runs each `.cmdr` file with `cmdr`, in `tests/`, and fails at its first failing line. Each `.c` file is a program linked with the extension's sources and `libcmdr.a`, for checks a script cannot make, such as error messages. Configuring with `-DCMDR_BUILD_TESTS=OFF` skips both.

The C commands have plain names, such as `exists`. `NAME.cmdr` chooses what `import NAME` gives, as `ext/fs/fs.cmdr`'s one line does:

```text
from _fs import exists is-file is-dir is-link dirs walk size mtime realpath mkdir temp-file temp-dir symlink copy move remove remove-tree
```

[ext/env](ext/env/README.md) is an example. Its C command `get` becomes `env.get`, since `ext/env/env.cmdr` re-exports it:

```c
static const cmdr_command commands[] = {
    {.name = "get", .usage = "get NAME", .args = CMDR_ARGS(1, 1),
     .docstring = "Return an environment variable", .run = env_command, .text = 1},
};
const cmdr cmdr_ext_env = {commands, sizeof(commands) / sizeof(commands[0]), NULL};
```

- A C table that defines a name twice fails at `import`. Two extensions that define one module name fail at configure. Other names cannot collide: an extension's names are `NAME.DEF`, beside the primitives.

- A module runs at its first `import`, after the prelude. Extension modules use only primitives and other modules, since `--user` may replace the prelude.

- Extension C code can use `cmdr_number`, `cmdr_number_value`, and `cmdr_natural` to parse and print numbers as primitives do. Test programs include `tests/ext_check.h` for `CHECK`, `expect`, and `expect_error`, and for `ext_commands`, which binds the extension's table as `import _NAME as NAME` does.

`scripts/mk_ext.py NAME` creates `ext/NAME/` with these files and a command `NAME.echo TEXT`, which returns TEXT. NAME must match `[a-z][a-z0-9]*(-[a-z0-9]+)*`. The skeleton builds and passes its tests, so edit from there. `--c-test` also creates `tests/test_NAME.c`. It refuses an existing directory. `make test` builds a fresh skeleton, so a template change that breaks it fails there.

### Embedding

The build produces `libcmdr.a`, with the API in [include/cmdr.h](include/cmdr.h). A host puts its commands in a table in front of the primitives in [src/primitives.c](src/primitives.c) and opens a session on it. The host's commands shadow the primitives, and after `cmdr_session_prelude` the prelude too; a later `def` shadows them.

```c
static int initial(const cmdr *repl, void *user, size_t argc, const cmdr_value *argv,
                   cmdr_value *result, char **error)
{
    if (argc != 1) return cmdr_error(error, "usage: initial TEXT");
    const char *text = cmdr_text_of(&argv[0]);
    *result = cmdr_text(text, text[0] ? 1 : 0);
    return 0;
}

static const cmdr_command commands[] = {
    {.name = "initial", .usage = "initial TEXT", .args = CMDR_ARGS(1, 1),
     .docstring = "Return the first byte", .run = initial, .text = 1},
};
static const cmdr table = {commands, 1, &cmdr_primitives};

cmdr_session *session = cmdr_session_open(&table, 1, stdout);
char *error;
cmdr_value value = {0};
if (cmdr_session_prelude(session, &error)
    || cmdr_session_eval(session, "list ab cd | map initial", &value, &error)
    || cmdr_renderable(&value, &error))
    fprintf(stderr, "%s\n", error ? error : "command failed");
else
    cmdr_print(&value, stdout);
cmdr_free(&value);
free(error);
cmdr_session_close(session);
```

**Commands.**

- `.args = CMDR_ARGS(MIN, MAX)` declares how many arguments the command takes, with `CMDR_ANY` for no maximum, so a wrong count fails before the line runs. Without it, only `.run` can check.

- `.body = CMDR_BODY(AT, COUNT)` says that argument AT, from 0, is a block that receives COUNT values and then the arguments after it. A block written there with other parameters fails before the line runs.

- `.text = 1` guarantees text arguments, and `.user` is passed to `.run`.

- A command with `.value` in place of `.run` is a constant, as `as` makes: calling it returns the value, and `$NAME` refers to it.

- Arguments are borrowed, including the values a block captured; clone what you keep. The result is owned by the caller.

- A predicate returns `CMDR_MISMATCH` when it does not hold; `cmdr_describe` gives a short form of a value for its message.

**Values.**

- A value is text, a list, a block, or a dict. Its fields are private, and its size is fixed, so values live in arrays and on the stack, and `{0}` is none. Read one with `cmdr_kind_of`, `cmdr_text_of`, `cmdr_count`, `cmdr_item`, `cmdr_dict_key`, `cmdr_dict_value`, and `cmdr_dict_get`. Make one with `cmdr_text`, `cmdr_text_owned`, `cmdr_list`, `cmdr_dict`, `cmdr_push`, `cmdr_take`, and `cmdr_dict_put`. Free one with `cmdr_free`, and copy one with `cmdr_clone`.

- `cmdr_kind` may gain members in a minor release, so a `switch` over it needs a `default`.

- `cmdr_print` writes a value as the REPL does. Call `cmdr_renderable` first. It fails for a dict whose output would not read back: a value that is not text, or a tab or newline in a key or value. `cmdr_print` cannot report this: it writes a non-text value as `cmdr_describe` does, and a tab or newline as is.

- `cmdr_session_load`, `write`, and `append` call `cmdr_renderable` themselves.

**Sessions.**

- A session adds `help`, `def`, `as`, `import`, `from`, `script-file`, `script-dir`, and `script-args`, and frees its definitions on `cmdr_session_close`. Sessions on different threads are independent.

- `cmdr_session_load` runs a script and stops at its first failure.

- The second argument of `cmdr_session_open` allows effects. With it, the session adds `load`, and `import` and `from` also search files. `cmdr_session_prelude` then also runs [src/prelude-effects.cmdr](src/prelude-effects.cmdr), which defines `cat`, `grep`, `sh`, and `sh-in`.

- For a console without file or process access, pass 0 and end the host's table in `&cmdr_pure`, which omits `read`, `write`, `append`, `files`, `run`, `run-in`, `run-line`, `run-live`, `run-with`, `run-all`, and `spawn`. Without effects, `import` and `from` find only the modules the host adds; another NAME fails with `import NAME: not a module this host provides`.

- `cmdr_scan` splits source into tokens with the parser's rules, tolerating unfinished input, for a host's highlighting or completion. The REPL highlights with it.

- `cmdr_set_trace` calls a function around each command, for a log or an audit trail.

- `cmdr_session_limit` limits each line's time and added heap, so a line from a model or a user cannot hang or exhaust the host. `try` does not catch a passed limit, and a running program is stopped as Ctrl-C stops it:

  ```c
  cmdr_session_limit(session, 2, 64 << 20); /* 2 seconds, 64 MB; 0 for no limit. */
  ```

  - A script's pipelines each get the whole limit. A line that `load` or `import` runs counts toward the line that called it.
  - Limits are checked between commands, inside loops that call blocks, and while waiting for a program. One long regex match or a blocking read, as of a FIFO or a terminal, is not stopped.
  - The memory limit does not cover a program's own memory. It counts the whole process's heap, so other threads' allocations count, and a command may pass it before it fails. It works on macOS and glibc; elsewhere a memory limit returns 1 and sets nothing.
  - A line can still write files and start programs with `spawn` that outlive it. Limits are not a sandbox.

- `cmdr_session_check` checks a script as `cmdr --check` does.

- `cmdr_last_failure` describes the last failed line: its kind, position, command, and usage, and whether any stage ran, as `--errors json` prints.

- `cmdr_check_syntax` checks a pipeline's syntax without resolving names; [docs/grammar.ebnf](docs/grammar.ebnf) lists what it checks. `cmdr_format` returns source in the multiline or flat layout of `cmdr --fmt`; a host that generates cmdr can emit flat lines and format them for people.

- `cmdr_session_add_module` makes a C table importable as a module, and `cmdr_session_add_source` makes a script's source one. They are found before files. Extensions are part of the executable, not `libcmdr`, so a host adds its own this way.

- `CMDR_VERSION_MAJOR`, `CMDR_VERSION_MINOR`, and `CMDR_VERSION_PATCH` give the header's version, and `CMDR_VERSION` the same as text, so a host can check it with `#if`.

- [src/main.c](src/main.c) is the cmdr executable, built on this API.

**The process.**

- cmdr parses and prints numbers with `.` only while `LC_NUMERIC` is `"C"`, the default. A host that calls `setlocale` must leave that category alone.

- Allocation failure exits the process with status 1. `cmdr_set_out_of_memory` installs a handler that runs first, to log or save host state.

- `cmdr_interrupt(1)`, from a SIGINT handler, makes every later command call fail with `interrupted`, which `try` does not catch, and stops a program that `run` is waiting for. The flag is process-wide; the host clears it with `cmdr_interrupt(0)`.

### The standard prelude

Move a definition into [src/prelude.cmdr](src/prelude.cmdr) when every session should have it, or into [src/prelude-effects.cmdr](src/prelude-effects.cmdr) if it reads files or runs programs. The build embeds both files, and cmdr runs them at startup; an error there stops cmdr with `prelude.cmdr:LINE:` or `prelude-effects.cmdr:LINE:`.

## Install

```sh
cmake -S . -B build && cmake --build build
cmake --install build --prefix /usr/local
```

This installs `cmdr`, `libcmdr.a`, `libcmdr.so`, `cmdr.h`, a CMake package, and `cmdr.pc`.

- A CMake host uses `find_package(cmdr)` and links `cmdr::static` or `cmdr::shared`; others use `pkg-config --cflags --libs cmdr`.

- `-DCMDR_SHARED=OFF` builds only the static library.

- `-DCMDR_SND=ON` and `-DCMDR_MIDI=ON` build the extensions of [examples/snd](examples/snd/README.md) and [examples/midi](examples/midi/README.md) into `cmdr`. snd needs libsox and libsoxr; midi needs a C++20 compiler and standard library, and CMake 3.22. Configure fails if they are missing; `AUTO` builds an extension only if they are found. Both default to `OFF`, so `cmdr` needs neither. `import snd` in a `cmdr` built without it fails with the option to set. With `make`, pass them as `make CMAKE_FLAGS=-DCMDR_SND=ON`.

- The shared library's soname is MAJOR.MINOR, as `libcmdr.so.0.5`, since a minor version may break the API before 1.0.

The build needs POSIX-2008 (`getline`, `open_memstream`, `posix_spawn`, `fstatat`).

`make install` installs for one user, without the libraries or header. It runs [scripts/install.py](scripts/install.py), which needs Python 3.

- It builds `build/` and copies `cmdr` into `PREFIX/bin`. It links the examples' packages into `PREFIX/lib`, and their executable scripts into `PREFIX/bin`.

- `PREFIX` defaults to `~/.cmdr`, whose `lib` `import` searches.

- `WITH="snd midi"` builds those extensions in; every other optional extension is off.

## Checks

`make test` builds cmdr and runs [tests/test_cmdr.py](tests/test_cmdr.py) with Python 3, in parallel.

- It also runs each extension's `tests/`, and [tests/test_api.c](tests/test_api.c) against both libraries.

- It installs into `build-all/staged` and builds [tests/consumer](tests/consumer) against it.

- Each test method is a CTest test, so `ctest --test-dir build-all -R test_editor` runs only the editor tests. Tests that need the editor show as skipped in a build without it.

- Without Python 3, configure skips `test_cmdr.py` and the `mk_ext.py` skeleton test. `-DCMDR_BUILD_TESTS=OFF` builds no tests.

`make test` builds in `build-all/`, with every optional extension whose libraries are found (see [Install](#install)), and runs their tests too. `make check` tests `build/` as configured. It keeps an existing build type unless `BUILD_TYPE` is given; a new build directory gets `RelWithDebInfo`.

`make test-linux` runs CI's two Linux test jobs, plain and with sanitizers, from macOS. It tests the working tree, uncommitted changes included, in [Apple's `container`](https://github.com/apple/container), and writes logs to `build-linux/`. The first run builds an image.
