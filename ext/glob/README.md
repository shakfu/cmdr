# glob

List the paths that match a shell-style pattern, as Python's `glob.glob` with `recursive=True`.

| Command | Result |
|-|-|
| `glob.glob PATTERN` | The paths that match PATTERN, sorted bytewise. An empty list if none match. |

```text
cmdr> import glob
cmdr> glob.glob 'src/*.c'
src/cmdr.c
src/editor.c
```

- `*` matches any bytes within one path component, `?` one byte, and `[abc]`, `[a-z]`, and `[!abc]` one byte of a set. None of them matches `/`.
- A component that starts with `.` matches only a pattern component that starts with `.`, so `*` skips dotfiles.
- `\` escapes the next byte. Quote PATTERN in single quotes, so cmdr keeps it.
- A pattern without wildcards gives the path if it exists.
- A pattern that ends in `/` matches directories, and each result keeps the `/`.
- A component that is `**` matches any number of directories, or none: `'src/**/*.c'` lists `src/a.c` and `src/x/y/b.c`. As the last component, it matches every file and directory below, and the starting directory itself, as `src/`. `'src/**/'` matches only directories.
- `**` skips names that start with `.`. It lists links to directories and does not follow them, so a link to a parent cannot make a loop. Python follows them.
- `**/**` is `**`. Python lists each directory twice for it, with and without the `/`.
- `**` within a longer component, as in `a**`, is `*`.
- Directories that cannot be read are skipped.

Paths keep PATTERN's form: a relative pattern gives relative paths. Results are sorted, where Python returns them in directory order, and each path is listed once. As in Python, there is no `{a,b}` or `~` expansion.
