# time

The current time, times formatted with strftime(3), and waiting.

| Command | Result |
|-|-|
| `time.now` | The current time, in whole seconds since the epoch. |
| `time.local [EPOCH] FORMAT` | EPOCH, default now, formatted in local time. `TZ` sets the zone. |
| `time.utc [EPOCH] FORMAT` | EPOCH, default now, formatted in UTC. |
| `time.parse TEXT FORMAT` | The epoch seconds of TEXT, a local time that matches FORMAT. |
| `time.parse-utc TEXT FORMAT` | The same, for a UTC time. |
| `time.today` | Today's local date, as `YYYY-MM-DD`. |
| `time.sleep SECONDS` | Wait SECONDS, a number such as `0.25`. No value. Ctrl-C ends the wait with an error. |

EPOCH comes first, so a time can be piped in:

```text
cmdr> import time
cmdr> import fs
cmdr> fs.mtime README.md | time.local '%Y-%m-%d %H:%M'
2026-10-18 09:41
cmdr> time.utc 0 %c
Thu Jan  1 00:00:00 1970
```

Times are epoch seconds, so arithmetic on them is `add` and `sub`:

```text
cmdr> time.parse-utc 2026-12-31 %F | add 86400 | time.utc %F
2027-01-01
```

`time.parse` and `time.parse-utc` read TEXT with strptime(3). TEXT that does not match all of FORMAT, or names no real date, such as 31 February, is an error. A field FORMAT omits is that of 1970-01-01 00:00:00; Python's `strptime` uses 1900. FORMAT cannot use `%z`, `%Z`, or `%s`, which platforms treat differently.

FORMAT takes strftime's conversions, such as `%Y`, `%m`, `%d`, `%H`, `%M`, and `%S`. Names, such as `%a` and `%b`, are in English, since cmdr does not set a locale. Output over 65,536 bytes is an error.

`retry N every SECONDS` waits between attempts; `time.sleep` waits once, as Python's `time.sleep` does.

`sh 'date ...'` runs a process per call, and formatting a given time needs `date -r` on BSD but `date -d` on GNU.
