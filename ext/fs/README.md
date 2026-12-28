# fs

Test, inspect, list, create, copy, move, and delete paths.

| Command | Result |
|-|-|
| `fs.exists PATH` | PATH if it exists, following links. A mismatch if not. |
| `fs.is-file PATH` | PATH if it is a regular file. A mismatch if not. |
| `fs.is-dir PATH` | PATH if it is a directory. A mismatch if not. |
| `fs.is-link PATH` | PATH if it is a symbolic link, dangling or not. A mismatch if not. |
| `fs.dirs [DIRECTORY]` | The subdirectories of DIRECTORY (default `.`), sorted by path, as `files` lists files. Links to directories are not listed, as with `find -type d`. |
| `fs.walk [DIRECTORY]` | Every path below DIRECTORY (default `.`), recursively, sorted by path. Links are listed, not followed. |
| `fs.size PATH` | The size in bytes. |
| `fs.mtime PATH` | The modification time, in seconds since the epoch. |
| `fs.realpath PATH` | The absolute path, with links, `.`, and `..` resolved. PATH must exist. |
| `fs.mkdir PATH` | Create PATH and missing parents, as `mkdir -p` does, and return PATH. |
| `fs.temp-file [TEMPLATE]`, `fs.temp-dir [TEMPLATE]` | Create a new empty file, mode 0600, or directory, mode 0700, and return its path. TEMPLATE ends in `XXXXXX`, as for `mktemp`; the default is `cmdr-XXXXXX` in `TMPDIR`, or `/tmp`. |
| `fs.symlink TARGET PATH` | Create a link at PATH to TARGET, as `ln -s` does, and return PATH. |
| `fs.copy SOURCE DESTINATION` | Copy a file, link, or directory tree to DESTINATION, which must not exist, and return DESTINATION. |
| `fs.remove PATH` | Delete a file, link, or empty directory, and return PATH. |
| `fs.move SOURCE DESTINATION` | Rename SOURCE, and return DESTINATION. |
| `fs.remove-tree PATH` | Delete PATH and everything below it, as `rm -r` does, and return PATH. |
| `fs.write-atomic VALUE PATH` | Write VALUE as `write` does, to a new file that then replaces PATH, and return VALUE. |
| `fs.each-line PATH BLOCK [ARG ...]` | Call BLOCK with each line of the file at PATH, then ARGs, and list the results. A line where BLOCK mismatches is dropped, so one pass both filters and maps. |
| `fs.fold-lines PATH INIT BLOCK [ARG ...]` | Combine the file's lines as `fold` combines items: BLOCK takes the result so far, a line, then ARGs. A mismatch is an error. |

```text
cmdr> import fs
cmdr> files . | keep { (f) fs.size $f | gt 1000 } | count
5
cmdr> list a b | prefix build/ | each { fs.mkdir }
build/a
build/b
```

`fs.each-line` and `fs.fold-lines` read one line at a time, so memory grows with the results, not the file: counting a 5.6 GB log's lines with `fs.fold-lines` peaked at 7 MB, where `read` took 6 GB. Lines split as `lines` splits text: at `\n`, keeping any `\r`, with no item for a final newline. A NUL byte is an error, as for `read`. An error in BLOCK stops the read and names the line.

PATH `-` reads stdin; a file named `-` is `./-`. A line's result prints when the line ends, so to see matches as a growing log arrives, write them from BLOCK with `io.tee`, as [ext/io](../io/README.md) shows. When cmdr reads its pipelines from stdin, the lines after the pipeline are its input, as when a Python script read from stdin reads `sys.stdin`. SIGINT stops a read that waits for input.

```text
cmdr> fs.each-line app.log { matches ' ERROR ' | split ' ' | nth 4 } | distinct
cache
db
cmdr> fs.fold-lines app.log 0 { (n _) add $n 1 }
5
```

The predicates fail with an error, not a mismatch, when PATH cannot be checked, such as when a parent directory denies search. So `not { fs.exists }` holds only when PATH is absent.

`fs.remove`, `fs.remove-tree`, and `fs.move` change files without asking. `fs.move` replaces an existing file at DESTINATION, and fails across file systems. `fs.remove` does not recurse, so a nonempty directory is an error.

`fs.remove-tree` never follows a link: a link is removed, not what it points to, even written as `link/`. It opens each directory without following links, so a directory swapped for a link mid-removal is not entered. It refuses `/` and a path ending in `.` or `..`. A failure stops it partway, with the failing path in the message. `rm -rf` ignores a missing PATH; `fs.remove-tree` fails, as Python's `shutil.rmtree` does, so test with `fs.exists` first.

`fs.copy` follows Python's `shutil.copytree(src, dst, symlinks=True)`: links are copied as links, and an existing DESTINATION is an error, where `cp -R` would copy into it. Permission bits are copied, less the umask; owners and times are not. A directory cannot be copied into itself. Devices, FIFOs, and sockets are errors. A failure leaves a partial copy.

`fs.write-atomic` leaves PATH's old contents if the write fails or cmdr is killed, where `write` empties the file first. It keeps an existing file's permissions, but not its owner or hard links, and replaces a link's target, not the link. PATH must be a regular file or absent. A kill may leave `PATH.PID-N.tmp`.

`fs.walk` skips entries removed during the walk, as `fs.dirs` does. With `fs.is-file`, `fs.is-dir`, and `fs.is-link`, it replaces `find`. `fs.is-file` follows links, so `find src -type f` is `fs.walk src | keep { fs.is-file } | keep { not { fs.is-link } }`.

Without `stat`, `try { read }` cannot tell a missing file from an unreadable one, and `sh 'test -e ...'` runs a process per path and needs shell quoting.
