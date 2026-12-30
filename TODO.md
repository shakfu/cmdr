# TODO

## Critical

## High

- [ ] **1.0.** The contract is [docs/stability.md](docs/stability.md).

  - A deprecation warning, printed once per session to stderr.

- [ ] **Follow up the model trial.** `tests/trial/trial.py` measures how well a model writes cmdr from its documentation, over 20 tasks, the first set, unless a row says otherwise. Its calls are paid. Right first time, then within four tries:

  | Model | Documentation | Runs | First | In the end |
  |-|-|-|-|-|
  | Sonnet 5.6 | README | 20 | 19 | 20 |
  | Haiku 5.5 | `help`, before its syntax summary | 60 | 22 | 44 |
  | Haiku 5.5 | `help`, with it and the error hints | 60 | 36 | 55 |
  | Haiku 5.5 | the same, on the second set of 10 tasks | 30 | 19 | 28 |
  | Haiku 5.5 | `help`, with the `if` and `import` errors, on the third set of 8 tasks | 24 | 9 | 20 |
  | Haiku 5.5 | `help`, with the `let`, `_`, and regex errors, on the first set | 60 | 38 | 57 |
  | Haiku 5.5 | the same, on the second set, less one call that timed out | 29 | 20 | 27 |
  | Haiku 5.5 | the same, on the third set, with `repo-index` reworded | 24 | 7 | 22 |

  - The third row also has a corrected `order-totals` task, worth 3 of its first-time runs.

  - In the second set's 11 runs not right first time, the causes were `if` with text for a branch or COND (5, and both that never were right), `let` with no `|` before the next line (4), and a module command without its `import` (3). The `if` and `import` errors now name the fix.

  - The third set is 8 tasks from scripts in use, which clean a tree, update projects, and index repositories. It is harder than the others, so its rate does not compare with theirs. `dict`, `list.*`, `{ () ... }`, and `live` were also new.

  - In its 15 runs not right first time, the new errors worked: `if` with text (3 runs) and a missing `import` (5 runs) were each corrected on the next try. These errors did not name the fix; they now do:

    - `let: $x is never used`, for a `let` with no `|` before the next line: 3 runs, one never right.

    - `parameter $k is never used`: 2 runs, one never right.

    - `\n is not portable` in a regex: 3 runs, all right in the end.

  - Of the 4 runs never right, 2 were `repo-index` scripts that kept the last URL for a repeated name. The task did not say which to keep; it now does.

  - In the last three rows, every such error was gone on the next try: `let` with its hint (8 runs), `if` (8), `import` (11), an unused parameter (2), `\t` in a bracket (2), `\n` (1). The hints shorten recovery; the share right first time did not clearly change, as an error comes after the first try.

  - Of the 7 runs there that were never right, 5 ended silently wrong and one failed on other data. Causes that no error named; the help for all three, and the cut line, are now corrected and not measured:

    - `grep` returns text that ends in a newline, so `re.groups` with `$` fails on it, and the error cuts the line before the newline: 2 `repo-urls` runs, 5 failed tries.

    - `list.group-by` gives KEY and its items, so `count` of a group is always 2: 2 `common-word` runs, both silently wrong.

    - `or`'s fallback block gets the error message, not the input: `validate`, silently wrong.

  - The set does not cover script arguments or a prompt for confirmation, which those scripts also use: the harness gives neither.

  - Repeat it: `python3 tests/trial/trial.py --agent claude --model claude-haiku-5-5 --docs help --set third --repeat 3 --jobs 8 --budget 3 --out FILE`. Check the harness first with `--agent reference`.

  - `tests/trial/agent.py` runs a coding agent that is told only that `cmdr` is installed, and judges the script it leaves. `--check` tests its sandbox without a model. Haiku 5.5, all 38 tasks once, $0.27: 36 right. `average` failed on a rounding tie in its data, since removed; `trailing` failed on `"\.py$"`, which lost its backslash and now keeps it. All 38 found `help`, 21 read a module's help, and 28 ran `--check`; in 3 earlier runs, before `help` listed the modules, none found one.

    - At least 12 commands failed on lines such as `import json; help json`: agents expect `;` to separate lines in `-c`. The error now says so, which is not measured yet.

    - After such changes, repeat it: `python3 tests/trial/agent.py --model claude-haiku-5-5 --jobs 6 --out FILE`.

## Medium

- [ ] **Gaps found by `examples/scripts`.**

  - `io.input` needs Enter; there is no single-key input for a y/n question.

  - `argparse` rejects combined short options, such as `-ng`.

- [ ] **Sublime and VS Code grammars are not checked against the corpus.** `test_syntax_corpus` runs cmdr, tree-sitter, and Vim over `tests/syntax/corpus.txt`; it has no engine for the other two grammars' regex flavours.

- [ ] **`midi` and `snd` need the standard prelude.** `examples/midi/ext/midi/midi.cmdr` and `examples/snd/ext/snd/snd.cmdr` call `words`, `first`, and other prelude commands, so neither imports under a `--user` prelude that lacks them. `test_modules_without_prelude` checks only `ext/`.

- [ ] **Tree-sitter follow-ups.**

  - An unquoted word that starts with `(`, as `text (y/n)?`, is valid cmdr and an ERROR in the grammar.

  - Zed: set `rev` in `editors/zed/extension.toml` once a commit contains `editors/tree-sitter-cmdr`, and install the dev extension. Zed is untested; Helix builds the grammar and finds the queries.

  - Neovim could use the grammar through nvim-treesitter in place of `editors/vim/syntax/cmdr.vim`. `queries/highlights.scm` already uses its capture names.

## Low
