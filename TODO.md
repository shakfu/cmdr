# TODO

## Critical

## High

- [ ] **1.0.** The contract is [docs/stability.md](docs/stability.md).

  - A deprecation warning, printed once per session to stderr.

- [ ] **Run the model trial.** `tests/trial/trial.py` measures how well a model writes cmdr from its documentation, over 20 tasks. The reference scripts pass, and no model has been called. It needs macOS's `sandbox-exec` and a logged-in `claude`, and its calls are paid.

  - Check the harness, without a model: `python3 tests/trial/trial.py --agent reference`.

  - Run one task first, to see the cost: `python3 tests/trial/trial.py --agent claude --model claude-sonnet-5-6 --call-budget 0.10 --tasks env-diff --out one.json`. Then drop `--tasks`. All 20 make 20 to 80 calls, so at most about $8.

  - Read the `silently wrong` records first. They show where the language accepts a mistake.

  - The model only writes scripts. A trial in which an agent explores files and runs `cmdr` itself is a later step.

## Medium

- [ ] **Sublime and VS Code grammars are not checked against the corpus.** `test_syntax_corpus` runs cmdr, tree-sitter, and Vim over `tests/syntax/corpus.txt`; it has no engine for the other two grammars' regex flavours.

- [ ] **`midi` and `snd` need the standard prelude.** `examples/midi/ext/midi/midi.cmdr` and `examples/snd/ext/snd/snd.cmdr` call `words`, `first`, and other prelude commands, so neither imports under a `--user` prelude that lacks them. `test_modules_without_prelude` checks only `ext/`.

- [ ] **Tree-sitter follow-ups.**

  - Zed: set `rev` in `editors/zed/extension.toml` once a commit contains `editors/tree-sitter-cmdr`, and install the dev extension. Zed is untested; Helix builds the grammar and finds the queries.

  - Neovim could use the grammar through nvim-treesitter in place of `editors/vim/syntax/cmdr.vim`. `queries/highlights.scm` already uses its capture names.

## Low
