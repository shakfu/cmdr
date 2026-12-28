# argparse

Parse a script's options and positional arguments into a [dict](../dict/README.md), after Python's `argparse`.

| Command | Result |
|-|-|
| `argparse.parse ARGS SPEC` | A dict of ARGS, usually `script-args`. A wrong argument is an error that ends with the usage. |
| `argparse.usage SPEC` | One line of usage. |

SPEC is a list with one text per argument:

| Item | Accepts | In the dict |
|-|-|-|
| `'-v --verbose'` | `-v` or `--verbose` | `verbose` is `1`; absent if not given |
| `'-j --jobs N'` | `-j 4`, `--jobs 4`, or `--jobs=4` | `jobs`; absent if not given |
| `'--jobs N=1'` | The same, with a default | `jobs`, always |
| `target` | One required argument | `target` |
| `'[target]'` | At most one | `target`; absent if not given |
| `files...` | One or more | `files`, a list |
| `'[files...]'` | Any number | `files`, a list, perhaps empty |

```text
import argparse
import dict
import io

list '-h --help' '-v --verbose' '-j --jobs N=1' '[target]' | as spec
script-args | argparse.parse $spec | as options
$options | if { dict.has help } { (_) argparse.usage $spec | io.tee | with { (_) exit } } else { (_) text run }
```

`--help` is an ordinary option, so the script prints the usage. An absent option is a mismatch in `dict.get` and `dict.has`, so `or` and `if` test it.

- `--` ends the options. An argument such as `-5` or `-` is a value, not an option.
- An option given twice keeps its last value.
- An option's value may not look like an option; write `--name=-x`.
- Short options do not combine: `-vj4` is an error, where Python accepts it.
- Only the last positional may be optional or repeated.
