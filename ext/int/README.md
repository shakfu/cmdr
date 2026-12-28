# int

Exact arithmetic on 64-bit integers, for identifiers, byte offsets, and registers.

| Command | Result |
|-|-|
| `int.add A B`, `int.sub A B`, `int.mul A B` | The exact result. |
| `int.div A B`, `int.mod A B` | The quotient rounded down, and the remainder with B's sign, as Python's `//` and `%`. |
| `int.lt A B`, `int.gt A B`, `int.le A B`, `int.ge A B` | A if the comparison holds. A mismatch if not. |
| `int.hex N` | N in hex, as Python's `hex`: `0xff`, `-0x1`. |
| `int.from-hex TEXT` | The integer that hex TEXT gives. `0x` is optional. |

```text
cmdr> import int
cmdr> int.add 9007199254740993 1
9007199254740994
cmdr> int.from-hex 0x1f | int.mul 2
62
```

A result, or an argument, outside -9223372036854775808 to 9223372036854775807 is an error. Python's integers have no limit.

The primitives use doubles, which are exact only up to 9007199254740992: `add 9007199254740993 0` gives `9007199254740992`.
