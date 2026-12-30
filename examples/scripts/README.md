# scripts

Everyday scripts, first written in Python and shell. Run each as `cmdr FILE`, or directly if `cmdr` is on PATH.

| Script | What it does |
|-|-|
| `rm-empty-dirs.cmdr [DIR]` | Delete the empty directories below DIR, default `.`, and those that leaves empty. DIR itself, links, and `.git` stay. It does not ask. |
| `clean.cmdr [-p PATH] [-g] [-n] [-e] [PATTERN ...]` | List the files and directories below PATH whose paths end with a PATTERN, then ask, then delete them. The default patterns are `.pyc`, `.DS_Store`, and `__pycache__`. |
| `list-repos.cmdr [-d FILE] [DIR]` | Add the remote URL of each git repository in DIR, default `~/src`, to a JSON file, default `repos.json` beside the script. |
| `update.cmdr [DIR ...]` | Update Homebrew, Bun, Rust, and uv's tools, and pull each git repository in the DIRs, default `~/src`. A failed step does not stop the rest. |

`clean.cmdr`'s options:

- `-g` reads each PATTERN as a glob, as `'*.pyc'`.
- `-n` takes the files that match no PATTERN. It never takes a directory, which may hold files that do match.
- `-e` strips the spaces, tabs, and carriage returns that end each line, in place of deleting.
- Options do not combine: write `-n -g`, not `-ng`.
- At the question, `y` takes all, `c` asks about each, and any other answer takes none.
