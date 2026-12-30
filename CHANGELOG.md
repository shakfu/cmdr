# Changelog

## Unreleased

### Added

- Dicts: text keys mapped to any values, in insertion order. `dict [KEY VALUE ...]` makes one, the `dict.*` commands read and change it, and `count` counts its entries. All are built in, as `list` is and as both are in Python. Only these and module commands such as `json.to-dict` make one, so no existing command returns a dict and no script changes meaning. A dict prints as KEY, tab, VALUE lines, so its output stays data; one with non-text values, tabs, or newlines cannot print. A dict kind over the typed values of [docs/dev/rich-types.md](docs/dev/rich-types.md), because those change what `3`, `true`, and `sort` mean. See [docs/dict.md](docs/dict.md).

  ```text
  read reply.json | json.to-dict | dict.get model | json.text
  ```

- Modules `base64`, `hashlib`, `glob`, and `csv`, after Python's modules of those names. Each command that reads data also has a file form, `base64.encode-file` and `hashlib.sha256-file`, since text cannot hold a NUL byte. `glob.glob` reads a `**` component as any number of directories, as Python does with `recursive=True`, but does not follow links, which can loop. `csv` follows Python's `excel` dialect, but writes `\n` line endings and rejects malformed quoting and ragged `csv.dicts` rows where Python is lenient. See each module's README.

  ```text
  read data.csv | csv.dicts | each { dict.get qty } | sum
  ```

- `fs.each-line PATH BLOCK` and `fs.fold-lines PATH INIT BLOCK` read a file, or stdin for PATH `-`, one line at a time, so memory grows with the results, not the file. `fs.each-line` drops lines where BLOCK mismatches, so one pass filters and maps. Block commands over a lazy value kind, which would change what `read` returns.

- Module `io`: `io.input [PROMPT]` reads a line of stdin, and `io.print`, `io.tee`, `io.eprint`, and `io.etee` write to stdout or stderr at once, where a line's result waits for the line to end. The `tee` forms return their VALUE, since `each` and `fs.each-line` reject a block that returns nothing. The prompt goes to stderr, as Bash's `read -p` writes it, not to stdout as Python's `input` does, so it stays out of piped output.

  ```text
  fs.each-line - { (l) matches $l ERROR | io.tee } | count
  ```

- Embedding: `CMDR_VERSION_MAJOR`, `CMDR_VERSION_MINOR`, `CMDR_VERSION_PATCH`, and `CMDR_VERSION` in `cmdr.h`, so a host or extension can check the API version at compile time. The build reads the version from them. From 1.0, the soname and `find_package(cmdr)` compatibility follow the major version alone: `libcmdr.so.1`.

- Embedding: `CMDR_DICT`, `cmdr_dict_put`, `cmdr_dict_get`, and `cmdr_renderable`. A host that prints values calls `cmdr_renderable` first; `cmdr_print` cannot report why a dict does not print.

- `cmdr --check FILE ...` and `cmdr_session_check` check a whole script's syntax, names, and argument counts without running it. They follow `import`, `from`, and `load` into the named scripts. A `load` or `import` whose name is computed is an error over a skipped check, so a pass means every pipeline was checked.

- `fail MESSAGE`, an error that `or` and `keep` let through, where `check` gives a mismatch.

- `exit [STATUS]` in the executable, which `try` does not catch. It is not in `libcmdr`, since a script should not end its host.

- `run-live PROGRAM [ARG ...]` runs a program on cmdr's own stdin, stdout, and stderr, for editors, `ssh`, and builds whose progress should show. It returns no value.

- Embedding: `cmdr_command` has `.args`, the argument counts a command takes. A command without it is checked only when it runs, so existing tables compile unchanged. A field over reading the counts from `.usage`, which is documentation. Extensions that check regexes can call `cmdr_check_regex`.

- `let VALUE NAME` names a value for the rest of its pipeline or block, so a block needs no nested `with`. It passes nothing on, as `as` returns nothing, so the next stage starts with only its written arguments. Passing VALUE on would add it silently to a command that takes any number of arguments: `let 10 a | add 2 3` would give 15. An unused NAME is an error.

  ```text
  def average { (xs) count $xs | let n | sum $xs | div $n }
  ```

- `for LIST BLOCK` calls a block for its effects and returns nothing, where `each` fails if a call returns no value.

- `run-line PROGRAM` returns a program's one line of output without its newline, and fails on any other number of lines. A new command over changing `run`, whose output `write` must reproduce exactly.

- `run-with`, `run-all`, and `spawn` take `env`, a dict of variables. `run-with` and `run-all` take `stdin-file PATH`, and `capture 0`, which with `out` lets a program write binary data.

- `cmdr --trace` prints each command and its result to stderr. `cmdr_set_trace` gives a host the same calls.

- Module `argparse` parses `script-args` into a dict. Module `int` has exact 64-bit arithmetic and hex; overflow is an error.

- `fs.write-atomic`, `time.parse`, `time.parse-utc`, `num.pow`, `num.sqrt`, `num.round NUMBER DIGITS`, `dict.map`, `dict.get` with several KEYs, and `json.load`, which converts JSON at every level.

- `--errors json` and `cmdr_last_failure`: each failure's kind, position, command, and usage, and whether any stage of its pipeline ran. A host or coding agent had to parse messages, and a script's named only the line its pipeline started on. A def's failure is placed at the call, not in its body, since the caller wrote the call. The C API copies a per-thread record over adding a parameter to `cmdr_eval`, so existing hosts compile unchanged.

  ```text
  cmdr --errors json -c 'text x | write f | take'
  ```

- Embedding: `cmdr_session_limit` limits each line's time and added heap. A line over a limit fails as an interrupted one does, with failure kind `CMDR_FAILURE_LIMIT`, and `cmdr_interrupted` reports it, so an extension that already checks that function needs no change. A host could stop a line only from a signal handler or another thread, with a flag that stopped every session. Memory is measured from the allocator over counting `cmdr_realloc`, which cannot see `free`: a long loop that reuses memory would pass such a limit. `replace`, `join`, `format`, `re.replace`, and `random.choices` now also stop on an interrupt.

- `cmdr --limit-time SECONDS` sets that time limit on each pipeline, for coding agents that call `cmdr` without a timeout of their own. Per pipeline over per process, so the REPL and long scripts can use it.

- A line that starts with `|` continues the pipeline before it, as it already did inside a block. A model writing cmdr used this layout, and the first line ran on its own before the error. It works where cmdr can read ahead: scripts, `-c`, `--check`, `--fmt`, and a paste into the REPL. Typed lines and piped stdin still run as they arrive, since waiting for the next line would hold back each result. `cmdr_continues` gives a host the same rule.

- Embedding: `.body = CMDR_BODY(AT, COUNT)` in `cmdr_command` declares where a command takes a block and how many values it gives it, so its lines get the check below.

- `run-with` takes `live 1`, which runs a program on the terminal and returns its status. `run-live` returns nothing, so no stage could follow it. An option over a value from `run-live`, which would print at the end of every line that uses it.

- [examples/scripts](examples/scripts/README.md): `clean`, `rm-empty-dirs`, `list-repos`, and `update`, rewritten from Python and shell scripts in use.

- `help` lists the built-in modules, each with one line, and `help fs` lists the commands of `fs`, before or after `import`. `help` named no module, so a coding agent told to learn cmdr from the program reported that it could not list directories. The line is the module source's first line, if a comment. A list of modules over a hint in each related command, which would cover only the cases foreseen.

- `cmdr --help` and `-h` print the usage to stdout with status 0, and name `cmdr -c help`. They were usage errors, with status 2.

### Changed

- Breaking: inside double quotes, a backslash before a character that is not an escape stays, as in Python and `shlex`: `"\.py$"` is `\.py$`. It was dropped with no error, so that regex also matched `src/q/py`, and `"\1"` as a replacement wrote `1`. The escapes are `\n`, `\t`, `\\`, `\"`, and `\$`. Keeping over an error, which would reject a regex whose meaning is clear.

- A line that fails and holds `a; b` says that `;` does not end a command. In a trial, agents wrote `cmdr -c 'import json; help json'`, and the error gave only the usage of `import`. A hint over a separator, which would change every script with an unquoted `;`.

- Breaking: the `lists` module is gone. Its commands are built in as `list.enumerate`, `list.zip`, `list.sort-by`, and so on: delete `import lists` and write `list.` for `lists.`. A `list` module would suggest that `list` itself needs an import. See [docs/list.md](docs/list.md).

- A block `{ () ... }` ignores the input it is given, where that was an error, so `with { () ... }` runs a next step whatever the last returned. `{ (_) ... }` still works, and `_` still skips one parameter of several. A block passed by a command differs from a call: `def f { () ... }` still takes no arguments.

- `help` ends with a syntax summary, and two errors say how to fix the line. A line that fails and holds `(count $x)` suggests `$(count $x)`, and a block such as `{ read f }`, whose first command has one argument too many, suggests `{ () ... }`. In a trial, a model given only `help` never used `$(...)`, which `help` did not mention, and wrote `(...)` in 10 of its 11 failed runs.

- `if` with no block for COND, THEN, or `else` says what it got and shows the whole form. Text is still not accepted as a branch: `$(...)` runs before `if` does, so both branches' commands would run.

- Three more errors say how to fix the line: an unused `let` that ends its pipeline suggests `|` or `as`, an unused parameter suggests `_`, and `\n` in a regex suggests `lines`. In a trial, 7 of the 15 scripts a model got wrong at first had one of these.

- An error that shortens a text value shows its final newline, as `'url = https://example.com/z/a.g...\n'`. The newline is often why `$` or `equals` failed, and the cut hid it.

- `help` says that `grep` returns text, that `list.group-by` gives lists of two, and that a FALLBACK block of `try` or `or` receives the error message, not the input. Models misread all three in a trial, mostly with no error. Help over making `grep` return a list, which would break scripts that use its text.

- An unknown `MODULE.NAME` says to import MODULE if a module of that name exists. It is found, not run, so NAME may still be wrong.

- `run-with`, `run-all`, and `spawn` say that OPTIONS is a list, and what they got, where they printed only their usage. `help` says so too. Models passed a dict or `''`.

- `cmdr --fmt` breaks a top-level pipeline as it breaks a block's: one stage per line, each `|` leading. It ended lines with `|` before, and kept stages on one line when breaking their blocks was enough. `--flat` is unchanged. Broken output no longer runs through piped stdin; use a file or `-c`.

- A block written in a line with parameters its command does not supply fails before any stage runs. `text x | write f | each { (a b) concat $a $b }` wrote `f`, then failed. So does text where a command needs a block. A wrong count inside a block fails the whole line, where an enclosing `try` caught it.

- `--user`, `--trace`, and `--errors json` come in any order.

- Copies of a list or dict share its items, and appending to the newest copy happens in place. `fold` with `push` and `count $xs` inside a loop copied the list each time: 8,000 items took 0.9 s and 1.7 s, and now take under 30 ms. Sharing over borrowing arguments in each command, which would not have fixed `push`.

- `nth` with a negative N counts from the end; it was an error.

- A wrong argument count fails before any stage runs, for C commands, definitions, bindings, and `map`'s literal COMMAND. `text x | write f | take` wrote `f`, then failed. A wrong count inside a `try` block is now an error, not a fallback, as an unknown name is.

- Breaking: `matches` and `re` reject regexes that macOS and glibc read differently: `\d` and other escaped letters outside the shared set, `(?`, and a repeated repetition such as `a+?`. macOS accepted them as extensions, so a script written there could match other text on Linux. Rejecting over translating, since only some have a portable form.

- Breaking: a backslash before a letter or digit inside a regex's `[...]` is an error that names the class to write. POSIX brackets have no escapes, so `re.replace '[ \t]+$' ''` turned `cat t` into `ca`. Rejected over translated to a tab, so a regex means what POSIX says. Write `\\` for a backslash there.

- `help` lists a host's own commands once. After `cmdr_session_prelude` it listed them twice.

- Breaking, for C hosts and extensions: `cmdr_value`'s fields are private. Code reads a value with `cmdr_kind_of`, `cmdr_text_of`, `cmdr_count`, `cmdr_item`, `cmdr_dict_key`, and `cmdr_dict_value`, and makes one with `cmdr_text`, `cmdr_text_owned`, `cmdr_list`, `cmdr_dict`, `cmdr_push`, `cmdr_take`, and `cmdr_dict_put`. The size stays 6 pointers, so values still live in arrays and on the stack, and `{0}` is still none. Fixed-size storage over pointer handles, because handles change every callback's signature and allocate per result; the cost is that the layout cannot grow past 6 pointers.

- Breaking: `or [INPUT] BLOCK FALLBACK` calls a block FALLBACK with the mismatch message, as `try` calls its handler. It returned the block unevaluated. Calling it over documenting that FALLBACK is never called, so `or` and `try` treat a block FALLBACK alike.

- `map`'s COMMAND, when it is a literal word in the line or its sub-pipelines, is checked before any stage runs. `text x | write f | map uppr` wrote `f`, then failed. Inside a block it is still resolved when `map` runs, since a def's body may name a command defined later.

- Breaking: `as` or `def` while a block runs is an error: `as cannot run inside a block; bind names at the top level`. An `as` in a def's body bound its name for the whole session each time the def ran. An error over documenting session-wide binding, so names stay lexical.

- Breaking: `nth` parses N as `head` does, so `1.0`, `-1`, and fractions are errors. 0 and past the end still mismatch.

- `replace` reports its usage as `replace TEXT OLD NEW`, as `help` shows, and an empty OLD as `replace: OLD is empty`.

- Breaking: a comment where a line or body starts hides quotes and brackets to the end of its line, so `{ # note }` on one line leaves the block open. Bracket matching read such a comment as code while joining skipped it, so `{ # a } b` closed the block. Skipping it over documenting it as code, so joining, parsing, and `--fmt` agree.

- Breaking: `\` before a newline is an error, `unfinished escape`, in scripts, `-c`, and `--fmt`. Outside a block it put a newline in the word; inside one it stopped joining, giving `unclosed '{'`. `--fmt` added a newline per pass.

- Breaking: a NUL byte in a script, loaded file, module, `--fmt` input, or piped stdin is an error, `NUL byte`. It ended the line silently: `text a\0b c` printed `a`, and `--fmt -w` wrote the truncated file back.

- Blocks and sub-pipelines share one nesting limit of 127 levels, with the error `blocks and sub-pipelines nested too deeply`. Each bracket kind was counted separately, plain `(` included, and syntax allowed 128 levels where evaluation allowed 127. Plain parentheses in a sub-pipeline nest without counting, so `$(text (a))` gives `(a)`. A `)` in a block in a sub-pipeline no longer closes the sub-pipeline.

- A parameter list that declares a name twice is an error, `parameter $x is declared twice`. `(x x)` failed only as `parameter $x is never used`. `_` may repeat, and an inner block may reuse an outer block's name.

- `cmdr --fmt` accepts every script that runs. It checked comment lines with the code, so a comment holding `'` inside a multi-line block gave `unclosed quote`.

- Breaking, for C hosts: a host's own command tables shadow the prelude as well as the primitives, so a host's `last` replaces the prelude's. A later `def` still shadows the host's commands.

- A session without effects has `import` and `from`. They find only the modules the host adds with `cmdr_session_add_module` or `cmdr_session_add_source`; another NAME fails with `import NAME: not a module this host provides`. `load` still needs effects.

- Ctrl-C at an interactive prompt drops the pipeline in plain mode too, with `TERM=dumb` or `-DCMDR_EDITOR=OFF`. There it ended cmdr.

- `-DCMDR_MIDI` checks at configure for the C++20 compiler and standard library that libremidi needs. It checked only for a C++ compiler.

- Two extensions that define one module name fail at configure. At run time the first registered won, without a diagnostic.

- `make check` keeps an existing build type unless `BUILD_TYPE` is given. It reset the type to `RelWithDebInfo`.

- `libcmdr.so` no longer exports `cmdr_prelude_source` and `cmdr_prelude_effects_source`, which no header declares.

- Prelude parameter names match their docstrings, as in `reject XS TEXT`. Only `help` output changes.

- The Vim, Sublime, VS Code, and tree-sitter grammars follow the new comment rule, and the first three mark a backslash at a line's end as an error.

- `test_syntax_corpus` checks each case in `tests/syntax/corpus.txt` with cmdr, tree-sitter, and Vim: they must agree on accepting it, and give each byte the token class `cmdr_scan` gives. It found four disagreements, now fixed:

  - `$` inside a word, as in `a$x`, is text, not a reference (Vim, Sublime, VS Code).
  - A `)` inside a block in a sub-pipeline is text, and does not end the sub-pipeline (tree-sitter, Vim).
  - Parentheses inside a word are text outside a sub-pipeline (tree-sitter).
  - Braces inside a word are text at top level and balance in a block or sub-pipeline, so `matches $s ^[0-9]{3}$` is one word (tree-sitter, Vim).

  Sublime Text and VS Code are not run, since the test has neither regex engine.

- Breaking: the `agent` example's environment variables take the prefix `CMDR_AGENT_`, as `CMDR_AGENT_RUNS`, in place of `AW_`, which named the module before its rename. Old names are not read. `CMDR_AGENT_` over `AGENT_`, because Azure Pipelines sets `AGENT_*` variables on its build agents.

- `midi.field`, `midi.put`, and `midi.edit` take a field name, such as `key` or `velocity`, in place of a position. An item whose kind lacks the field mismatches, so `or` keeps it unchanged. Names over JSON items, because the C parser and `midi.read` keep the text format, and a JSON note is about 4 times longer at the REPL.

  ```text
  midi.note C4 | first | midi.put velocity 90
  ```

### Fixed

- cmdr builds on Linux again. `cmdr.c` called `clock_gettime` without `_POSIX_C_SOURCE`, so glibc did not declare it; macOS always does.

- A list or dict appended to itself, as `push $xs $xs` or `dict.set $d self $d`, leaked its memory. Copies share storage, and appending in place made the storage hold a reference to itself. Such an append now copies the items first.

- `glob.glob 'a.c/**'` matched the file `a.c` on Linux, where glibc's `glob` ignores a final `/` after a file. A pattern that ends in `/` matches only directories.

- An unclosed quote is an error when the next line starts with `|`, as it is before any other line. The lines joined, so the quote took in the next line: `text "a` then `| upper"` printed both as text. `cmdr --fmt` also added a blank line to such a script on each run.

## [0.5.0]

### Added

- The `json` extension reads JSON by path and builds it, so scripts need no `jq`. JSON stays text: readers return slices of their input, so numbers keep their spelling, and a missing key mismatches, so `or` gives a default. Text over a map value or key and value pairs, because it needs no change to `cmdr_value` and keeps the distinctions pairs lose. See [docs/dev/ext-json.md](docs/dev/ext-json.md).

  ```text
  read reply.json | json.text choices 0 message content
  ```

- `fs` gains `fs.is-link`, `fs.walk`, `fs.realpath`, `fs.temp-file`, `fs.temp-dir`, `fs.symlink`, `fs.copy`, and `fs.remove-tree`, for `test -L`, `find`, `mktemp`, `ln -s`, `cp -R`, and `rm -r` through `run`. `fs.remove-tree` removes a link written `link/` itself; GNU `rm -r link/` deletes the target's contents, then fails. `fs.copy` refuses an existing destination, as Python's `shutil.copytree` does, where `cp -R` copies into it.

- The `os` extension: `os.sysname`, `os.hostname`, `os.cwd`, and `os.pid`.

- The `proc` extension: `proc.alive PID` and `proc.kill PID [SIGNAL]`, for the programs `spawn` starts. `proc.alive` reports a zombie as exited, which `kill -0` cannot tell.

- `time.sleep SECONDS`, which Ctrl-C ends.

- The `lists` extension: `enumerate`, `zip`, `chain`, `flatten`, `set-at`, `index-of`, `sort-by`, `sort-n-by`, `group-by`, `batched`, and `accumulate`. `nth` walks the list, so a loop of `nth` over `num.range` was quadratic; `midi`, `snd`, and `agent` now use these instead. `lists.set-at` out of range is an error, not a mismatch, so `or` cannot hide a bad write.

- The `utf8` extension counts, cuts, and splits text by code points. `agent.log` cut tool input at 120 bytes, which could split a character; it now cuts at 120 code points.

- `nth` is a primitive. As a prelude definition it copied the list through `head` and `tail`, so a loop of `nth` over positions was quadratic; it now indexes a list in place. Out of range is still a mismatch, with a new message: `nth: 4 is out of range for 3 items`.

- The `fnmatch` extension: `fnmatch.match NAME PATTERN`, shell-style patterns with fnmatch(3). Unlike Python's `fnmatch`, `\` escapes, and glibc reads `[^...]` as `[!...]`.

### Changed

- The `agent` example no longer runs `jq`, `mktemp`, `find`, `ps`, `kill`, `test -L`, `uname`, `rm -rf`, `cp -R`, or `sh` for `pwd -P`; it uses `json`, `fs`, `os`, and `proc`. Only its stub claude, a test fixture, still needs jq. Three results differ:

  - A llama reply without `choices[0].message.content` fails the step. jq printed `null`, which became the reply.

  - A tracked file that is not UTF-8 goes to llama as `(not UTF-8)`. jq replaced its invalid bytes with U+FFFD.

  - A tracked file missing from disk is left out of llama's context, not sent as `(unreadable)`.

## [0.4.0]

### Added

- `make check-format` fails if a tracked `.cmdr` file is not in `cmdr --fmt --flat` layout.

- `spawn OPTIONS PROGRAM [ARG ...]` starts a program in its own session and returns its pid without waiting, with `dir`, `out`, and `err`. `run-with` and `run-all` take `out PATH` and `err PATH`, which write output to PATH as it is produced, so another process can follow a running program.

- The `agent` example runs agents in the background: `agent.cmdr start CMD ...` prints a run id at once, and `status`, `log`, `result`, `wait`, and `cancel` act on runs. From cmdr, `agent.start` returns the id and `agent.result` waits for the output, so a run's output can go into a pipeline. A run is a directory under `AW_RUNS` written by a process in its own session, over a job table in the session, so runs outlive the terminal and any process can query them. See `docs/dev/agent-runs.md`.

### Changed

- Breaking: `AW_RUNS` defaults to `~/.cmdr/runs`, not `agent-runs` in the working directory, so `agent.cmdr status` finds runs from anywhere.

- The `agent` example runs claude with `--output-format stream-json --verbose` and reads the final text with jq, so a detached run's log shows each tool call as it happens. The claude adapter now needs jq.

- The `agent` example's claude write steps use `--permission-mode auto`, over `acceptEdits`, so claude's classifier can approve commands such as running tests. `AW_CLAUDE_WRITE_MODE=acceptEdits` restores the old mode. Read steps stay in `plan`.

- Breaking: the `agent` example runs claude in its Bash sandbox only with `AW_SANDBOX=1`. Before, every claude step needed `bwrap`, so on Ubuntu 24.04, where AppArmor blocks unprivileged user namespaces, claude never ran. Without it, Bash commands that claude's permission mode approves run unsandboxed.

- Breaking: `cmdr-snd` and `cmdr-midi` are gone. `-DCMDR_SND=ON` and `-DCMDR_MIDI=ON` build those extensions into `cmdr`, so one binary carries any set of them; `AUTO` builds one only if its libraries are found. Both default to `OFF`, so `cmdr` still needs neither library. `make test` builds with both on `AUTO`, in `build-all/`, so it still runs their tests where the libraries are found. `-DCMDR_EXAMPLES` is removed, and scripts starting `#!/usr/bin/env cmdr-snd` need `cmdr`. Importing an extension left out fails with the option to set: `cmdr was built without snd; configure with -DCMDR_SND=ON`.

- Breaking: each example directory now names its module, as `examples/midi` does. `examples/agent-workflows` is `examples/agent`; its package `aw` is `agent` and `aw.cmdr` is `agent.cmdr`, so `import aw` becomes `import agent`. `examples/sox-dsl` is `examples/snd`. `CMDR_PATH` values and `~/.cmdr/lib` symlinks that name the old paths need updating. The `AW_*` environment variables keep their names.

### Fixed

- `-Werror=implicit-function-declaration` was passed to C++ sources too, where g++ warns it is invalid. It now applies to C only.

- A sub-pipeline holding only comments, such as `$(` and `# note` on the next line, was rejected only when it ran, after earlier stages' effects. The empty check looked for whitespace alone; it is now a compile error, as `$()` is.

- The REPL stored a multi-line pipeline in history with its newlines as spaces, so a comment inside a block ran to the end of the recalled line and swallowed the stages after it. Comments are now dropped from the history entry.

## [0.3.0]

### Added

- `run-all JOBS N` runs programs in parallel, N at once, and returns each one's `STATUS STDOUT STDERR` in input order. It is for fan-out, such as one `aw` workflow on several projects, each in its own cmdr process. A command over child processes, not threads: a session and its blocks are not safe to share between threads, and the time goes into the programs. See `docs/dev/async.md`.

- `run-with`'s `group 1` option runs the program in its own process group, so a timeout signals its children too. Before, a shell or build the program started kept running past the timeout. An option, not the default, because a program in its own group loses Ctrl-C and terminal input.

- A tree-sitter grammar, `editors/tree-sitter-cmdr`, with highlight queries. Helix and Zed now highlight cmdr: `editors/helix` builds the grammar, and `editors/zed` is an extension. `make test` runs the grammar's corpus and highlight tests and parses every `.cmdr` file in the repository, if the `tree-sitter` CLI is installed.

- `docs/grammar.ebnf` gives cmdr's syntax in W3C EBNF, following the parser in `src/cmdr.c`.

- **Multi-line blocks.** A block or sub-pipeline may span lines in scripts, the REPL, and `-c`. A line break inside one goes next to `|`, after the opening bracket or parameters, or before the closing bracket; anywhere else it is an error, so a forgotten `|` cannot pass the next stage as arguments. Comment and blank lines inside are skipped. Newlines next to `|` over newlines as whitespace, which `-c` had: it ran `{ text x` / `upper }` as `text x upper`. See [docs/dev/multiline-blocks.md](docs/dev/multiline-blocks.md).

  ```text
  def shout { (s)
      upper $s
      | concat !
  }
  ```

- `cmdr --fmt [--flat] [--check | -w] [FILE ...]` formats scripts. Multiline breaks each block that does not fit in 100 columns, one stage per line; `--flat` puts each pipeline on one line and moves its comments above it. It refuses a file with a syntax error, and checks that its output keeps every pipeline's tokens and every comment. `cmdr_format` and `cmdr_check_syntax` give hosts the same.

- `cmdr_scan` splits source into tokens with the parser's rules, tolerating unfinished input. The REPL's highlighting and completion, `-c` line splitting, and line continuation now use it. Each had its own copy of the quoting rules, and copies drift from the parser.

### Changed

- `-c` splits lines as a script does. A newline inside quotes is now an error, `unclosed quote`, where 0.2.0 kept it in the pipeline; write `\n`. The same rule holds for `cmdr_eval` and `cmdr_session_eval`: a newline must be next to `|` or a body's ends.

- `cmdr_join` continues while a block or sub-pipeline is open outside quotes, and puts a newline between lines that lack one.

### Removed

- `scripts/flatten_with.py`. It converted this repository's `with` blocks to `$(...)`, and that conversion is done.

### Fixed

- `aw`'s llama agent failed when a file under the target was removed while it scanned for links, as a build in progress does: `find` exited 1 on the missing path. A path removed mid-scan is now ignored; any other `find` error still fails the scan, which keeps links from being followed.

- On macOS, `run`, `run-with`, and `run-all` could wait up to an hour for a program that had already exited. The kqueue that watches for its exit can miss the event when the program exits as the watch is registered; `make test` hit this in about one parallel run in 15. Each wait on the kqueue now lasts at most a second before checking the program again with `waitpid`.

- On macOS, `re` and `matches` lacked the word anchors `\<`, `\>`, `\b`, and `\B`, which need `REG_ENHANCED` there. Searches after the first in `re.all`, `re.split`, and `re.replace` also lost the byte before them: macOS's `REG_STARTEND` treats the search start as the start of the string, so `\<a` matched every `a` in `aa`. Each later search now starts one byte early, with REGEX wrapped as `.(REGEX)`, which works on any libc. Backreferences are renumbered past the new group, so `\9` in REGEX is now an error.

- `first`, `last`, and `nth` failed on an item that is a list, such as one `run-all` result: they ended in `join ""`, which takes only text. They now return the item whole, through `fold`.

- SIGTERM ended `cmdr` and left its running program behind, so a timeout on a cmdr script, as `run-with` or `run-all` sends, could leave an agent editing a repository. SIGTERM now stops the line as Ctrl-C does, and `cmdr` exits by SIGTERM.

- Sub-pipelines did not count toward the call-depth limit, since they run before their stage's call. 128 calls each nesting 128 `$(...)` reached about 16k stack frames and crashed with a 2 MB stack. Calls and sub-pipelines now share one limit of 128.

- `from M import X as def` replaced `def`, which `def` and `as` refuse. One name check now serves all three.

- A `run-with` timeout could be lost on Linux. The loop read the clock twice; if the deadline passed between the reads, `poll` got a negative timeout, which means none, and waited for the program to exit.

- With SIGCHLD ignored by the parent process, every `run` failed with `wait: No child processes`: an ignored SIGCHLD survives `exec` and makes the kernel reap children. `cmdr` resets it; `include/cmdr.h` states the requirement for hosts.

- `cmdr` replaced an ignored SIGINT with its handler, so `sh script &` and `nohup` jobs died on Ctrl-C. It now keeps the ignored disposition, as `sh` does.

- Arithmetic printed subnormal results, such as `div 1e-300 1e10`, that it then rejected as input: glibc sets `ERANGE` for finite subnormals. Only infinite values are rejected now.

- `mul -1 0` printed `-0`, which `equals 0` rejected. Negative zero prints as `0`.

- A block whose stages are all values, such as `{ (x) $x }`, ignored Ctrl-C, since only command calls checked the flag. Each stage now checks it.

- On Linux, the interrupt pipe is created with close-on-exec set, so a program spawned by another thread meanwhile cannot inherit it. macOS lacks `pipe2` and keeps the window.

- `cmdr_interrupt` kept both pipe ends in one `atomic_llong`, which is not lock-free on some 32-bit targets, so the signal handler could deadlock. Each end is now an `atomic_int`.

- `matches` and `re` document that a REGEX from untrusted input can make `regcomp` take gigabytes or minutes. A check before `regcomp` was dropped: it took 119 lines, was tuned to glibc alone, and rejected valid patterns such as `(\bfoo\b ){9}`. No pattern in this repository comes from untrusted input.

- `re.all`, `re.split`, and `re.replace` misapplied `\<`, `\b`, and `\B` after the first match: each search started at the previous match's end, out of sight of the byte before it. `re.replace aa '\<a' X` gave `XX`. Searches now use `REG_STARTEND` over the whole text where it exists.

- A trailing `%` in a `time.utc` or `time.local` format merged with the appended sentinel byte: `time.utc 0 'a%'` gave `a01/01/7`. The sentinel now goes first.

- `random.int` and `random.seed` parsed integers through a double, so 2^53+1 rounded to 2^53 and passed the range check. They now accept only decimal digits within 2^53. Breaking: `random.seed 1e3` is an error. Python hashes a float seed, with cases such as `seed(-1.0)` equal to `seed(2)`; rejecting it is simpler than copying that.

- `random` opens `/dev/urandom` with `O_CLOEXEC`. `/dev/urandom` over `getrandom(2)`, which is Linux-only.

- `fs.dirs` listed links to directories, so a walk over `self -> .` never ended. It now skips links, as `find -type d` does.

- `aw` runs every `git` command with `core.fsmonitor=false` and `core.hooksPath=/dev/null`. A target's `.git/config` could run any command when the `llama` agent listed files.

- The `llama` agent sent tracked files reached through a symbolic link, such as a committed link to `~/.ssh/id_ed25519`, to `AW_LLAMA_URL`. It now reads only regular files not under a link. The check uses the files on disk, not the index mode, which an unpacked tree can set to a regular file for a link.

- `aw` read a path from an edit block after rejecting it, so a FIFO named in a block blocked `aw`. Edits to existing files that are not regular files are now rejected too.

- `aw` rejected `.git` path components only in lower case. `.GIT/hooks/pre-commit` passed, which writes a git hook on case-insensitive file systems. It also rejects non-ASCII in components that start with a dot, which HFS+ may ignore.

- Ctrl-C during `snd.run` or `snd.report` raised an ordinary error, which `try` caught, and the script went on. The handler now sets cmdr's interrupt flag, and keeps an ignored SIGINT ignored.

- `snd` and `midi` outputs got mode 0644 regardless of the umask. They now get 0666 less the umask, read once at the first write. Reading the umask means setting it for the whole process, so it is set to 077 meanwhile: a file another thread creates then gets a stricter mode, not a looser one. A constructor before `main` avoided that window but is not standard C.

- `midi.play` and `midi.read` kept note state in function statics, shared by concurrent calls on other threads. The state is now per call.

- The `snd` tests expected exactly 63 sox effects. The count depends on libsox's build options; Ubuntu's has 64.

- `-c` split a line at a newline inside `$(...)`, which it did not do inside a block or quotes.

- The Vim, Sublime Text, and VS Code grammars colored `0x10` as a number, though cmdr reads only decimal numbers.

- In a module built into the executable, such as an extension's, `script-file`, `script-dir`, and `script-args` returned the importing script's, since the module's definitions compiled where the importer's script was in scope. They now fail, as in the REPL: the module has no file.

- Shadowing `script-file` broke `load` and `import`. `load` read the shadowing command's user data as the outer script's context, so after an inner file the outer `script-dir` and `script-args` failed, or with an alias such as `from env import get as script-file`, read invalid memory. `import` searched the current directory instead of the script's. Both now find the script layer by its command rather than its name.

- `cmdr_interrupt(1)` from another thread did not stop a `run`, `run-in`, or `run-with` without a timeout until the program exited, since the wait blocked in `waitpid` and only a signal to that thread woke it. A wait now blocks on the child's exit and on a pipe that `cmdr_interrupt` writes: kqueue on macOS and the BSDs, a pidfd on Linux. Other platforms poll every 10 ms. The event-based wait was chosen over polling everywhere to avoid waking 100 times a second during long programs.

- `str.repeat ''` with a huge count ran one empty copy per count, ignoring Ctrl-C: the size limit skipped empty text.

## [0.2.0]

### Changed

- `path-ext` takes the basename first and mismatches when it has no extension. `Makefile` gave `Makefile`, `.bashrc` gave `bashrc`, and `a.b/c` gave `b/c`. A mismatch over Python's empty text, so `or` supplies a default and `path-ext` agrees with `path-has-ext`.

- Numbers print with the fewest digits, up to 17, that read back as the same double: `div 1 3` gives `0.3333333333333333`, not `0.33333333333333331`.

- Numbers must be decimal. `strtod` also accepted hex such as `0x10` and leading spaces. Hosts must keep `LC_NUMERIC` as `"C"`; documenting this over a per-call `uselocale`, which costs a locale switch per number.

- Path commands share the `path-` prefix: `basename`, `dirname`, `ext`, `has-ext`, and `stem` are now `path-basename`, `path-dirname`, `path-ext`, `path-has-ext`, and `path-stem`. The prefix groups them, as `run-` and `script-` do.

- **Blocks replace string bodies and positional `$N`.** `{ ... }` is a pipeline passed as a value. Its command names and references are checked with the enclosing line, before any stage runs. Blocks declare parameters, which resolve lexically through nested blocks. Lexical scope over per-call `$N`, because per-call scope passed each outer value down at every nesting level and could not return a closure. See [docs/dev/blocks.md](docs/dev/blocks.md).

  ```text
  def wrap { (x d) text $d $x $d }
  def without { (xs v) keep $xs { not { equals $v } } }
  list a.txt b.txt | each { try { read } "" }
  ```

  Declared parameters appear only where named, and each must be used. Only `{ ... }` pipes its input into its first stage, and block arity is exact: `{ () ... }` takes no input. Before, naming a value anywhere in a stage stopped it being piped into that stage. So `try { add 1 } $1`, meant as "fallback to the item", ran its body without input and returned the fallback with no error. It now fails with `try: block takes 1 argument, got 0`.

  Breaking: `def NAME 'PIPELINE'`, `$1..$N`, and string bodies for `each`, `keep`, `not`, and `try` are now errors. `cmdr_check` is removed, and `cmdr_eval` no longer takes arguments.

- Composed commands are `def`s in `src/prelude.cmdr`, embedded at build time and run at startup. The `.pipeline` field of `cmdr_command` is removed. `src/prelude.c` is now `src/primitives.c`, and `cmdr_prelude` is now `cmdr_primitives`.

- `help` lists built-in commands, then primitives, then definitions oldest first. It listed definitions first, newest first.

- A block resolves command names where it was written, and `cmdr_run` no longer takes a registry. `cmdr_command.scope` is removed: a block's compiled code carries its scope. See Fixed.

- `last` fails with a mismatch on an empty list or text; it returned empty text, which could not be told apart from an empty last item. `first` does the same, and so does `path-ext` on empty text.

- Mismatch messages name the values involved: `equals: foo differs from bar`, `not: [1] satisfies { nonempty }`. They omitted the tested value, so a composed predicate's failure did not say which input failed. A mismatch from a def called on a line also shows the call's arguments, `ends-with ar bar: ...`; errors keep the plain call chain, which serves debugging. Values print in one line, up to 32 bytes and 5 items.

- Each test method is a CTest test, read from `tests/test_cmdr.py` at configure time, and `make test` runs them in parallel.

- The build is split into three files: `CMakeLists.txt`, `cmake/CmdrExtensions.cmake` for code generation and `cmdr_add_binary`, and `tests/CMakeLists.txt`. The test fixture binaries now build in `build/tests/`.

- `docs/dev/scenarios-of-use.md` marks regex capture and environment access done, through `ext/re` and `ext/env`, and shows D1 log triage with `re.groups`.

### Added

- **`help NAME`** shows one command's full usage and documentation. The `help` overview shows a definition's defaulted parameters as `...`, as `snd.reverb CHAIN ...`, so a long signature does not widen every row. This lets parameters keep descriptive names, such as sox's `hf-damping`. Only definitions are shortened: their usage is generated, with defaults last, while a C command's usage is written by hand and may bracket a leading argument, as `try [INPUT] BLOCK FALLBACK` does.

- **Default parameter values.** A parameter after the first may declare a literal default, `{ (chain amount=50) ... }`, and a call may omit it, so `def reverb { (chain amount=50) ... }` accepts `reverb` and `reverb 80`. Defaults trail the required parameters, so missing a required argument is still an error, and E2 in [docs/dev/blocks.md](docs/dev/blocks.md) still fails. The first parameter cannot have one, since a block could then run without its input. Literal defaults over keyword arguments, because `NAME=VALUE` words such as `user.name=demo` are ordinary arguments today. `help NAME` shows `[AMOUNT=50]`. `cmdr_block_arity` accepts a range, and `cmdr_run` fills omitted parameters. See [docs/dev/defaults.md](docs/dev/defaults.md).

- **`from NAME import DEF [as ALIAS] ...`** binds the DEFs listed from a module without the prefix. The module runs once, shared with `import`. A name that already exists fails the whole statement unless it is the same definition, because shadowing a primitive or prelude name changes what later lines call without warning. `from snd import trim` fails, since `trim` is a primitive, while `from snd import trim as cut` works. Python's `from` shadows silently. There is no `*`, because modules have no export list. See [docs/dev/import.md](docs/dev/import.md).

- **`import NAME [as ALIAS]`** runs a module once per session and binds its definitions as `NAME.DEF`, as Python's `import` does. It searches the importing file's directory, `CMDR_PATH`, `~/.cmdr/lib`, and `share/cmdr/lib`; a package `NAME/__init__.cmdr` wins over `NAME.cmdr`. The module's other names stay inside it. Qualified names over a required `NAME-` prefix, because moving every module and importer to qualified names later would cost more with each module written. See [docs/dev/import.md](docs/dev/import.md).

- **`run-with OPTIONS PROGRAM [ARG ...]`** runs a program with `dir`, `stdin`, and `timeout` options. It returns `STATUS STDOUT STDERR`, where `run` fails on a nonzero status. List arguments are flattened, so an optional flag is an empty or two-item list. One command with options over a `run` variant per option, since the options combine. See [docs/dev/run-with-script-push.md](docs/dev/run-with-script-push.md).

- **`script-file` and `script-dir`** return the absolute path and directory of the script file in which they are written, like `realpath(__file__)` in Python, so a script can find its own files. A `def` in `lib/x.cmdr` whose body uses `script-dir` returns `lib`, even when a script elsewhere calls it. The alternative, the running script, would give that `def` its caller's directory.

- **Script arguments.** `cmdr FILE [ARG ...]` and `load PATH [ARG ...]` pass arguments, which `script-args` returns as a list. It resolves as `script-file` does, so a loaded library sees its own arguments, not the top script's. A process-wide list, like Python's `sys.argv`, would let a library depend on its caller's command line. `cmdr_session_load_args` passes arguments from a host. See [docs/dev/run-with-script-push.md](docs/dev/run-with-script-push.md#script-args).

- Extension `shlex`: `shlex.split`, `shlex.quote`, and `shlex.join`, as Python's `shlex` with `posix=True`. `shlex.split "git commit -m 'two words'"` gives four words, which `split` cannot, and nothing is expanded or run. See [ext/shlex](ext/shlex/README.md).

- `path-join BASE PATH` joins two paths with one `/`, as Python's `os.path.join` does; an absolute PATH replaces BASE. `path-split PATH` returns `path-dirname` and `path-basename` of PATH, like `os.path.split` but with POSIX rules: `path-split c` gives `.` and `c`. Both are prelude `def`s, so `script-dir | path-join lib.cmdr | load` needs no `concat`.

- `push LIST [ITEM ...]` appends items to a list. `list $xs x` nests `$xs` as one item, so `fold` could not collect results.

- `examples/agent-workflows`: chains of coding agents (claude, codex, cursor, pi, opencode) over a project, bug, or feature target. It is the package `aw`, used with `import aw`; `aw.cmdr` is its command-line entry point. `demo.cmdr` fixes a reported bug in a sample project with one agent. CTest runs the demo, `aw.cmdr`, and a test of every entry point with a dry agent. The `llama` agent sends the tracked files to llama-server and applies the edit blocks in its reply, retrying once with the reasons any failed; it runs no commands, so it needs no sandbox. The `claude` adapter fails before it starts if `bwrap` cannot create a network namespace, as under Ubuntu's `apparmor_restrict_unprivileged_userns`. Claude Code's `failIfUnavailable` did not catch this, and every Bash call failed while the step exited 0.

- `examples/sox-dsl`: sox in cmdr. The `snd` extension runs sox's arguments in-process through libsox: all 62 effects, the six `--combine` methods, format options, the null file, and the default audio device for play and record. It adds `varispeed`, which sox lacks: speed changes linearly over the output, on libsoxr's variable-rate mode. The `snd` module builds chains as lists of those arguments and splits files at times, at silences, and by channel. libsox over libsoxr with effects written here, because it covers sox's effects with sox's own arguments and DSP. Configure builds `cmdr-snd` only when pkg-config finds libsox and libsoxr, so `cmdr` depends on neither. See [examples/sox-dsl](examples/sox-dsl/README.md).

- `examples/midi`: MIDI generation in cmdr, on the vendored libremidi 5.4.3. The `midi` extension plays scores on MIDI output ports, reads and writes Standard MIDI Files, and makes Euclidean rhythms by Bjorklund's algorithm. The `midi` module builds scores from scales, chords, scale degrees, and rhythms; draws them by chance with `pick`, `walk`, `chance`, and `humanize`; and transposes, shifts, stretches, stacks, sequences, and loops them. A score is a list of items as text, `KIND START ...` in beats: notes, rests, controllers, programs, pitch bends, and tempo changes. Text over handles held in C, so scores print and pass through list commands. Rests count toward a score's length, so joining, looping, and files keep a trailing gap. Configure builds `cmdr-midi` only with a C++ compiler and CMake 3.22, so `cmdr` needs neither. See [examples/midi](examples/midi/README.md).

- Extension `random`: `random.seed`, `random`, `random.int`, `random.uniform`, `random.gauss`, `random.choice`, `random.choices`, `random.shuffle`, and `random.sample`, as Python's `random`. It uses Python's Mersenne Twister and seeding, so after `random.seed N` each command returns what Python returns after `random.seed(N)`. Python's generator over a smaller one, so a seed means the same in both and results can be checked against Python.

- `-DCMDR_EXAMPLES=OFF` skips building `cmdr-snd` and `cmdr-midi` and their tests. It defaults to `ON`, so `make test` still runs the examples' tests.

- The Vim, Sublime, and VS Code grammars in `editors/` mark `$(...)`: `$(` and its balancing `)` as punctuation, and the first word inside as a command. They also mark `_` parameters and `$MODULE.NAME` references.

- `concat [VALUE ...]` joins its arguments without a separator, a list contributing its items; it was a prelude definition over one list. Text was built as `list ... | concat` 69 times in the repository's scripts; `concat "### " $f` needs no `list`. Variadic `concat` over a `format` command, which would add a placeholder language. Text input is no longer split into lines first, so its newlines stay.

- `format TEMPLATE [ARG ...]` fills `{}` and `{N}` in TEMPLATE, as Python's `str.format` without format specifications; `{{` and `}}` are braces. `concat` cannot put text directly after a `$(...)`, and its quoted pieces hide a sentence's shape; `format` keeps the template whole, and a template can be read from a file. An argument no field uses is an error, where Python ignores it, as cmdr rejects a parameter no block uses.

- `try`'s FALLBACK, when a block, is called with the error message, as Python's `except E as e`. Before, the reason was lost: `aw`'s edit-stage replaced every parse failure with one message, and now names the part that was missing. Breaking: a block as FALLBACK was returned as a value; `or` still returns one so.

- `retry N [every SECONDS] BLOCK [ARG ...]` calls a block until it succeeds, at most N times, waiting SECONDS between attempts. A `def` cannot recurse and `repeat` runs a fixed count, so polling and retries could not be written. A bounded retry over `while COND`, since cmdr values carry no state between iterations; the wait is part of `retry`, since a block's stages pipe into each other.

- `$(PIPELINE)` is an argument whose value is PIPELINE's result: `text has $(read f | lines | count) lines`. An argument could only be a literal, a `$name`, or a block, so each computed argument needed a `with` to name it first; 372 of the 430 `with` blocks in the repository's scripts existed only for that. It runs before its stage's command, left to right, with no input, and is checked with its line. `$(...)` over `(...)`, which would change the meaning of existing text such as `(a)`. See [docs/dev/missing-syntax.md](docs/dev/missing-syntax.md).

- `if [VALUE] COND THEN [elif COND THEN ...] [else ELSE]` runs the THEN of the first COND that holds, else ELSE, each with VALUE. Only the chosen branch runs. `or`, `try`, and `check` compute their fallback first, so a branch that fails or has effects needed workarounds: `midi.seq` substituted `0` for a rest's key so the unused note would not fail. An error in a COND propagates, unlike `try`. `else` and `elif` are words, as `as` is in `import`, over a positional fourth block, which reads poorly beside three others and allows no third branch. See [docs/dev/missing-syntax.md](docs/dev/missing-syntax.md).

- `_` in a parameter list declares a parameter the block ignores, exempt from the unused-parameter rule: `each { (_) random.random }`. Callers such as `each`, `fold`, and `with` pass arguments a block may not need, and the rule forced it to use them anyway. A name over relaxing the rule, which catches blocks that ignore their input by mistake. `_` may repeat; `$_` is an error, `nothing is bound to _`. See [docs/dev/missing-syntax.md](docs/dev/missing-syntax.md).

- `repeat N BLOCK [ARG ...]` calls a block N times with only ARGs and lists the results. A block must use each parameter it declares, so `num.range 8 | each { (i) random }` was an error, and repeated calls needed a counter. A count over 10,000,000 is an error, as in `num.seq`.

- `as VALUE NAME [DOC]` binds a value to a name for later lines: `snd.out $c a440.wav | as a440`. NAME is a command returning the value, with `def`'s rules: lexical, shadowable, and exported from modules. Like `def` and Python's assignment, `as` returns no value, so a binding prints nothing in a script. The REPL colors bound names bold magenta, a bold form of the reference color, since a binding is a named value. A constant over a variable, so a definition keeps the value it saw. `as` over `let`, because cmdr passes the value first: `as VALUE NAME` reads as Python's `with ... as name`, and `let VALUE NAME` reverses `let`'s usual order.

- `$NAME` refers to an `as` binding where no enclosing block declares NAME: `list $a $b`. Before, a binding could only start a stage, and `list a b` silently built the words `a` and `b`. It resolves where its line compiles, as command names do, so a definition keeps the value it saw and errors precede effects; resolving at run time would have given dynamic scope. `$NAME` names values only: `$upper` is an error, so a reference never runs code. `cmdr_command` gains `value`, a constant that calling returns and `$NAME` refers to; a host can declare its own. See [docs/dev/bindings.md](docs/dev/bindings.md).

- **Extensions in `ext/NAME/`.** Each holds C commands, `.cmdr` definitions, a `README.md`, and `tests/`, and the build compiles them into `cmdr`. `make test` runs each `tests/*.cmdr` with `cmdr` and builds each `tests/*.c` against the extension. `help` shows C commands with `ext/NAME:` before the docstring. An extension command that reuses an existing name stops startup. A shadowed name would silently change prelude definitions, which bind names when defined. Extension scripts run before the prelude, because `--user` replaces it. See [README.md](README.md#extensions) and [ext/env](ext/env/README.md).

- **A user imports an extension's `.cmdr` module, which imports its C commands.** `import fs` runs `ext/fs/fs.cmdr`, which imports the C commands from `_fs`, private to it, and re-exports them with `from`, with any definitions of its own. `import fs` gives `fs.exists`; before it, `fs.exists` is an unknown command. Before, extension commands were always loaded and named `NAME-DEF`, beside modules' `NAME.DEF`, and only modules supported `from`. Python's `_socket` under `socket`, over keeping extensions always loaded: one rule for every name, and an extension's names cannot collide with others, so the startup collision check is gone; a C table that defines a name twice fails at `import`. The cost is an `import` line per script. Breaking: the bare commands `env` and `random` are `env.get` and `random.random`, and the midi C command `euclid` is `bjorklund`.

  Supporting changes:

  - `from` inside a module binds names the module exports, as in Python. `from M import f as f` shadows an existing `f`, which a module needs to re-export `_re`'s `split`; without `as`, an existing name is still an error.

  - A host's built-in modules are found before files, so a local `random.cmdr` cannot hide `random`. `cmdr_session_add_module` and `cmdr_session_add_source` add them.

  - `-c` runs several lines, as a script does, so `cmdr -c $'import fs\nfs.exists /tmp'` works. A newline inside quotes or a block stays in its pipeline, as before.

  - `examples/sox-dsl` and `examples/midi` keep their modules in `ext/snd/snd.cmdr` and `ext/midi/midi.cmdr`, built in, so they need no `CMDR_PATH`. `midi.play` and `midi.write` take BPM 120 by default.

- Extensions `re`, `num`, `fs`, `time`, and `str`. Each covers a gap a `def` cannot fill: `matches` returns no captures, a `def` cannot loop N times, and no primitive calls `stat`. Every command starts with its extension's name, so a later primitive cannot collide with it. `time.local` and `time.utc` take `[EPOCH] FORMAT` over `FORMAT [EPOCH]`, so a piped time is formatted: `fs.mtime f | time.local %F`. See [README.md](README.md#extensions).

- `cmdr_number`, `cmdr_number_value`, and `cmdr_natural` parse and print numbers as primitives do, for extension code.

- `tests/ext_check.h` gives extension test programs `CHECK`, `expect`, and `expect_error`.

- `scripts/mk_ext.py NAME` creates a skeleton extension that builds and passes its tests. `--c-test` adds a C test program.

- `cmdr_session_source` runs a script held in memory, as `cmdr_session_load` runs one from a file.

- `libcmdr.a` and an embedding API in `include/cmdr.h`, restoring what [docs/dev/minimal.md](docs/dev/minimal.md) removed. `help`, `def`, `load`, and the prelude moved from `src/main.c` into `cmdr_session`, since the prelude is `def`s and a host cannot use it without them. `cmdr_command.user` is passed to `cmdr_fn` as a new second parameter. A session takes the host's table, so a host can omit the primitives. See [docs/dev/scenarios-of-use.md](docs/dev/scenarios-of-use.md).

  The composed-command depth counter is per thread. It was one `static`, so two threads nesting at once shared the limit of 128 and failed with `nested too deeply`.

- `cmdr_pure`, the primitives without `read`, `write`, `append`, `files`, `run`, and `run-in`, for a host console without file or process access. `cmdr_session_open` takes an `effects` flag, which adds `load` and runs `src/prelude-effects.cmdr` after the prelude. The definitions that use effects (`cat`, `grep`, `sh`, `sh-in`) moved there from `src/prelude.cmdr`, since a pure session fails to compile them. `path-basename` and `path-dirname` are pure and now list before `read` in `help`.

- `cmdr_set_out_of_memory` sets a handler that runs before an allocation failure exits. The handler cannot recover by `longjmp`, because the failed evaluation's values would leak, and those values are often what used up the memory. Returning an error from every allocation is the alternative, and [docs/dev/minimal.md](docs/dev/minimal.md) removed it.

- `libcmdr.so` (`-DCMDR_SHARED=OFF` omits it) and install rules: the executable, both libraries, `cmdr.h`, a CMake package (`cmdr::static`, `cmdr::shared`), and `cmdr.pc`. `cmdr.pc` finds its prefix from its own location, so `cmake --install --prefix` works without reconfiguring.

- `editors/`: highlighting for Vim, Sublime Text, and VS Code, and Helix file detection. Helix and Zed need a tree-sitter grammar; see `TODO.md`.

- Primitives `with`, `fold`, `or`, `check`, `matches`, `sort-n`, `le`, and `ge`. `with` passes a computed value to any argument position, which a pipe cannot. `or` is `try` restricted to mismatches, so a conditional does not hide errors as `try` does. `check` replaces a mismatch's message; errors pass through. `matches` uses POSIX extended regular expressions. `ge` and `le` are primitives rather than `not { lt }`, so a failure reads `ge: 4 is not at least 5`.

  ```text
  text foobar | with { (s) length foo | with { (n) drop $s $n } }
  list 3 10 2 | fold 0 { (a x) or $a { gt $x } $x }
  ```

- The prelude defines list commands (`first`, `nth`, `init`, `rest`, `concat`, `unlines`, `unwords`, `distinct`, `reject`, `without`, `compact`, `prefix`, `suffix`, `empty`, `any`, `all`), numbers (`sum`, `product`, `max`, `min`, `mean`, `between`), text (`words`, `starts-with`, `ends-with`, `strip-prefix`, `strip-suffix`), and paths and programs (`path-stem`, `cat`, `grep`, `sh`, `sh-in`). Each is composed from primitives.

- Version 0.1.0, set in `CMakeLists.txt`. `cmdr --version` prints it, and the REPL starts with `cmdr 0.1.0 (prelude: standard)`, in bold cyan where the prompt has color.

- `--user` runs `~/.cmdr/prelude.cmdr` in place of the standard prelude, and the banner shows its path. A missing file is an error, not a fallback to the standard prelude.

- Line editing in the interactive REPL, with a vendored copy of linenoise: a light green prompt, highlighting, completion of command names, history in `~/.cmdr_history`, and Ctrl-C to drop the current pipeline. `-DCMDR_EDITOR=OFF` builds without it. linenoise compiles with C extensions: under strict C11, `strdup` and `fdopen` are undeclared, their `int` returns truncate pointers, and the REPL crashed on Enter.

  linenoise keeps a paste's newlines in one buffer, so pasted lines ran as one pipeline: `text a` and `text b` printed `a text b`. They now run one at a time. The vendored copy switches terminal modes with `TCSADRAIN`, not `TCSAFLUSH`, which discarded a second line typed or pasted before the first returned.

- `src/prelude.cmdr` defines `last`, the last item; `path-ext`, the text after the last dot; and `path-has-ext`, which keeps names with a dot after the first byte.

- `load PATH` runs a script in the current session, so its definitions remain.

- `def NAME BLOCK [DOC]`: `help` shows DOC, and the usage column shows the block's parameters, such as `exts DIR`.

### Fixed

- `cmdr_add_extension_tests` put `tests/` on a C test program's include path only when called from `tests/`. An example's `ext/NAME/tests/*.c` could not find `ext_check.h`.

- `map`'s help and the README say its COMMAND is looked up when `map` runs, not with the line. `each { COMMAND }` is checked first.

- Text-type errors name the command and the kind received: `sort: expected text, got a list`, not `expected text`. A block passed to a text-only command no longer suggests `map` or `join`, which apply to lists.

- `def` rejects a name starting with `{`. The name could not be called, since `{` there starts a block.

- `script-dir` and `import`'s search no longer call `dirname(3)`. POSIX lets it return static storage, which sessions on separate threads would share.

- `cmdr_realloc` with size 0 allocates, as with count 0. It divided by the size and raised SIGFPE.

- `load` documents that a relative PATH resolves from the current directory. Kept over script-relative resolution, which `import` uses, because that would break scripts that load from the cwd; `script-dir | path-join` gives the script-relative form.

- Ctrl-C while a line runs exits cmdr by SIGINT after stopping the line's program. cmdr died at once from the default SIGINT, so a program that ignored SIGINT kept running, unreaped, after cmdr exited. The program now gets SIGTERM, then SIGKILL a second later, as with `run-with`'s timeout. Exiting by the signal, not with a status, lets a calling shell loop stop. Hosts get the same through `cmdr_interrupt` and `cmdr_interrupted`.

- `shlex.join` uses the `lines` primitive. It called `lines` by name in the caller's scope, so a session `def lines` changed how it split text.

- A value nested too deeply to copy no longer leaks a block's code. The depth check ran after the copy had retained the block's compiled code, and the failure path did not release it.

- A line ending in `\\|` continues. An escaped backslash before the `|` was taken as escaping the `|`. A `\` inside single quotes before a final `|` still stops continuation.

- `src/session.c` declares `realpath`. `_POSIX_C_SOURCE` alone omits it, an XSI function, so builds without `_FORTIFY_SOURCE` called it as an implicit `int` function and truncated its pointer result. The build now fails on any implicit declaration.

- Programs no longer inherit the descriptors of the scripts that run them. `load`, `import`, and `cmdr FILE` opened scripts without close-on-exec, so `run` passed each open script to the child.

- `cmdr_push` doubles a list's allocation when full, tracked in the new field `cmdr_value.capacity`. It reallocated per item, so building N items copied O(N^2) items wherever `realloc` moved the block. 10^7 items timed out under AddressSanitizer. A capacity of 0 means exactly `count`, so a host that allocates a list whole leaves it 0.

- `tests/test_api.c` builds on macOS, which has no `sem_timedwait`. The thread test now meets on a mutex and condition variable.

- A block passed into a def ran its commands in the def's scope, not where it was written. Its names were checked against the caller's commands but resolved against the def's, so `apply { later }` failed with `unknown command: later` when `later` was defined after `apply`, and a session `def upper` was silently bypassed in favor of the primitive. Each line now compiles against the definitions current at its start, and its blocks keep that scope.

- `sort` on an empty list passed NULL to `qsort`, which is undefined behaviour.

- A failed history save no longer truncates `~/.cmdr_history`. linenoise truncated the file before rewriting it and ignored write errors, so a crash or full disk mid-save emptied the history. cmdr now saves to `~/.cmdr_history.tmp` and renames it over the old file only after a complete write; the vendored linenoise patch is noted in `thirdparty/linenoise/VENDOR`.

- `files` on an empty directory passed NULL to `qsort`, which is undefined behaviour.
