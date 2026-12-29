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

  - The third row also has a corrected `order-totals` task, worth 3 of its first-time runs.

  - In the second set's 11 runs not right first time, the causes were `if` with text for a branch or COND (5, and both that never were right), `let` with no `|` before the next line (4), and a module command without its `import` (3). The `if` and `import` errors now name the fix, which is not measured yet.

  - Measure on new tasks next, best taken from scripts in real use: help and errors are now tuned on both sets.

  - Repeat it: `python3 tests/trial/trial.py --agent claude --model claude-haiku-5-5 --docs help --repeat 3 --jobs 8 --budget 3 --out FILE`. Check the harness first with `--agent reference`.

  - A trial in which an agent explores files and runs `cmdr` itself is a later step.

## Medium

- [ ] **Sublime and VS Code grammars are not checked against the corpus.** `test_syntax_corpus` runs cmdr, tree-sitter, and Vim over `tests/syntax/corpus.txt`; it has no engine for the other two grammars' regex flavours.

- [ ] **`midi` and `snd` need the standard prelude.** `examples/midi/ext/midi/midi.cmdr` and `examples/snd/ext/snd/snd.cmdr` call `words`, `first`, and other prelude commands, so neither imports under a `--user` prelude that lacks them. `test_modules_without_prelude` checks only `ext/`.

- [ ] **Tree-sitter follow-ups.**

  - Zed: set `rev` in `editors/zed/extension.toml` once a commit contains `editors/tree-sitter-cmdr`, and install the dev extension. Zed is untested; Helix builds the grammar and finds the queries.

  - Neovim could use the grammar through nvim-treesitter in place of `editors/vim/syntax/cmdr.vim`. `queries/highlights.scm` already uses its capture names.

## Low
